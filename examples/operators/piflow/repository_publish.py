#!/usr/bin/env python3
"""Publish PiFlow EcoFlow through the repository's source build and review APIs."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pyarrow as pa
import yaml

from publish import archive

HERE = Path(__file__).resolve().parent
SPECS = json.loads((HERE / "specs.json").read_bytes())
INVENTORY = json.loads((HERE / "inventory.json").read_bytes())
BY_CLASS = {row["upstream_class"].split(".")[-1]: row for row in INVENTORY["operators"]}
EXISTING_SCALA = {"csv_parser", "csv_save", "filter", "execute_sql_stop", "merge", "join"}
CATEGORIES = {"fork": ("Streams",), "route": ("Filtering",), "excel_read": ("Data conversion",),
              "excel_write": ("Data conversion",), "csv_string_parser": ("CSV", "Data conversion"),
              "histogram": ("Visualization",), "line_chart": ("Visualization",),
              "pie_chart": ("Visualization",), "scatter_plot_chart": ("Visualization",),
              "table_show": ("Visualization",), "custom_view": ("Visualization", "CSV")}


def load_file(path, name):
    definition = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(definition)
    definition.loader.exec_module(module)
    return module


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Repository:
    def __init__(self, url):
        self.url, self.cookie, self.csrf, self.token = url.rstrip("/"), "", "", ""

    def call(self, path, method="GET", value=None, raw=None, admin=False, binary=False):
        headers = {}
        if admin and self.cookie:
            headers.update(Cookie=self.cookie, **{"X-CSRF-Token": self.csrf})
        elif self.token:
            headers["Authorization"] = "Bearer " + self.token
        if value is not None:
            raw = json.dumps(value, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            headers["Content-Type"] = "application/octet-stream"
        try:
            response = urlopen(Request(self.url + path, data=raw, headers=headers, method=method), timeout=90)
        except HTTPError as error:
            detail = error.read(1000).decode(errors="replace")
            raise RuntimeError(f"{method} {path}: HTTP {error.code} {detail}") from None
        with response:
            data = response.read()
            result = data if binary else json.loads(data)
            if path == "/api/admin/login":
                self.cookie = response.headers["Set-Cookie"].split(";", 1)[0]
                self.csrf = result["csrf"]
            return result

    def blob(self, reference, submission=None):
        prefix = f"/api/admin/submissions/{submission}/files/" if submission else "/v1/blobs/sha256/"
        data = self.call(prefix + reference["sha256"] + "/" + quote(reference["filename"]),
                         admin=submission is not None, binary=True)
        assert len(data) == reference["size"] and sha256(data) == reference["sha256"]
        return data

    def store(self, data, filename, admin=False):
        digest = sha256(data)
        prefix = "/api/admin/blobs/sha256/" if admin else "/v1/blobs/sha256/"
        self.call(prefix + digest, "PUT", raw=data, admin=admin)
        return {"sha256": digest, "size": len(data), "filename": filename}

    def login(self, args):
        password = (args.password_file.read_text() if args.password_file else subprocess.check_output(
            ["ssh", "-o", "BatchMode=yes", args.admin_ssh, "cat /var/lib/conox-sites/repository/.admin/bootstrap-password"],
            text=True)).strip()
        self.call("/api/admin/login", "POST", {"password": password}, admin=True)


class ExampleFound(Exception):
    pass


def example(name, spark=False):
    path = HERE / ("spark/test.py" if spark else "test.py")
    fixtures = load_file(path, f"piflow_example_{name}")

    def capture(operator, params, inputs, *unused):
        raise ExampleFound(params, inputs)

    fixtures.execute = capture
    try:
        if spark:
            fixtures.verify(name, None)
        else:
            fixtures.verify(name)
    except ExampleFound as found:
        return found.args
    raise RuntimeError(f"operator {name} has no execution fixture")


def fixture_data(value, format):
    if isinstance(value, bytes):
        if format != "xlsx":
            return value
        with ZipFile(io.BytesIO(value)) as source:
            members = {entry.filename: source.read(entry) for entry in source.infolist()}
            # Ignore the workbook creation clock when rebuilding this example archive.
            import re
            members["docProps/core.xml"] = re.sub(
                rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2026-01-01T00:00:00Z", members["docProps/core.xml"])
        return archive(members)
    return "".join(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n" for row in value.to_pylist()).encode()


def documentation(name, version, params, examples):
    spec = SPECS[name]
    public = BY_CLASS[spec["class"]]["operator"]
    inputs, bindings, steps, files = {}, {}, [], {}
    for port, info in spec["inputs"].items():
        view = info["representations"][0]
        format = "jsonl" if view == "records" else "xlsx" if name == "excel_read" else "csv"
        filename = f"{name}-{port}.{format}"
        files["fixtures/" + filename] = fixture_data(examples[port], format)
        inputs[port] = (f"Name and type of the {port} stream: {view}. "
                        f"The accompanying fixture contains {', '.join(examples[port].column_names)}."
                        if view == "records" else f"One {format.upper()} bytes stream.")
        bindings[port] = "read_" + port
        steps.append(dict(id=bindings[port], operator="item_source@1.0", inputs={},
                          params={"uri": "context:/piflow/" + filename, "view": view}))
    steps.append(dict(id="process", operator=public + "@" + version, inputs=bindings, params=params))
    outputs = {}
    for port, info in spec["outputs"].items():
        view = info["representations"][0]
        if name == "route":
            outputs[port] = {"result": "All input records.",
                             "matched": "Records where the configured condition is true.",
                             "unmatched": "Records where the condition is false or null."}[port]
        elif name == "fork":
            outputs[port] = f"The {port} branch receives every input batch in order."
        else:
            outputs[port] = f"{view.capitalize()} result. {spec['description']}"
    # The example sends the primary result to a client. The named side ports can be wired independently.
    primary = "result" if "result" in outputs else next(iter(outputs))
    output_ref = "process" if primary == "result" else "process:" + primary
    steps.append(dict(id="receive", operator="client_sink@1.0", inputs={"result": output_ref}))
    snippets = yaml.safe_dump({"name": f"PiFlow {name.replace('_',' ')} example", "steps": steps},
                              allow_unicode=True, sort_keys=False)
    docs = dict(inputs=inputs, outputs=outputs, parameters={}, example_job=snippets)
    for key, declaration in spec["parameters"]["properties"].items():
        desc = declaration.get("description", key)
        value = params.get(key, spec["params"].get(key, declaration.get("default")))
        docs["parameters"][key] = dict(description=desc, help=desc, example=value)
    return docs, files


def packaged_python(name, entry):
    files = {"src/" + entry + ".py": (HERE / "operators" / (name + ".py")).read_bytes()}
    if b"dacp_piflow_support" in next(iter(files.values())):
        files["src/dacp_piflow_support.py"] = (HERE / "operators/support.py").read_bytes()
    if SPECS[name].get("uses_sql"):
        files["src/dacp_piflow_sql.py"] = (HERE / "operators/execute_sql_stop.py").read_bytes()
    if SPECS[name].get("uses_excel"):
        lock = json.loads((HERE / "excel-dependencies.json").read_bytes())
        for wheel, digest in lock.items():
            data = (HERE / "target/excel-deps" / wheel).read_bytes()
            assert sha256(data) == digest, wheel
            with ZipFile(io.BytesIO(data)) as dependency:
                for member in dependency.infolist():
                    if member.is_dir():
                        continue
                    if ".dist-info/" not in member.filename:
                        files["src/" + member.filename] = dependency.read(member)
                    elif "LICENSE" in member.filename.upper():
                        files["licenses/" + wheel + "/" + Path(member.filename).name] = dependency.read(member)
        files["excel-dependencies.json"] = (HERE / "excel-dependencies.json").read_bytes()
    return files


def prepare_package(name, version, spark, upstream_checkout):
    spec = SPECS[name]
    upstream = BY_CLASS[spec["class"]]
    path = HERE / "upstream" / upstream["source"]
    evidence = path.read_bytes()
    if sha256(evidence) != upstream["sha256"] and upstream_checkout:
        evidence = subprocess.check_output(["git", "-C", str(upstream_checkout), "show",
                                            INVENTORY["commit"] + ":" + upstream["source"]])
    if sha256(evidence) != upstream["sha256"]:
        raise ValueError("Source differs from the pinned Git bytes: " + upstream["source"])
    params, inputs = example(name, spark)
    docs, files = documentation(name, version, params, inputs)
    if spark:
        builder = load_file(HERE / "spark/build.py", "piflow_scala_sources")
        entry, adapted = builder.repository_sources(name, upstream, spec)
        files.update(adapted)
    else:
        entry = "xstream_piflow_" + name
        files.update(packaged_python(name, entry))
    files.update({"source-manifest.json": json.dumps(upstream, indent=2, ensure_ascii=False).encode(),
                  "upstream/" + upstream["source"]: evidence,
                  "job.yaml": docs["example_job"].encode(), "spec.json": json.dumps(spec, ensure_ascii=False, indent=2).encode()})
    for name in ("LICENSE", "NOTICE", "README.md", "README_zh.md"):
        files[name] = (HERE / name).read_bytes()
    return entry, docs, archive(files)


def write_input(directory, values, params):
    directory.mkdir(mode=0o755, exist_ok=True)
    entries = []
    for port, value in values.items():
        representation = "bytes" if isinstance(value, bytes) else "records"
        if representation == "bytes":
            value = pa.table({"data": pa.array([value[i:i+3] for i in range(0, len(value), 3)], type=pa.binary())})
        with (directory / (port + ".arrow")).open("wb") as sink:
            with pa.ipc.new_stream(sink, value.schema) as writer:
                writer.write_table(value, max_chunksize=2)
        entries.append(dict(port=port, file=port + ".arrow", representation=representation, format="arrow"))
    save_json(directory / "manifest.json", entries)
    save_json(directory / "params.json", params)


def parse_frames(data, expected):
    stream = io.BytesIO(data)
    outputs, ended = {}, set()
    while head := stream.read(8):
        h, n = struct.unpack(">II", head)
        assert h <= 65536 and n <= 8*1024*1024
        header = json.loads(stream.read(h))
        payload = stream.read(n)
        assert len(payload) == n
        port = header["port"]
        if header["type"] == "start":
            assert port not in outputs and header["representation"] == expected[port]
            outputs[port] = [] if expected[port] == "records" else b""
        elif header["type"] == "data":
            assert port not in ended
            if expected[port] == "records":
                with pa.ipc.open_stream(payload) as reader:
                    outputs[port].extend(reader.read_all().to_pylist())
            else:
                outputs[port] += payload
        elif header["type"] == "end":
            assert port in outputs and port not in ended
            ended.add(port)
        else:
            raise ValueError("unexpected SDK output frame")
    assert set(outputs) == ended == expected.keys()
    return outputs


def check_candidate(name, manifest, artifact, docker, spark):
    spec = SPECS[name]
    expected = {port: values["representations"][0] for port, values in spec["outputs"].items()}
    path = HERE / ("spark/test.py" if spark else "test.py")
    fixtures = load_file(path, f"piflow_test_{name}")
    checks = 0

    with tempfile.TemporaryDirectory(prefix="xstream-piflow-verify-") as tmp:
        directory = Path(tmp)
        directory.chmod(0o755)
        filename = "operator.jar" if spark else "operator.zip"
        (directory / filename).write_bytes(artifact)
        common = docker + ["run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                           "--security-opt", "no-new-privileges", "--memory", "1g", "--pids-limit", "128",
                           "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=512m", "-v", f"{tmp}:/input:ro",
                           "--entrypoint"]
        image = manifest["runtime"]["image"]
        entry = manifest["execution"]["entrypoint"]
        if spark:
            command = common + ["/opt/java/bin/java", image, "--add-opens=java.base/java.nio=ALL-UNNAMED",
                                "-Dio.netty.tryReflectionSetAccessible=true", "-cp", "/input/operator.jar:/opt/lib/*", entry]
        else:
            command = common + ["/usr/local/bin/python", image, "-c",
                                f"import sys,runpy;sys.path.insert(0,'/input/operator.zip');"
                                f"runpy.run_module({entry!r},run_name='__main__')"]

        def run(*arguments):
            result = subprocess.run(command + list(arguments), capture_output=True, timeout=200)
            if result.returncode:
                error = result.stderr.decode(errors="replace")[-5000:]
                if not spark and "ValueError:" in error:
                    raise ValueError(error)
                raise RuntimeError(error)
            return result.stdout

        def execute(operator, params, values, *unused):
            nonlocal checks
            segment = f"test-{checks}"
            checks += 1
            write_input(directory / segment, values, params)
            out = parse_frames(run("operator", "/input/" + segment, f"/input/{segment}/params.json"), expected)
            return out["result"] if spark else out

        params, values = example(name, spark)
        descriptors = {}
        for port, value in values.items():
            if isinstance(value, bytes):
                sample = dict(representation="bytes", format="binary", truncated=len(value) > 4096,
                              data_base64=base64.b64encode(value[:4096]).decode())
                descriptors[port] = dict(representations=["bytes"], formats=["binary"], certainty="known", sample=sample)
            else:
                descriptors[port] = dict(representations=["records"], formats=["arrow"], certainty="known",
                                         schema=base64.b64encode(value.schema.serialize().to_pybytes()).decode(),
                                         sample={"representation": "records", "format": "json",
                                                 "truncated": value.num_rows > 5, "rows": value.slice(0, 5).to_pylist()})
        # A stream schema also verifies date and binary columns without relying on JSON cell encoding.
        for value in descriptors.values():
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError):
                value.pop("sample")
        save_json(directory / "infer.json", dict(inputs=descriptors, params=params,
                                                  preview=dict(max_rows=5, max_bytes=512)))
        outputs = json.loads(run("infer", "/input/infer.json"))["outputs"]
        assert outputs.keys() == expected.keys()
        for port, view in expected.items():
            assert view in outputs[port]["representations"], (name, outputs)
            sample = outputs[port].get("sample")
            assert sample is None or len(json.dumps(sample, ensure_ascii=False).encode()) <= 512
        fixtures.execute = execute
        if spark:
            fixtures.verify(name, None)
        else:
            fixtures.verify(name)
    return dict(status="passed", execution_cases=checks, inference_cases=1, sha256=sha256(artifact))


def publish_one(repo, name, runtime, output, docker, spark, pending, versions, upstream_checkout, version):
    spec = SPECS[name]
    upstream = BY_CLASS[spec["class"]]
    public = upstream["operator"]
    if (public, version) in versions:
        print("EXISTS", public, version, flush=True)
        return
    entry, docs, payload = prepare_package(name, version, spark, upstream_checkout)
    source = repo.store(payload, public + "-sources.zip")
    license_file = repo.store((HERE / "LICENSE").read_bytes(), "LICENSE.txt")
    manifest = dict(api_version=2, name=public, version=version, role="transform", type="sdk",
                    description=spec["description"], icon=spec["icon"], inputs=spec["inputs"],
                    outputs={p: {"view": v["representations"][0]} for p,v in spec["outputs"].items()},
                    parameters=spec["parameters"], documentation=docs,
                    runtime={k: runtime[k] for k in ("image","archive")},
                    execution={"executor": "jvm" if spark else "python", "entrypoint": entry, "config": {}},
                    build={"language": "scala" if spark else "python"}, source_public=True,
                    provenance=dict(source_archive=source, license="Apache-2.0", license_file=license_file,
                                    source_repository=INVENTORY["repository"], source_revision=INVENTORY["commit"],
                                    build_instructions=f"Compile the adapter under src/ using the registered {runtime['name']} "
                                                       "builder. See spec.json and the upstream source manifest."))
    path = "/api/admin/submissions/"
    record = pending.get((public, version))
    if record is not None and (record["manifest"]["provenance"]["source_archive"]["sha256"] != source["sha256"]
                               or record["build_result"]["status"] == "failed"):
        repo.call(path + record["id"] + "/review", "POST",
                  {"decision": "rejected", "note": "Superseded by a corrected PiFlow adapter submission."}, admin=True)
        record = None
    if record is None:
        result = repo.call("/v1/submissions", "POST", manifest)
        submission = result["submission_id"]
        save_json(output / f"{public}-submission.json", result)
        print("SUBMITTED", public, submission, flush=True)
    else:
        submission = record["id"]
    deadline = time.monotonic() + 1200
    while True:
        record = repo.call(path + submission, admin=True)
        status = record["build_result"]["status"]
        if status == "failed":
            raise RuntimeError(record["build_result"].get("error", "build failed"))
        if status == "succeeded":
            break
        if time.monotonic() >= deadline:
            raise TimeoutError(public + " source build still pending")
        time.sleep(2)
    artifact = repo.blob(record["manifest"]["artifact"], submission)
    verification = check_candidate(name, record["manifest"], artifact, docker, spark)
    tags = ["PiFlow", *CATEGORIES.get(name, ("Data processing",))]
    repo.call(path + submission + "/review", "POST", dict(
        decision="approved", categories=tags, trust_score=4,
        note="Reviewed pinned EcoFlow source and isolated XStream adapter. Repository build passed Arrow IPC and "
             "structure inference checks before public approval."), admin=True)
    public_record = repo.call(f"/v1/operators/{public}/{version}")
    assert public_record["source_public"] and repo.blob(public_record["artifact"]) == artifact
    assert repo.blob(public_record["provenance"]["source_archive"]) == payload
    save_json(output / f"{public}-verification.json", {"operator": f"{public}@{version}",
              "runtime": runtime["image"], "source_sha256": source["sha256"], **verification})
    print("PUBLISHED", public, verification["execution_cases"], flush=True)


def submit_candidate(repo, manifest, source, license_text, pending, verify, categories):
    """Build, verify and review one pinned source submission."""
    public_name = manifest["name"]
    source_ref = repo.store(source, public_name + "-sources.zip")
    manifest["provenance"].update(source_archive=source_ref, license_file=repo.store(license_text, "LICENSE.txt"))
    version = manifest["version"]
    base = "/api/admin/submissions/"
    prior = pending.get((public_name, version))
    if prior is not None:
        old_source = prior["manifest"]["provenance"]["source_archive"]
        if old_source != source_ref or prior["build_result"]["status"] == "failed":
            repo.call(base + prior["id"] + "/review", "POST",
                      {"decision": "rejected", "note": "Superseded by a corrected PiFlow source submission."}, admin=True)
            prior = None
    if prior is None:
        response = repo.call("/v1/submissions", "POST", manifest)
        submission = response["submission_id"]
        print("SUBMITTED", public_name, submission, flush=True)
    else:
        submission = prior["id"]
    deadline = time.monotonic() + 1200
    while True:
        record = repo.call(base + submission, admin=True)
        if record["build_result"]["status"] == "succeeded":
            break
        if record["build_result"]["status"] == "failed":
            raise RuntimeError(record["build_result"].get("error", "build failed"))
        if time.monotonic() >= deadline:
            raise TimeoutError("repository build is still pending")
        time.sleep(2)
    artifact = repo.blob(record["manifest"]["artifact"], submission)
    verify(artifact, record["manifest"], submission)
    repo.call(base + submission + "/review", "POST", dict(
        decision="approved", categories=categories, trust_score=4,
        note="Reviewed the pinned PiFlow source and matched the isolated build against Arrow IPC and preview fixtures."),
        admin=True)
    public = repo.call(f"/v1/operators/{public_name}/{version}")
    assert public["source_public"] and repo.blob(public["provenance"]["source_archive"]) == source
    assert repo.blob(public["artifact"]) == artifact
    return sha256(artifact), source_ref["sha256"]


def authenticated(parser):
    parser.add_argument("--url", default="https://repo.conox.cn")
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password-file", type=Path)
    auth.add_argument("--admin-ssh")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    authenticated(parser)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--upstream-checkout", type=Path)
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("--kind", choices=("python", "spark"), required=True)
    parser.add_argument("operators", nargs="*")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost","127.0.0.1","::1"}):
        parser.error("remote publication requires HTTPS")
    spark = args.kind == "spark"
    selected = [n for n, s in SPECS.items() if n not in EXISTING_SCALA and (s["mode"] == "spark_batch") == spark]
    if args.operators:
        if not set(args.operators) <= set(selected):
            parser.error("choose operators matching --kind")
        selected = args.operators
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    repo = Repository(args.url)
    repo.login(args)
    token_id = None
    errors = []
    try:
        versions = {(r["name"],r["version"]) for r in repo.call("/v1/operators")}
        builds = {"piflow-ecoflow-spark@1.0" if spark else "python-arrow@2.0"}
        runtime = next(r for r in repo.call("/v1/runtimes") if r["name"] + "@" + r["version"] in builds)
        docker = shlex.split(args.docker)
        subprocess.run(docker + ["image","inspect",runtime["image"]], stdout=subprocess.DEVNULL, check=True)
        pending = {(r["manifest"]["name"], r["manifest"]["version"]): r
                   for r in repo.call("/api/admin/submissions", admin=True)
                   if r["status"] == "pending" and r["submitter"] == "dacp-examples"}
        token = repo.call("/api/admin/tokens", "POST", {"submitter": "dacp-examples"}, admin=True)
        token_id, repo.token = token["id"], token["token"]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [(name, pool.submit(publish_one, repo, name, runtime, args.output, docker, spark,
                                          pending, versions, args.upstream_checkout, args.version)) for name in selected]
            for name, future in futures:
                try:
                    future.result()
                except Exception as error:
                    errors.append(name)
                    print("FAILED", name, str(error), flush=True)
    finally:
        if token_id:
            repo.call("/api/admin/tokens/" + token_id, "DELETE", admin=True)
        repo.call("/api/admin/logout", "POST", {}, admin=True)
    if errors:
        raise SystemExit("Unpublished: " + ", ".join(errors))


if __name__ == "__main__":
    main()
