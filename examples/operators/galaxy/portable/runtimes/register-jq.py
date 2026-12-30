#!/usr/bin/env python3
"""Register a verified Galaxy jq runtime with the existing Python source builder."""

import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from publish import Repository, hash_bytes

JQ_SHA256 = "b1c22172dd303f3be49e935aa56aa48a8b7a46e0bc838b4997d3bb451495870f"
LICENSE_SHA256 = "ad2b4a266b2268939c1446979759706077421cf906a203aa188c6f396e8cfd74"
REGISTRY_ID = ("galaxy-jq", "1.0")


def verify_archive(archive, image):
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        entries = json.load(tar.extractfile("manifest.json"))
        if len(entries) != 1:
            raise ValueError("expected one Docker image")
        manifest = entries[0]
        config = tar.extractfile(manifest["Config"]).read()
        if "sha256:" + hash_bytes(config) != image:
            algorithm, digest = image.split(":", 1)
            index = json.load(tar.extractfile("index.json"))
            if algorithm != "sha256" or image not in {entry["digest"] for entry in index["manifests"]}:
                raise ValueError("archive image identity does not match Docker")
            content = tar.extractfile("blobs/sha256/" + digest).read()
            if hash_bytes(content) != digest or json.loads(content)["config"]["digest"] != "sha256:" + hash_bytes(config):
                raise ValueError("archive manifest digest or config identity differs")
        definition = json.loads(config)
        if (definition["os"], definition["architecture"]) != ("linux", "amd64"):
            raise ValueError("jq binary requires Linux amd64")
        wanted = {
            "opt/galaxy/bin/jq": JQ_SHA256,
            "opt/galaxy/licenses/jq.COPYING": LICENSE_SHA256,
        }
        for layer in manifest["Layers"][-2:]:
            with tarfile.open(fileobj=tar.extractfile(layer), mode="r|*") as contents:
                for entry in contents:
                    path = entry.name.removeprefix("./")
                    if path in wanted:
                        if hash_bytes(contents.extractfile(entry).read()) != wanted.pop(path):
                            raise ValueError(f"upstream asset digest mismatch: {path}")
        if wanted:
            raise ValueError("archive is missing jq or its COPYING file")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--archive", required=True, type=Path)
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--password-file", type=Path)
    auth.add_argument("--admin-ssh")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
        parser.error("remote runtime registration requires HTTPS")
    archive = args.archive.read_bytes()
    verify_archive(archive, args.image)
    repo = Repository(args.url)
    runtimes = {(r["name"], r["version"]): r for r in repo.call("/v1/runtimes")}
    if REGISTRY_ID in runtimes:
        assert runtimes[REGISTRY_ID]["image"] == args.image
        print("Runtime already registered")
        return

    password = (args.password_file.read_text() if args.password_file else subprocess.check_output(
        ["ssh", "-o", "BatchMode=yes", args.admin_ssh, "cat /var/lib/conox-sites/repository/.admin/bootstrap-password"],
        text=True)).strip()
    repo.call("/api/admin/login", "POST", {"password": password}, private=True)
    try:
        digest = hash_bytes(archive)
        repo.call("/api/admin/blobs/sha256/" + digest, "PUT", data=archive, private=True)
        repo.call("/api/admin/runtimes", "POST", dict(
            name=REGISTRY_ID[0], version=REGISTRY_ID[1], image=args.image,
            description="Linux amd64 jq 1.8.2 and the shared XStream Python and Arrow SDK. "
                        "The archive includes the upstream jq license and dependency notices.",
            archive=dict(sha256=digest, size=len(archive), filename="galaxy-jq-runtime.tar.gz"),
            executors=["python"], dependencies={"jq": "1.8.2", "python": "3.12", "pyarrow": "23.0.1"},
            build=runtimes[("python-arrow", "2.0")]["build"]), private=True)
    finally:
        repo.call("/api/admin/logout", "POST", {}, private=True)
    registered = next(r for r in repo.call("/v1/runtimes") if (r["name"], r["version"]) == REGISTRY_ID)
    assert registered["image"] == args.image
    print("Registered", "@".join(REGISTRY_ID), args.image)


if __name__ == "__main__":
    main()
