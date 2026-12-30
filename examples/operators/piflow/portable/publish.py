#!/usr/bin/env python3
"""Build, verify and publish portable PiFlow adaptations."""

import argparse
import base64
import io
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import socketserver
import struct
import subprocess
import sys
import tempfile
from threading import Thread
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

import pyarrow as pa
import yaml

from catalog import CATALOG, ItemsFixture

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from repository_publish import (Repository, archive, authenticated, parse_frames, save_json, sha256, submit_candidate, write_input)

SOURCE_REPOSITORY = "https://github.com/cas-bigdatalab/piflow"
SOURCE_ROOT = "piflow-bundle/src/main/scala/cn/piflow/bundle/"
VERSION = "1.0"


def read_source(checkout, commit, path):
    return subprocess.check_output(["git", "-C", str(checkout), "show", commit + ":" + path])


def fixture_ports(operator):
    fixture = operator["fixture"]
    if fixture is None:
        return {}
    if isinstance(fixture, dict) and not isinstance(fixture, ItemsFixture):
        return fixture
    return {"source": fixture}


def input_type(value):
    if isinstance(value, bytes):
        return "bytes"
    if isinstance(value, ItemsFixture):
        return "items"
    return "records"


def fixture_files(operator):
    inputs, bindings, steps, files, descriptions, types = {}, {}, [], {}, {}, {}
    for port, value in sorted(fixture_ports(operator).items()):
        view = input_type(value)
        types[port] = {"representations": [view], "formats": []}
        step_id = "read_" + port
        bindings[port] = step_id
        if view == "items":
            for filename, data in value.items():
                files[f"fixtures/{port}/{filename}"] = data
            steps.append(dict(id=step_id, operator="folder_items_source@1.0", inputs={},
                              params={"uri": "context:/piflow/" + port, "recursive": False}))
            descriptions[port] = "Items stream with file references. Matching Items are opened using their bytes view."
            inputs[port] = value
            continue
        if view == "records":
            inputs[port] = table = pa.Table.from_pylist(value)
            descriptions[port] = "Arrow records. The example uses " + ", ".join(table.column_names) + "."
            file_data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in value).encode()
            extension = "jsonl"
        else:
            inputs[port] = file_data = value
            extension = operator.get("extension", "xml" if operator["group"] == "XML" else "json")
            descriptions[port] = f"One {extension.upper()} bytes stream."
        filename = f"{port}.{extension}"
        files["fixtures/" + filename] = file_data
        steps.append(dict(id=step_id, operator="item_source@1.0", inputs={},
                          params={"uri": "context:/piflow/" + filename, "view": view}))
    return inputs, bindings, steps, files, descriptions, types


def vendored_wheels(lock_name):
    lock = json.loads((HERE.parent / lock_name).read_bytes())
    files = {}
    for wheel, digest in lock.items():
        payload = (HERE.parent / "target" / "excel-deps" / wheel).read_bytes()
        assert sha256(payload) == digest, wheel
        with ZipFile(io.BytesIO(payload)) as distribution:
            for entry in distribution.infolist():
                if entry.is_dir():
                    continue
                files["src/" + entry.filename] = distribution.read(entry)
                if ".dist-info/" in entry.filename and "LICENSE" in entry.filename.upper():
                    files["licenses/" + wheel + "/" + Path(entry.filename).name] = distribution.read(entry)
    files[Path(lock_name).name] = (json.dumps(lock, indent=2) + "\n").encode()
    return files


