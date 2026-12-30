#!/usr/bin/env python3
"""Build, validate and publish reviewed Galaxy Python adapters."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import shutil
import shlex
import struct
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pyarrow as pa
import yaml

from specs import all_specs

HERE = Path(__file__).resolve().parent
GALAXY = HERE.parent
REVISIONS = json.loads((HERE / "upstream-manifest.json").read_text())
DOCKER = "docker"


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def fixture_document(spec):
    return [
        {"inputs": {port: base64.b64encode(data).decode("ascii") for port, data in case.inputs.items()},
         "params": case.params, "expected": base64.b64encode(case.expected).decode("ascii")}
        for case in spec.cases
    ]


def documentation(spec):
    example = {key: spec.cases[0].params.get(key, schema["default"]) for key, schema in spec.params.items()}
    inputs = {port: f"One {spec.port_format(port).upper()} bytes stream. {spec.scope}" for port in spec.ports}
    bindings = {port: f"read_{port}" for port in spec.ports}
    read_steps = [
        {"id": binding, "operator": "item_source@1.0", "inputs": {}, "params": {
            "uri": f"context:/galaxy/{spec.name}-{port}.{spec.port_format(port)}", "view": "bytes"}}
        for port, binding in bindings.items()
    ]
    step = {"id": "process", "operator": spec.operator + "@1.0", "inputs": bindings, "params": example}
    job = {"name": spec.description, "steps": read_steps + [step, {
        "id": "client_sink", "operator": "client_sink@1.0", "inputs": {"result": "process"}}]}
    return dict(inputs=inputs, outputs={"result": f"{spec.output_format.upper()} bytes. {spec.scope}"},
                parameters={key: {"description": schema["description"], "help": schema["description"],
                                  "example": example[key]} for key, schema in spec.params.items()},
                example_job=yaml.safe_dump(job, sort_keys=False, allow_unicode=True))


def upstream_file(origin, name):
    data = (HERE / "upstream" / origin / name).read_bytes()
    if hash_bytes(data) != REVISIONS[origin]["files"][name]:
        raise ValueError(f"pinned Galaxy source hash mismatch: {name}")
    return data


def source_package(spec):
    origin, *paths = spec.upstream
    data = {f"upstream/{p}": upstream_file(origin, p)
            for p in sorted(set(paths + ["LICENSE"]))}
    upstream_manifest = dict(repository=REVISIONS[origin]["repository"], revision=REVISIONS[origin]["revision"],
                             files={path: hash_bytes(value) for path, value in data.items()})
    wrapper = (
        "from contract import Adapter\n"
        f"from {spec.family} import execute\n\n"
        f"adapter = Adapter({spec.operation!r}, {spec.ports!r}, {spec.output_format!r}, {spec.params!r}, execute)\n\n"
        "def process(context):\n    adapter.process(context)\n\n"
        "def infer_outputs(inputs, params):\n    return adapter.infer_outputs(inputs, params)\n\n"
        "def preview_outputs(inputs, params, limits):\n    return adapter.preview_outputs(inputs, params, limits)\n\n"
        'if __name__ == "__main__":\n    adapter.main()\n'
    )
    data.update({
        f"src/{spec.operator}.py": wrapper.encode(),
        f"src/{spec.family}.py": (HERE / (spec.family + ".py")).read_bytes(),
        "src/contract.py": (HERE / "contract.py").read_bytes(),
        "LICENSE": (GALAXY / "LICENSE").read_bytes(),
        "NOTICE": (GALAXY / "NOTICE").read_bytes(),
        "README.md": (HERE / "README.md").read_bytes(),
        "README_zh.md": (HERE / "README_zh.md").read_bytes(),
        "upstream-manifest.json": json.dumps(upstream_manifest, indent=2).encode(),
        "fixtures.json": json.dumps(fixture_document(spec), indent=2).encode(),
        "job.yaml": documentation(spec)["example_job"].encode(),
    })
    dependencies = {
        "biom": ("tables",), "graphs": ("tables",),
        "graph_exchange": ("graphs", "tables"), "image_extra": ("images",),
        "sql_views": ("datamash",), "rolling": ("datamash",),
    }
    for dependency in dependencies.get(spec.family, ()):
        data[f"src/{dependency}.py"] = (HERE / (dependency + ".py")).read_bytes()
    for port, fixture in spec.cases[0].inputs.items():
        data[f"fixtures/{spec.name}-{port}.{spec.port_format(port)}"] = fixture
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        for name, value in sorted(data.items()):
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            archive.writestr(entry, value, compress_type=ZIP_DEFLATED)
    return out.getvalue(), upstream_manifest


class Repository:
    def __init__(self, url):
        self.url = url.rstrip("/")
        self.cookie = ""
        self.csrf = ""
        self.token = ""

    def call(self, path, method="GET", value=None, data=None, *, private=False, binary=False):
        headers = {}
        if private and self.cookie:
            headers.update(Cookie=self.cookie, **{"X-CSRF-Token": self.csrf})
        elif self.token:
            headers["Authorization"] = "Bearer " + self.token
        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
        if value is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(value).encode()
        try:
            response = urlopen(Request(self.url + path, data=data, headers=headers, method=method), timeout=55)
        except HTTPError as error:
            detail = error.read(1000).decode(errors="replace")
            raise RuntimeError(f"{method} {path}: HTTP {error.code} {detail}") from None
        with response:
            payload = response.read()
            result = payload if binary else json.loads(payload)
            if path == "/api/admin/login":
                self.cookie = response.headers["Set-Cookie"].split(";")[0]
                self.csrf = result["csrf"]
            return result

    def store(self, data, filename):
        digest = hash_bytes(data)
        self.call("/v1/blobs/sha256/" + digest, "PUT", data=data)
        return dict(sha256=digest, size=len(data), filename=filename)

    def blob(self, reference, prefix="/v1/blobs/sha256/"):
        data = self.call(prefix + reference["sha256"] + "/" + quote(reference["filename"]),
                         private=prefix.startswith("/api/admin/"), binary=True)
        assert len(data) == reference["size"] and hash_bytes(data) == reference["sha256"]
        return data


def fixture(directory, values, params, spec):
    directory.mkdir(mode=0o755)
    manifest = []
    for port, data in values.items():
        pieces = [data[i:i + 3] for i in range(0, len(data), 3)]
        table = pa.table({"data": pa.array(pieces, type=pa.binary())})
        with (directory / f"{port}.arrow").open("wb") as stream:
            with pa.ipc.new_stream(stream, table.schema) as writer:
                writer.write_table(table, max_chunksize=4)
        manifest.append(dict(port=port, file=port + ".arrow", representation="bytes", format=spec.port_format(port)))
    write_json(directory / "manifest.json", manifest)
    write_json(directory / "params.json", params)


def frames(data, output_format):
    headers = []
    chunks = []
    framed = io.BytesIO(data)
    while head := framed.read(8):
        header_size, size = struct.unpack(">II", head)
        header = json.loads(framed.read(header_size))
        chunk = framed.read(size)
        assert len(chunk) == size and header["port"] == "result"
        headers.append(header)
        chunks.append(chunk)
    assert headers[0]["type"] == "start" and headers[-1]["type"] == "end"
    assert headers[0]["representation"] == "bytes" and headers[0]["format"] == output_format
    assert all(h["type"] == "data" for h in headers[1:-1])
    return b"".join(chunks)


CANDIDATE_CHECK = """
import base64,json,subprocess,sys
from pathlib import Path
module = sys.argv[1]
entry = ("import runpy,sys;sys.path.insert(0,'/fixture/operator.zip');"
         f"runpy.run_module({module!r},run_name='__main__')")
