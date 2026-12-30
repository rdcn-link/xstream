#!/usr/bin/env python3
"""Verify the Galaxy catalog, public source and artifacts, and runnable sample jobs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import shlex
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZipFile

import yaml

from publish import documentation
from specs import all_specs

HERE = Path(__file__).resolve().parent
GALAXY = HERE.parent


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def get(url, path, wait=0):
    end = time.monotonic() + wait
    while True:
        try:
            with urlopen(url + path, timeout=30) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as error:
            if isinstance(error, HTTPError) and error.code not in {404, 429, 502, 503, 504}:
                raise
            if time.monotonic() >= end:
                raise
            time.sleep(3)


def blob(url, reference):
    body = get(url, f"/v1/blobs/sha256/{reference['sha256']}/{quote(reference['filename'])}", wait=25)
    assert sha256(body) == reference["sha256"] and len(body) == reference["size"]
    return body


def verify_public(url, spec, reports, wait):
    name = spec.operator
    manifest = json.loads(get(url, f"/v1/operators/{name}/1.0", wait))
    assert manifest["name"] == name and manifest["version"] == "1.0"
    assert manifest["role"] == "transform" and manifest["type"] == "sdk"
    assert manifest["outputs"] == {"result": {"view": "bytes"}}
    assert manifest["execution"]["executor"] == "python"
    assert manifest["source_public"] is True and "Galaxy" in manifest["categories"]
    assert manifest["documentation"] == documentation(spec)
    artifact = blob(url, manifest["artifact"])
    with ZipFile(io.BytesIO(artifact)) as package:
        assert package.testzip() is None
        assert f"{name}.pyc" in package.namelist()
    public_source = blob(url, manifest["provenance"]["source_archive"])
    with ZipFile(io.BytesIO(public_source)) as package:
        assert package.testzip() is None
        assert {"LICENSE", "NOTICE", "README.md", "README_zh.md", "fixtures.json", "job.yaml"} <= set(package.namelist())
        upstream = json.loads(package.read("upstream-manifest.json"))
        assert upstream["repository"] == manifest["provenance"]["source_repository"]
        assert upstream["revision"] == manifest["provenance"]["source_revision"]
        assert set(upstream["files"]) == {"upstream/" + path for path in (*spec.upstream[1:], "LICENSE")}
        for path, digest in upstream["files"].items():
            assert sha256(package.read(path)) == digest
        with ZipFile(io.BytesIO(artifact)) as built:
            assert ".dacp-build.json" in built.namelist()
            assert name in json.loads(built.read(".dacp-build.json"))["python_process_modules"]
    report = json.loads((reports / (name + "-test.json")).read_text())
    assert report["status"] == "passed" and report["artifact_sha256"] == manifest["artifact"]["sha256"]
    return {"operator": name + "@1.0", "artifact_sha256": manifest["artifact"]["sha256"],
            "source_sha256": manifest["provenance"]["source_archive"]["sha256"],
            "upstream_revision": upstream["revision"], "artifact_tests": report}


def write_config(url, work, name):
    inputs = work / "inputs"
    inputs.mkdir(exist_ok=True)
    config = work / (name + "-engine.yaml")
    config.write_text(yaml.safe_dump({
        "datasets": {"galaxy": {"provider": "directory", "source": {"root": str(inputs)}}},
        "remote_operator_library_urls": [url],
        "operator_cache": str(work / "engine-cache"),
        "execution_directory": str(work / "engine-executions" / name),
        "max_concurrent_tasks": 3,
        "nodes": [],
    }))
    return config, inputs


def verify_sample(spec, runner, config, inputs, prefix):
    for port, data in spec.cases[0].inputs.items():
        (inputs / f"{spec.name}-{port}.{spec.port_format(port)}").write_bytes(data)
    job = inputs.parent / (spec.name + ".yaml")
    job.write_text(documentation(spec)["example_job"], encoding="utf-8")
    process = subprocess.run(prefix + [str(runner), str(config), str(job)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=150)
    if process.returncode != 0:
        raise RuntimeError(process.stderr.decode(errors="replace")[-4000:])
    assert process.stdout == spec.cases[0].expected, (spec.name, process.stdout[:150])
    return sha256(process.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://repo.conox.cn")
    parser.add_argument("--artifact-tests", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--runner-prefix", default="")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--wait", type=int, default=420)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("operators", nargs="*")
    args = parser.parse_args()
    specs = all_specs()
    selected = args.operators or list(specs)
    url = args.url.rstrip("/")
    if args.runner and not args.work:
        parser.error("--runner requires --work")
    if args.runner:
        args.work.mkdir(parents=True, exist_ok=True)

    def validate(name):
        spec = specs[name]
        checked = verify_public(url, spec, args.artifact_tests, args.wait)
        if args.runner:
            config, inputs = write_config(url, args.work.resolve(), name)
            checked["engine_output_sha256"] = verify_sample(spec, args.runner.resolve(),
                                                              config, inputs, shlex.split(args.runner_prefix))
        print("PASS", checked["operator"], flush=True)
        return checked

    outcomes = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = [(name, pool.submit(validate, name)) for name in selected]
        for name, task in tasks:
            try:
                outcomes.append(task.result())
            except Exception as error:
                print("FAIL", name, str(error), flush=True)
                outcomes.append({"operator": name, "error": str(error)})
    failed = [row for row in outcomes if "error" in row]

    public = json.loads(get(url, "/v1/operators", args.wait))
    galaxy = {v["name"] for v in public if v["name"].startswith("galaxy_")}
    originals = {s["name"] for s in json.loads((GALAXY / "catalog.json").read_bytes()).values()}
    expected = originals | {spec.operator for spec in specs.values()}
    count_ok = bool(args.operators) or galaxy == expected
    output = dict(status="passed" if not failed and count_ok else "failed", distinct_operators=len(galaxy),
                  distinct_scala_operators=len(galaxy & originals), verified_adapters=len(outcomes) - len(failed),
                  operators=outcomes)
    if galaxy != expected:
        output.update(missing=sorted(expected - galaxy), additional=sorted(galaxy - expected))
    write_json(args.output, output)
    if failed or not count_ok:
        raise SystemExit("Galaxy catalog audit failed")


if __name__ == "__main__":
    main()