def prepare(name, operator, runtime, checkout):
    commit = operator["commit"]
    path = SOURCE_ROOT + operator["source"]
    original = read_source(checkout, commit, path)
    license_text = read_source(checkout, commit, "LICENSE")
    entrypoint = "xstream_piflow_" + name
    public_name = "piflow_" + name
    params = operator["params"]
    inputs, source_ref, steps, files, input_docs, types = fixture_files(operator)
    view = operator["output_view"]
    views = view if isinstance(view, dict) else {"result": view}
    version = operator.get("version", VERSION)
    steps.append(dict(id="process", operator=public_name + "@" + version, inputs=source_ref, params=params))
    result_bindings = {port: "process" if port == "result" else "process:" + port for port in views}
    steps.append(dict(id="receive", operator="client_sink@1.0", inputs=result_bindings))
    example = yaml.safe_dump(dict(name=operator["title"], steps=steps), allow_unicode=True, sort_keys=False)
    properties = operator["schema"]
    output_docs = operator.get("output_descriptions", {
        port: f"{representation.capitalize()} stream. {operator['description']}" for port, representation in views.items()})
    documentation = dict(inputs=input_docs, outputs=output_docs,
                         parameters={key: dict(description=declaration["description"],
                                              help=declaration["description"], example=params[key])
                                     for key, declaration in properties.items()}, example_job=example)
    evidence = {"repository": SOURCE_REPOSITORY, "commit": commit, "operator": public_name,
                "sources": {path: sha256(original)}}
    files.update({"src/" + entrypoint + ".py":
                  f"from piflow_portable import start\n\nif __name__ == '__main__':\n    start({name!r}, {view!r})\n".encode(),
                  "src/piflow_portable.py": (HERE / "adapter.py").read_bytes(),
                  "src/piflow_documents.py": (HERE / "documents.py").read_bytes(),
                  "src/piflow_collections.py": (HERE / "collections_ops.py").read_bytes(),
                  "src/piflow_tabular.py": (HERE / "tabular.py").read_bytes(),
                  "src/piflow_rdf.py": (HERE / "rdf_ops.py").read_bytes(),
                  "src/piflow_reference_data.py": (HERE / "reference_data.py").read_bytes(),
                  "src/piflow_workbooks.py": (HERE / "workbooks.py").read_bytes(),
                  "LICENSE": license_text, "job.yaml": example.encode(),
                  "source-manifest.json": (json.dumps(evidence, indent=2) + "\n").encode(),
                  "upstream/" + path: original})
    if name == "word_spliter":
        lock = json.loads((HERE / "jieba-dependencies.json").read_bytes())
        license_file = HERE.parent / "target/excel-deps/jieba-0.42.1-LICENSE"
        source_license = license_file.read_bytes()
        assert sha256(source_license) == lock[license_file.name]
        files["licenses/jieba/LICENSE"] = source_license
        files["jieba-dependencies.json"] = (HERE / "jieba-dependencies.json").read_bytes()
    if name == "excel_write_sort":
        files["src/piflow_excel_writer.py"] = (HERE.parent / "operators/excel_write.py").read_bytes()
        files["src/dacp_piflow_support.py"] = (HERE.parent / "operators/support.py").read_bytes()
    if "wheel_lock" in operator:
        files.update(vendored_wheels(operator["wheel_lock"]))
    if operator.get("runtime") == "piflow-sequence":
        files["sequence-requirements.txt"] = (HERE / "sequence-requirements.txt").read_bytes()
    supporting = operator.get("supporting_source", ["util/CleanUtil.scala"] if operator["group"] == "Data cleaning" else [])
    for utility in supporting:
        support = SOURCE_ROOT + utility
        original_support = read_source(checkout, commit, support)
        files["upstream/" + support] = original_support
        evidence["sources"][support] = sha256(original_support)
    files["source-manifest.json"] = (json.dumps(evidence, indent=2) + "\n").encode()
    manifest = dict(api_version=2, name=public_name, version=version,
                    role="transform" if types else "source", type="sdk",
                    description=operator["description"], icon={"path": "M3 5h18v14H3zM3 10h18M9 5v14"},
                    inputs=types, outputs={port: {"view": value} for port, value in views.items()},
                    parameters={"type": "object", "properties": properties, "required": list(properties),
                                "additionalProperties": False},
                    documentation=documentation, runtime={key: runtime[key] for key in ("image", "archive")},
                    execution={"executor": "python", "entrypoint": entrypoint, "config": {}},
                    build={"language": "python"}, source_public=True,
                    provenance=dict(license="Apache-2.0", source_repository=SOURCE_REPOSITORY, source_revision=commit,
                                    build_instructions=f"Build the Python SDK adapter in src/ with {runtime['name']}@{runtime['version']}."
                                                       " See job.yaml for an example using the supplied fixtures."))
    return manifest, archive(files), license_text, inputs, evidence


