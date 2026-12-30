#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo 'Usage: scripts/stage-maven-release.sh VERSION EMPTY_REPOSITORY_DIRECTORY' >&2
  exit 2
fi

version=$1
mkdir -p -- "$2"
repository=$(cd -- "$2" && pwd -P)
if [[ -n $(find "$repository" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
  echo 'Choose an empty directory for the Maven release.' >&2
  exit 2
fi

cd -- "$(dirname -- "$0")/.."
sbt -batch "-Dxstream.maven.repository=$repository" \
  "set every version := \"$version\"" \
  'set every publishTo := Some(MavenCache("xstream-release", file(sys.props("xstream.maven.repository"))))' \
  publish
