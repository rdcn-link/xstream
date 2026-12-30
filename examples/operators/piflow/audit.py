#!/usr/bin/env python3
"""Audit the PiFlow catalog subset and verify its public provenance and packages."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import subprocess
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def audit(origin, checkout, reports, output):
    inventory = json.loads((HERE / "inventory.json").read_bytes())
    expected = {row["operator"]: row for row in inventory["operators"] if row["status"] == "published"}
    extended = json.loads((HERE / "additional-inventory.json").read_bytes())
    expected.update({row["operator"]: row for row in extended})
    if checkout:
        for row in inventory["operators"]:
            raw = subprocess.check_output(["git", "-C", str(checkout), "show",
                                           inventory["commit"] + ":" + row["source"]])
            assert sha256(raw) == row["sha256"], row["source"]
        for row in extended:
            for path, digest in row["sources"].items():
                raw = subprocess.check_output(["git", "-C", str(checkout), "show", row["commit"] + ":" + path])
                assert sha256(raw) == digest, path

    def fetch(path):
        with urlopen(origin + path, timeout=60) as response:
            return response.read()

    def download(reference):
        name = quote(reference["filename"])
        data = fetch(f"/v1/blobs/sha256/{reference['sha256']}/{name}")
        assert len(data) == reference["size"] and sha256(data) == reference["sha256"], name
        return data

    public = json.loads(fetch("/v1/operators"))
    published = {}
    for item in public:
        name = item["name"]
        if name.startswith("piflow_"):
            versions = published.setdefault(name, [])
            versions.append(item)
    assert published.keys() == expected.keys(), {"missing": sorted(expected.keys()-published.keys()),
                                               "extra": sorted(published.keys()-expected.keys())}

    def check(name):
        item = max(published[name], key=lambda v: tuple(map(int, v["version"].split("."))))
        route = f"/operators/{name}/{item['version']}"
        evidence = item["provenance"]
        assert item["source_public"] is True and evidence["license"] == "Apache-2.0"
        docs = item["documentation"]
        assert docs["inputs"].keys() == item["inputs"].keys()
        assert docs["outputs"].keys() == item["outputs"].keys()
        assert docs["parameters"].keys() == item["parameters"]["properties"].keys()
        archive = download(evidence["source_archive"])
        if "license_file" in evidence:
            download(evidence["license_file"])
        else:
            with ZipFile(io.BytesIO(archive)) as bundle:
                assert b"Apache License" in bundle.read("LICENSE")
        download(item["artifact"])
        detail = fetch(route)
        assert b"Browse source code" in detail and b"Operator usage example" in detail
        assert b"Source code" in fetch(route+"/source")
        verified = reports / f"{name}-verification.json" if reports else None
        result = {"operator": f"{name}@{item['version']}", "artifact_sha256": item["artifact"]["sha256"],
                  "source_sha256": evidence["source_archive"]["sha256"], "status": "passed"}
        upstream = expected[name]
        if "sources" in upstream:
            assert evidence["source_revision"] == upstream["commit"]
            assert result["source_sha256"] == upstream["archive_sha256"]
            assert result["artifact_sha256"] == upstream["artifact_sha256"]
            with ZipFile(io.BytesIO(archive)) as bundle:
                for path, digest in upstream["sources"].items():
                    assert sha256(bundle.read("upstream/" + path)) == digest
                assert bundle.read("job.yaml").decode() == docs["example_job"]
            result["checks"] = upstream
        if verified is not None and verified.exists():
            row = json.loads(verified.read_bytes())
            assert row["status"] == "passed" and row["operator"] == result["operator"]
            assert row["sha256"] == result["artifact_sha256"] and row["source_sha256"] == result["source_sha256"]
            assert evidence["source_revision"] == inventory["commit"]
            with ZipFile(io.BytesIO(archive)) as bundle:
                upstream = expected[name]
                assert sha256(bundle.read("upstream/" + upstream["source"])) == upstream["sha256"]
                assert "job.yaml" in bundle.namelist()
            result["checks"] = row
        return result

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(check, sorted(expected)))
    revisions = sorted({inventory["commit"], *(row["commit"] for row in extended)})
    audit_result = {"status": "passed", "repository": origin, "pinned_revisions": revisions,
                    "published_names": len(published), "upstream_inventory": len(inventory["operators"]),
                    "operators": results}
    if output:
        output.write_text(json.dumps(audit_result, indent=2) + "\n")
    print("Verified public PiFlow operator names:", len(results), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default="https://repo.conodata.cn")
    parser.add_argument("--upstream-checkout", type=Path)
    parser.add_argument("--reports", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    audit(args.repository.rstrip("/"), args.upstream_checkout, args.reports, args.output)
