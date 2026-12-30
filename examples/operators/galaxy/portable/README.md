# Portable Galaxy adapters

Each adapter exposes one named operation from a pinned Galaxy tool through the XStream Python SDK. It takes named Arrow `bytes` streams and emits a `result` bytes stream. Each source archive includes its upstream XML, any supporting source used for the adaptation, a hash manifest, an example step and test fixtures. The examples in the repository can be composed with `item_source` and `client_sink`.

The adapter contract checks input ports and parameters before processing. It bounds each input at 4 MiB, each text input at 25,000 lines and the result at 8 MiB. These adapters process complete bounded inputs in memory. The preview consumes only complete samples of up to 4 KiB per port. Formats, defaults and supported subsets are listed for each operator in the catalog.

## Verify and publish

Run these commands from this directory. The repository supplies `python-arrow@2.0` for the Python build and execution. jq adapters additionally use the registered `galaxy-jq@1.0` runtime.

```sh
python3 publish.py --url https://repo.conox.cn --password-file /secure/admin-password \
  --output /tmp/galaxy-portable-results --family datamash
```

The publisher builds through the repository's submission API. It tests the isolated build using chunked Arrow inputs, structure inference, bounded previews and invalid parameters before approval. It then compares the public artifact to the tested bytes. An interrupted run can resume from pending submissions and public versions. Keep the results directory private. A file named by `--password-file`, or an authorized SSH host passed as `--admin-ssh`, supplies the password without adding it to an archive or the command line.

## Supported operations

The 26 Datamash steps support one named metric each, with optional grouping by one TSV column. They use lexical ordering, emit 12 significant digits, and report undefined statistics as `NA`. The median absolute deviation uses the 1.4826 scale factor. `galaxy_datamash_reverse` reverses the column order within each row.

The 49 ImageJ and ImageMagick steps accept static, noninterlaced 8-bit grayscale PNG up to 512 × 512 pixels. They cover point arithmetic, rotations, cropping, resizing, neighborhood filters, thresholds, contrast, seeded noise, montage, blending and image comparison. PNG outputs preserve the two-dimensional raster. Comparison metrics return TSV. Kernel shapes, rounding and other subset choices are documented per operator.

The 17 text and format steps cover JSON Lines collections and projections, TSV grouping and three-way joins, BIOM 1.0 tables, simple unweighted graph interchange and a single-sheet CSV-to-XLSX conversion. BIOM output preserves axis metadata and a dense or sparse matrix. XLSX cells are emitted as literal text.

The 200 additional steps comprise 84 fixed jq filters, 42 SQLite query reports, 26 graph-format conversions, 22 rolling statistics and 26 grayscale image operations. jq consumes a JSON value stream up to 1 MiB and returns JSON Lines. The selected filter is fixed in the operator; job parameters supply only typed values. SQLite reports use an in-memory database and accept TSV with selected key and numeric columns. Support includes window functions, set operations and two-stream joins. The rolling steps expose thirteen statistics and nine supported weighted windows from the Galaxy wrapper. Graph conversions add simple static GML, GEXF and XGMML alongside GraphML, Pajek and node-link JSON. Image operations include two-image math, masks, connected particles, regional maxima, Euclidean distance maps and histogram thresholds.

### Build the jq runtime

Use the Linux amd64 binary and COPYING file from [jq 1.8.2](https://github.com/jqlang/jq/releases/tag/jq-1.8.2) and import the registered `python-arrow@2.0` execution image before building. Prepare a directory containing the binary as `jq` with mode 0555 and the license as `jq.COPYING` with mode 0444. The registration script verifies both upstream SHA-256 hashes and the exported Docker image identity.

```sh
docker build --network=none \
  --build-arg XSTREAM_BASE=sha256:40db7fee594f1452790d1cc99c2e5429e187eb64633c716b8c6f903c47576975 \
  -f runtimes/jq.Dockerfile -t xstream/galaxy-jq:1.0 /path/to/jq-assets
docker run --rm --network none --entrypoint /opt/galaxy/bin/jq xstream/galaxy-jq:1.0 --version
docker save xstream/galaxy-jq:1.0 | gzip -n > galaxy-jq-runtime.tar.gz
python3 runtimes/register-jq.py --url https://repo.conox.cn --password-file /secure/admin-password \
  --archive galaxy-jq-runtime.tar.gz --image "$(docker image inspect --format '{{.Id}}' xstream/galaxy-jq:1.0)"
```

The existing registration can be reused by loading its archive and verifying the published SHA-256 before testing. The native runtime is Linux amd64. The other adapters use the ordinary Python SDK runtime.

## Run the examples

Use the included source archive's `fixtures/` files as inputs. If using the included `job.yaml` unchanged, place them at the root of a dataset named `galaxy` in the local XStream engine. The public audit script can fetch the published source and package and run all configured examples using the standalone engine.

```sh
python3 audit.py --artifact-tests /tmp/galaxy-portable-results \
  --output /tmp/galaxy-portable-audit.json \
  --runner /path/to/xstream-runner --work /tmp/galaxy-portable-jobs
```