read = lambda name: json.loads(Path(name).read_bytes())
results = []
for args in read("/fixture/checks.json"):
    result = subprocess.run([sys.executable, "-c", entry, *args], capture_output=True, timeout=20)
    results.append({
        "status": result.returncode,
        "stdout": base64.b64encode(result.stdout).decode(),
        "stderr": result.stderr.decode(errors="replace")[-2000:],
    })
print(json.dumps(results))
"""


def verify(spec, artifact, image, docker):
    with tempfile.TemporaryDirectory(prefix="galaxy-portable-") as temp:
        root = Path(temp)
        root.chmod(0o755)
        shutil.copyfile(artifact, root / "operator.zip")

        def args(directory, values, params):
            fixture(root / directory, values, params, spec)
            return ["operator", f"/fixture/{directory}", f"/fixture/{directory}/params.json"]

        commands = [args(f"case-{i}", c.inputs, c.params) for i, c in enumerate(spec.cases)]
        case = spec.cases[0]
        inputs = {port: dict(representations=["bytes"], formats=[spec.port_format(port)], certainty="known",
                             sample=dict(representation="bytes", format=spec.port_format(port), truncated=False,
                                         data_base64=base64.b64encode(data).decode("ascii")))
                  for port, data in case.inputs.items()}
        request = dict(inputs=inputs, params=case.params, preview=dict(max_rows=10, max_bytes=256))
        write_json(root / "inference.json", request)
        write_json(root / "invalid-inference.json", {**request, "params": {"unsupported": True}})
        malformed = {**case.inputs, spec.ports[0]: b"\xff\xfe"}
        commands.extend([
            ["infer", "/fixture/inference.json"],
            ["infer", "/fixture/invalid-inference.json"],
            args("invalid", case.inputs, {"unsupported": True}),
            args("malformed", malformed, case.params),
        ])
        write_json(root / "checks.json", commands)
        command = docker + [
            "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--memory", "256m", "--pids-limit", "32",
            "--user", "65534:65534", "-v", f"{root}:/fixture:ro",
            "--entrypoint", "/usr/local/bin/python", image, "-c", CANDIDATE_CHECK, spec.operator,
        ]
        completed = subprocess.run(command, capture_output=True, timeout=120)
        assert completed.returncode == 0, completed.stderr.decode(errors="replace")
        results = json.loads(completed.stdout)
        assert len(results) == len(commands)
        good = len(spec.cases) + 1
        assert all(d["status"] == 0 for d in results[:good]), [d["stderr"] for d in results[:good] if d["status"]]
        assert all(d["status"] != 0 for d in results[good:]), "invalid request succeeded"
        for index, (fixture_case, outcome) in enumerate(zip(spec.cases, results)):
            raw = base64.b64decode(outcome["stdout"])
            actual = frames(raw, spec.output_format)
            assert actual == fixture_case.expected, (spec.operator, index, actual[:200], fixture_case.expected[:200])

        inferred = json.loads(base64.b64decode(results[len(spec.cases)]["stdout"]))["outputs"]["result"]
        assert inferred["representations"] == ["bytes"] and inferred["formats"] == [spec.output_format]
        sample = inferred["sample"]
        assert len(json.dumps(sample).encode()) <= 256
        data = base64.b64decode(sample["data_base64"])
        assert data == case.expected if not sample["truncated"] else case.expected.startswith(data)
    return dict(operator=spec.operator + "@1.0", artifact_sha256=hash_bytes(artifact.read_bytes()),
                runtime=image, execution_cases=len(spec.cases), inference_preview_cases=1,
                invalid_parameter_cases=2, malformed_input_cases=1, status="passed")


def publish_one(repo, spec, runtime, output, pending, docker, public):
    name = spec.operator
    path = "/v1/operators/" + name + "/1.0"
    if name in public:
        manifest = repo.call(path)
        print("ALREADY PUBLISHED", name, flush=True)
        return manifest

    package, evidence = source_package(spec)
    source = repo.store(package, name + "-sources.zip")
    origin = spec.upstream[0]
    license_file = repo.store(upstream_file(origin, "LICENSE"), "GALAXY-LICENSE.txt")
    manifest = dict(api_version=2, name=name, version="1.0", role="transform", type="sdk",
                    description=spec.description, icon={"path": "M4 3h12l4 4v14H4zM8 11h8M8 15h8m-8 4h5"},
                    inputs={port: {"representations": ["bytes"], "formats": []} for port in spec.ports},
                    outputs={"result": {"view": "bytes"}},
                    parameters=dict(type="object", properties=spec.params, additionalProperties=False, required=[]),
                    documentation=documentation(spec), execution=dict(executor="python", entrypoint=name, config={}),
                    build={"language": "python"}, source_public=True,
                    runtime=dict(image=runtime["image"], archive=runtime["archive"]),
                    provenance=dict(source_archive=source, source_repository=evidence["repository"],
                                    source_revision=evidence["revision"], license="AFL-3.0 AND MIT",
                                    license_file=license_file,
                                    build_instructions="Compile src/*.py with the python-arrow@2.0 builder. "
                                    f"Execute with the registered {spec.runtime} runtime. "
                                    "See upstream-manifest.json and fixtures.json for evidence."))
    private = "/api/admin/submissions/"
    record = pending.get(name)
    if record is not None:
        current = record["manifest"]["provenance"]["source_archive"]["sha256"]
        if current != source["sha256"] or record["build_result"]["status"] == "failed":
            repo.call(private + record["id"] + "/review", "POST", dict(
                decision="rejected", note="Superseded by a corrected, unpublished Galaxy source archive."), private=True)
            record = None
    if record is None:
        receipt = repo.call("/v1/submissions", "POST", manifest)
        submission = receipt["submission_id"]
        write_json(output / (name + "-submission.json"), receipt)
        print("SUBMITTED", name, submission, flush=True)
    else:
        submission = record["id"]

    deadline = time.monotonic() + 420
    while True:
        record = repo.call(private + submission, private=True)
        state = record["build_result"]["status"]
        if state in {"succeeded", "failed"}:
            break
        if time.monotonic() > deadline:
            raise TimeoutError(f"{name} build did not complete")
        time.sleep(1.5)
    if state != "succeeded":
        raise RuntimeError(record["build_result"]["error"])
    assert record["manifest"]["name"] == name
    assert record["manifest"]["provenance"]["source_archive"]["sha256"] == source["sha256"]
    artifact = record["manifest"]["artifact"]
    candidate = repo.blob(artifact, prefix=private + submission + "/files/")
    candidate_path = output / (name + "-candidate.zip")
    candidate_path.write_bytes(candidate)
    report = verify(spec, candidate_path, runtime["image"], docker)
    write_json(output / (name + "-test.json"), report)
    repo.call(private + submission + "/review", "POST",
              dict(decision="approved", categories=["Galaxy", *spec.tags], trust_score=4,
                   note="Pinned Galaxy tool and narrow adapter scope reviewed. The repository-built candidate passed "
                        "golden fixtures, chunked Arrow input, inference and bounded preview, invalid parameters and "
                        "malformed input before approval."), private=True)
    published = repo.call(path)
    assert published["source_public"] and repo.blob(published["artifact"]) == candidate
    assert repo.blob(published["provenance"]["source_archive"]) == package
    write_json(output / (name + "-manifest.json"), published)
    print("PUBLISHED", name, artifact["sha256"], flush=True)
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password-file", type=Path)
    auth.add_argument("--admin-ssh")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--family")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("--docker", default=DOCKER, help="Docker command, including any execution prefix.")
    parser.add_argument("operators", nargs="*")
    args = parser.parse_args()
    url = urlsplit(args.url)
    docker = shlex.split(args.docker)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
        parser.error("remote publication requires HTTPS")
    specs = all_specs()
    names = args.operators or [k for k, v in specs.items() if not args.family or v.family == args.family]
    if not names or any(name not in specs for name in names):
        parser.error("select at least one known operator")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    repo = Repository(args.url)
    password = (args.password_file.read_text() if args.password_file else subprocess.check_output(
        ["ssh", "-o", "BatchMode=yes", args.admin_ssh, "cat /var/lib/conox-sites/repository/.admin/bootstrap-password"],
        text=True)).strip()
    repo.call("/api/admin/login", "POST", {"password": password}, private=True)
    token_id = None
    errors = []
    try:
        current = repo.call("/v1/operators")
        public = {v["name"] for v in current if v["version"] == "1.0"}
        pending = {r["manifest"]["name"]: r for r in repo.call("/api/admin/submissions", private=True)
                   if r["status"] == "pending" and r["manifest"]["version"] == "1.0"
                   and r["submitter"] == "dacp-examples"}
        runtimes = {row["name"] + "@" + row["version"]: row for row in repo.call("/v1/runtimes")}
        for runtime_id in {specs[name].runtime for name in names if specs[name].operator not in public}:
            subprocess.run(docker + ["image", "inspect", runtimes[runtime_id]["image"]],
                           stdout=subprocess.DEVNULL, check=True)
        token = repo.call("/api/admin/tokens", "POST", {"submitter": "dacp-examples"}, private=True)
        token_id, repo.token = token["id"], token["token"]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [(name, pool.submit(publish_one, repo, specs[name], runtimes[specs[name].runtime], args.output,
                                          pending, docker, public)) for name in names]
            for name, future in futures:
                try:
                    future.result()
                except Exception as error:
                    errors.append(name)
                    print("FAILED", name, str(error), flush=True)
    finally:
        if token_id is not None:
            repo.call("/api/admin/tokens/" + token_id, "DELETE", private=True)
        repo.call("/api/admin/logout", "POST", {}, private=True)
    if errors:
        raise SystemExit("Unpublished: " + ", ".join(errors))


if __name__ == "__main__":
    main()