def item_payloads(root, inputs, params):
    raw = {port: value for port, value in inputs.items() if not isinstance(value, ItemsFixture)}
    write_input(root, raw, params)
    manifest = json.loads((root / "manifest.json").read_bytes())
    files = {}
    schema = pa.schema([pa.field(n, pa.string(), nullable=n == "views")
                        for n in ("uri", "name", "kind", "format", "views", "metadata")],
                       metadata={"xstream.view": "items", "xstream.view.version": "1", "xstream.descriptor": '{"version":1}'})
    for port, fixture in inputs.items():
        if not isinstance(fixture, ItemsFixture):
            continue
        rows = []
        for path, data in fixture.items():
            uri = f"context:/piflow/{port}/{path}"
            files[uri] = data
            rows.append(dict(uri=uri, name=path, kind="data", format=Path(path).suffix[1:],
                             views='["bytes"]', metadata="{}"))
        with (root / (port + ".arrow")).open("wb") as stream:
            with pa.ipc.new_stream(stream, schema) as writer:
                writer.write_table(pa.Table.from_pylist(rows, schema=schema))
        manifest.append(dict(port=port, file=port + ".arrow", representation="items", format="items"))
    save_json(root / "manifest.json", manifest)
    return files


def run_with_items(run, path, files):
    if not files:
        return run("operator", "/input", "/input/params.json")

    class Handler(socketserver.StreamRequestHandler):
        def reply(self, message):
            payload = json.dumps(message).encode()
            self.wfile.write(struct.pack(">I", len(payload)) + payload)

        def handle(self):
            length = struct.unpack(">I", self.rfile.read(4))[0]
            request = json.loads(self.rfile.read(length))
            data = files[request["uri"]]
            if request["view"] != "bytes":
                self.reply({"ok": False, "error": "fixture provides bytes only"})
                return
            self.reply({"ok": True})
            payload = pa.table({"data": pa.array([data[i:i+7] for i in range(0, len(data), 7)], type=pa.binary())})
            buffer = pa.BufferOutputStream()
            with pa.ipc.new_stream(buffer, payload.schema) as writer:
                writer.write_table(payload, max_chunksize=2)
            self.wfile.write(buffer.getvalue().to_pybytes())
            self.reply({"complete": True})

    with socketserver.UnixStreamServer(str(path), Handler) as service:
        path.chmod(0o666)
        thread = Thread(target=service.serve_forever)
        thread.start()
        try:
            return run("operator", "/input", "/input/params.json")
        finally:
            service.shutdown()
            thread.join()


def workbook_cells(raw, sheets):
    with ZipFile(io.BytesIO(raw)) as archive:
        return [
            [part.text for part in ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml")).iter()
             if part.tag.endswith("}t")]
            for index in range(1, sheets+1)
        ]


def execute(artifact, image, entrypoint, docker, inputs, params, view, preview):
    with tempfile.TemporaryDirectory(prefix="piflow-portable-") as directory:
        root = Path(directory)
        root.chmod(0o755)
        (root / "operator.zip").write_bytes(artifact)
        item_data = item_payloads(root, inputs, params)
        descriptors = {}
        for name, value in inputs.items():
            if isinstance(value, ItemsFixture):
                descriptors[name] = dict(representations=["items"], formats=["items"], certainty="known")
            elif isinstance(value, bytes):
                descriptors[name] = dict(representations=["bytes"], formats=["binary"], certainty="known",
                                         sample=dict(representation="bytes", format="binary", truncated=False,
                                                     data_base64=base64.b64encode(value).decode()))
            else:
                schema = base64.b64encode(value.schema.serialize().to_pybytes()).decode()
                descriptors[name] = dict(representations=["records"], formats=["arrow"], certainty="known", schema=schema,
                                         sample=dict(representation="records", format="json",
                                                     truncated=False, rows=value.to_pylist()))
        save_json(root / "infer.json", dict(inputs=descriptors, params=params, preview=dict(max_rows=10, max_bytes=2048)))
        command = docker + ["run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                            "--security-opt", "no-new-privileges", "--memory", "512m", "--pids-limit", "64",
                            "-e", "OPENBLAS_NUM_THREADS=1", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m",
                            "-v", f"{root}:/input:ro",
                            "--entrypoint", "/usr/local/bin/python", image, "-c",
                            "import runpy,sys;sys.path.insert(0,'/input/operator.zip');"
                            f"runpy.run_module({entrypoint!r},run_name='__main__')"]

        def run(*args):
            result = subprocess.run(command + list(args), capture_output=True, timeout=120)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors="replace")[-4000:])
            return result.stdout

        views = view if isinstance(view, dict) else {"result": view}
        inferred = json.loads(run("infer", "/input/infer.json"))["outputs"]
        assert inferred.keys() == views.keys()
        for port, representation in views.items():
            if inferred[port]["representations"] != [representation] or (preview and "sample" not in inferred[port]):
                raise ValueError(f"expected {representation} result for {port}, found {inferred[port]!r}")
        result = parse_frames(run_with_items(run, root / "item-access.sock", item_data), views)
        return result if isinstance(view, dict) else result["result"]


