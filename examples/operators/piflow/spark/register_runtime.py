#!/usr/bin/env python3
"""Register the tested shared EcoFlow Spark execution and Scala build image."""

import argparse
import json
from pathlib import Path
import sys
import tarfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repository_publish import Repository, authenticated, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    authenticated(parser)
    parser.add_argument("--image", required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    if urlsplit(args.url).scheme != "https":
        parser.error("runtime registration requires HTTPS")
    with tarfile.open(args.archive, "r:*") as archive:
        config_path = json.load(archive.extractfile("manifest.json"))[0]["Config"]
        config = archive.extractfile(config_path).read()
        if args.image != "sha256:" + sha256(config):
            digest = args.image.removeprefix("sha256:")
            oci = archive.extractfile("blobs/sha256/" + digest).read()
            if sha256(oci) != digest or json.loads(oci)["config"]["digest"] != "sha256:" + sha256(config):
                raise ValueError("Docker image identity does not match the archive")
    platform = json.loads(config)
    if (platform["os"], platform["architecture"]) != ("linux", "amd64"):
        raise ValueError("expected a Linux amd64 Spark runtime")
    repo = Repository(args.url)
    name, version = "piflow-ecoflow-spark", "1.0"
    current = next((r for r in repo.call("/v1/runtimes") if (r["name"], r["version"]) == (name, version)), None)
    if current is not None:
        assert current["image"] == args.image, "runtime is already registered with a different image"
        print("Shared Spark runtime already registered")
        return
    repo.login(args)
    try:
        descriptor = repo.store(args.archive.read_bytes(), "piflow-ecoflow-spark-runtime.tar.gz", admin=True)
        repo.call("/api/admin/runtimes", "POST", dict(
            name=name, version=version, image=args.image, archive=descriptor, executors=["jvm"],
            description="PiFlow EcoFlow on Spark 4.0.1, Scala 2.13 and Java 17 with the shared XStream SDK.",
            dependencies={"spark": "4.0.1", "scala": "2.13.16", "java": "17"},
            build=dict(image=args.image, archive=descriptor, languages=["scala"])), admin=True)
    finally:
        repo.call("/api/admin/logout", "POST", {}, admin=True)
    public = next(r for r in repo.call("/v1/runtimes") if (r["name"], r["version"]) == (name, version))
    assert public["archive"] == descriptor and public["image"] == args.image
    print("Registered shared PiFlow Spark runtime", args.image, flush=True)


if __name__ == "__main__":
    main()
