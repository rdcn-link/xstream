#!/usr/bin/env python3
"""Register a pinned PiFlow adaptation runtime image."""

import argparse
import json
from pathlib import Path
import tarfile

from repository_publish import Repository, authenticated, sha256

RUNTIMES = {
    "python": ("python-arrow", "2.1", "python-arrow", "2.0", "Python Arrow runtime with XStream Item access"),
    "jieba": ("python-jieba", "1.0", "python-arrow", "2.0", "Python Arrow runtime with the Jieba 0.42.1 tokenizer"),
    "spark": ("piflow-spark-ml", "1.0", "piflow-ecoflow-spark", "1.0", "PiFlow Spark ML on Spark 4.0.1 and Java 17"),
    "sequence": ("piflow-sequence", "1.0", "python-arrow", "2.1", "Python Arrow runtime with Biopython for flat-file parsers"),
}
DEPENDENCIES = {"jieba": {"jieba": "0.42.1"}, "sequence": {"biopython": "1.85", "numpy": "2.2.6"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    authenticated(parser)
    parser.add_argument("kind", choices=RUNTIMES)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not args.url.startswith("https://"):
        parser.error("runtime registration requires HTTPS")
    with tarfile.open(args.archive, "r:*") as archive:
        config_path = json.load(archive.extractfile("manifest.json"))[0]["Config"]
        config = archive.extractfile(config_path).read()
        config_id = "sha256:" + sha256(config)
        image = config_id
        if "index.json" in archive.getnames():
            candidates = json.load(archive.extractfile("index.json"))["manifests"]
            matching = []
            for descriptor in candidates:
                digest = descriptor["digest"]
                content = archive.extractfile("blobs/sha256/" + digest.removeprefix("sha256:")).read()
                if sha256(content) == digest.removeprefix("sha256:") and json.loads(content).get("config", {}).get("digest") == config_id:
                    matching.append(digest)
            if len(set(matching)) != 1:
                parser.error("expected one Docker image manifest matching the archive configuration")
            image = matching[0]
    os_info = json.loads(config)
    if (os_info["os"], os_info["architecture"]) != ("linux", "amd64"):
        parser.error("expected a Linux amd64 image")
    name, version, old_name, old_version, description = RUNTIMES[args.kind]
    repo = Repository(args.url)
    runtime = {(item["name"], item["version"]): item for item in repo.call("/v1/runtimes")}
    if (name, version) in runtime:
        assert runtime[name, version]["image"] == image, "a different image is registered"
        print("EXISTS", name, version)
        return
    previous = runtime[old_name, old_version]
    repo.login(args)
    try:
        archive = repo.store(args.archive.read_bytes(), f"{name}-{version}.tar.gz", admin=True)
        repo.call("/api/admin/runtimes", "POST", dict(name=name, version=version, image=image, archive=archive,
                  executors=previous["executors"], dependencies={**previous["dependencies"], **DEPENDENCIES.get(args.kind, {})},
                  build=previous["build"], description=description), admin=True)
    finally:
        repo.call("/api/admin/logout", "POST", {}, admin=True)
    public = next(item for item in repo.call("/v1/runtimes") if (item["name"], item["version"]) == (name, version))
    assert public["image"] == image and public["archive"] == archive
    print("REGISTERED", name, version, image)


if __name__ == "__main__":
    main()