def publish(repo, name, spec, runtime, args, pending, versions):
    manifest, source, license_text, inputs, evidence = prepare(name, spec, runtime, args.checkout)
    public_name = manifest["name"]
    version = manifest["version"]
    if (public_name, version) in versions:
        print("EXISTS", public_name, flush=True)
        return
    preview = not any(isinstance(value, ItemsFixture) for value in inputs.values()) and name not in {"excel_write_multiple_sheets", "excel_write_sort"}

    def verify(artifact, candidate, submission):
        docker = shlex.split(args.docker)
        image = runtime["image"]
        environment = candidate.get("environment")
        if environment:
            image = environment["image"]
            present = subprocess.run(docker + ["image", "inspect", image], capture_output=True)
            if present.returncode:
                data = repo.blob(environment["archive"], submission)
                subprocess.run(docker + ["load"], input=data, capture_output=True, timeout=180, check=True)
        actual = execute(artifact, image, manifest["execution"]["entrypoint"],
                         docker, inputs, spec["params"], spec["output_view"], preview)
        if name in {"excel_write_multiple_sheets", "excel_write_sort"}:
            actual = workbook_cells(actual, 2 if name == "excel_write_multiple_sheets" else 1)
        if actual != spec["expected"]:
            raise ValueError(f"expected {spec['expected']!r}, got {actual!r}")

    artifact_digest, source_digest = submit_candidate(repo, manifest, source, license_text, pending,
                                                      verify, ["PiFlow", spec["group"]])
    save_json(args.output / (public_name + ".json"), dict(evidence, version=version, artifact_sha256=artifact_digest,
                                                          archive_sha256=source_digest, status="passed"))
    print("PUBLISHED", public_name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    authenticated(parser)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("operators", nargs="*")
    args = parser.parse_args()
    origin = urlsplit(args.url)
    if origin.scheme != "https" and not (origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"}):
        parser.error("remote publication requires HTTPS")
    selected = args.operators or list(CATALOG)
    if set(selected) - CATALOG.keys():
        parser.error("unknown portable operator")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    repo = Repository(args.url)
    versions = {(entry["name"], entry["version"]) for entry in repo.call("/v1/operators")}
    runtimes = {(entry["name"],entry["version"]): entry for entry in repo.call("/v1/runtimes")}

    def runtime_for(name):
        if name == "word_spliter":
            return runtimes["python-jieba", "1.0"]
        operator = CATALOG[name]
        if "runtime" in operator:
            return runtimes[operator["runtime"], "1.0"]
        values = fixture_ports(operator).values()
        needs_items = any(isinstance(value, ItemsFixture) for value in values)
        return runtimes["python-arrow", "2.1" if needs_items else "2.0"]
    pending = {}
    token_id = None
    errors = []
    repo.login(args)
    try:
        pending = {(entry["manifest"]["name"], entry["manifest"]["version"]): entry
                   for entry in repo.call("/api/admin/submissions", admin=True)
                   if entry["status"] == "pending" and entry["submitter"] == "dacp-examples"}
        token = repo.call("/api/admin/tokens", "POST", {"submitter": "dacp-examples"}, admin=True)
        token_id, repo.token = token["id"], token["token"]
        with ThreadPoolExecutor(max_workers=args.workers) as workers:
            futures = {name: workers.submit(publish, repo, name, CATALOG[name], runtime_for(name), args, pending, versions)
                       for name in dict.fromkeys(selected)}
            for name, future in futures.items():
                try:
                    future.result()
                except Exception as exc:
                    errors.append(name)
                    print("FAILED", name, str(exc), flush=True)
    finally:
        try:
            if token_id:
                repo.call("/api/admin/tokens/" + token_id, "DELETE", admin=True)
        finally:
            repo.call("/api/admin/logout", "POST", {}, admin=True)
    if errors:
        raise SystemExit("Unpublished: " + ", ".join(errors))


if __name__ == "__main__":
    main()
