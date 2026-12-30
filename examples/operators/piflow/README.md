# PiFlow EcoFlow operator adaptations

Adapt operators from [PiFlow EcoFlow](https://github.com/cas-bigdatalab/piflow/tree/EcoFlow) to XStream. The review baseline is pinned to commit `84de10436a0d382e0d8d2ce1ab3a82f71ebafc29`; this branch contains 67 operators derived from `ConfigurableStop`. [inventory.json](inventory.json) records the complete inventory, upstream classes, source files, and SHA-256 digests. Only implementations passing their individual contract tests can be published; `pending` entries are not implemented capabilities.

Original Scala / Java sources are retained under `upstream/`; see [LICENSE](LICENSE). Each operator's source archive includes its adaptation, change descriptions, and input/output contracts. This is not a compatibility executor for PiFlow workflow files; steps use XStream's port and parameter contracts.

The [public repository](https://repo.conodata.cn/?q=piflow) provides the implemented EcoFlow collection. Six primary Scala operators use version `2.0`; the remaining adapters use the Python or shared Spark runtime. The inventory covers the 67 operators at the pinned upstream revision. The review records the scope of entries that depend on external services or an engine-specific contract.


The six primary examples use [Scala implementations](../scala-piflow/README.md); the Python implementations in this directory demonstrate the Python adapter.

## Authoring and usage

Each Python operator under `operators/` implements `process(ctx)` and uses the XStream SDK to read and write Arrow streams. Published names have a `piflow_` prefix. Ordinary single-input/output ports are `source` / `result`, and two-input operators generally use `left` / `right`; [specs.json](specs.json) is authoritative. It also records example parameters and execution modes.

For example, `piflow_select_field@1.0` accepts:

```json
{"columnNames":"station_id,temperature"}
```

Its `records` input contains columns such as `station_id` and `temperature`; its `records` output contains only the selected columns, in the requested order. Processing is incremental by batch, and empty inputs retain an output schema. Column names must be unique and present. `piflow_drop_field@1.0` uses the same parameter structure to remove columns; like upstream, absent columns are ignored, but removing every column is rejected.

Pure Python operators reuse the pinned image digest of `xstream/operator-python:1.0`. The SDK is installed in the shared Runtime; current repository packages contain only business code. Sources declare dependencies in `pyproject.toml` and select the Python dependency provider. The repository locks additional dependencies before execution and caches environments by content fingerprint. No dependencies are installed during Job execution. See the [dependency environment guide](../../../docs/dependency-environments.md).

## Verify and publish individually

Prepare a local directory containing `identity_python/1.1/manifest.json` and its runtime blob. The backup retained when clearing the live repository can serve as this directory. Run from the project root:

```bash
.venv/bin/python examples/operators/piflow/test.py select_field
.venv/bin/python examples/operators/piflow/publish.py select_field \
  --runtime-catalog /path/to/runtime-catalog \

```

The local packager runs the corresponding test and builds development artifacts under `examples/operators/piflow/target/catalog`. It does not publish to the repository; submit standardized sources using the source-only submission workflow below. Each invocation handles one operator.

`mode: streaming` means incremental processing by Arrow batch. Implementations requiring global comparisons or state must declare an appropriate mode and resource limits. An Arrow streaming interface does not mean every algorithm executes in constant memory. Complete integration verification of external database, HDFS, Hive, and SSH operators additionally requires reachable test services and node authorization.

## Publish to the operator repository

Use the pinned EcoFlow checkout to reproduce byte-exact upstream sources in the published archives. The publishing tools build through the repository API, verify the candidate against Arrow execution and inference fixtures, and check the public downloads after review. The six existing Scala versions are handled by their own project in `../scala-piflow`.

```sh
python examples/operators/piflow/repository_publish.py --kind python \
  --upstream-checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-publication
python examples/operators/piflow/repository_publish.py --kind spark \
  --upstream-checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-publication
```

The publisher uses the registered `python-arrow@2.0` and `piflow-ecoflow-spark@1.0` runtimes. Published source bundles include the reviewed source and example parameters. For a runnable example, resolve each `item_source` URI to an Item exposing the requested View. Standard Parquet fixtures can be converted to newline-delimited JSON records before using the directory catalog. Select a suitable output of `fork` or `route` at `client_sink`.


## Scope and semantic differences

The [port review](review.md) lists all 67 upstream operators, corresponding names, status, and limitations; the [Chinese review](review_zh.md) is maintained alongside it. States in `inventory.json` track adaptation work and do not replace the actual inventory of the current repository. Parameters, ports, executors, and execution modes are in `specs.json`. Build scientific Scala operators using [spark/README.md](spark/README.md).

Generic SQL and chart-data operators use SQLite, so not every Spark SQL function is supported. Chart operators return records for plotting, without rendering images. `Fork` has fixed `left/right` outputs; `Route` has fixed `result/matched/unmatched` outputs. CSV and Excel readers return string columns without type inference; empty Excel cells become null. File-writing operators return byte streams rather than requiring server-side result files. Input/output examples are in the review.

`MockData` declares `source` as a trigger input: its contents are consumed and discarded before generating records according to `schema/count`. Output is independent of input contents. `ReichsteinCheck` uses a direct Python implementation to avoid Spark jobs for repeated small-sample statistics. It explicitly fixes bin boundaries, deterministic threshold ordering, and invalid thresholds entering the median, and excludes missing values from estimation samples.

### Excel dependencies

Excel operators reuse the Python runtime and bundle pinned pure-Python dependencies and their licenses with the code. Execution never installs packages over the network. Download the wheels before building; publication verifies SHA-256 against `excel-dependencies.json`:

```bash
mkdir -p examples/operators/piflow/target/excel-deps
.venv/bin/pip download --only-binary=:all: --no-deps \
  --dest examples/operators/piflow/target/excel-deps \
  openpyxl==3.1.5 et_xmlfile==2.0.0
```

Excel supports XLSX, not legacy XLS. Writing serializes a temporary workbook, and reading buffers the compressed file; neither is a constant-memory byte transformation. Input and expanded files are limited to 128 MiB, selected read ranges to one million cells, and writes to one million rows. Sheet/start-cell selection is supported; reads also support rectangular ranges. Dates become ISO text, formulas use existing cached results only, and text beginning with `=` remains text on export.

```json
{"header":true,"dataAddress":"'Weather Station'!B2:C100"}
```

This example is for `piflow_excel_read`; writing accepts only a start cell, such as `"'Weather Station'!B2"`. Excel's `header` parameter is a JSON boolean.

## Verification and resources

Python publication now runs SDK contract tests, builds the package, runs packaged-container tests, and uploads over HTTP in that order. Any failure stops publication. Built packages can also be tested independently:

```bash
.venv/bin/python examples/operators/piflow/container_test.py select_field
.venv/bin/python examples/operators/piflow/spark/test.py add_day_id \
  --spark-home /tmp/dacp-piflow-spark --docker
```

Fixtures cover cross-batch records, empty input, Unicode, quoted CSV/newlines, multiple inputs/outputs, invalid parameters, and scientific numeric examples; coverage varies by operator's test branch.

Container tests use a read-only root, no network, 1 GiB memory, 128 processes/threads, and 512 MiB temporary space. Spark operators may create temporary shuffle files, and Excel export may create temporary workbook files; these are neither durable results nor checkpoints. Stateful Python algorithms typically limit materialized inputs or state to 128 MiB, with additional memory overhead for intermediate objects. Scientific JARs are approximately 230 KB, sharing a Spark runtime of approximately 413 MB. Python runtimes are shared independently; Excel code includes approximately 270 KB of compressed dependencies.

Run `python examples/operators/piflow/audit.py --upstream-checkout /path/to/piflow --reports /tmp/piflow-publication` to verify pinned upstream files, published metadata, source browsing and download hashes.

## Bounded output samples

All Python adapters explicitly register `preview_outputs`. The Python adaptations use SDK `preview_process` to apply their pure transforms only to bounded upstream samples. CSV save returns sample bytes without writing files. The interface is required, and missing implementations fail explicitly. See [sample interfaces and limits](../../../docs/structure-inference.md#required-sample-interface-and-existing-operators). From the repository root, run `./.venv/bin/python scripts/test-operator-previews.py` to verify all six deployed operators and size limits.

The repository accepts source only. Local builds in these examples are for development verification; use the [source submission and review workflow](../../../docs/operator-submission.md) for public publication.

`piflow_merge@1.1` infers and combines left/right schemas by field name: retain left field order, append right-only fields, and fill absent fields with null while marking them nullable. Shared fields require identical types, except null types may adopt the other type; nested structures are preserved without implicit incompatible conversions. Execution appends left then right batches, and previews use the same logic; this is not a key-based join. If either input schema is unknown, the complete output schema remains unknown.

For packaged checks use `DACP_PIFLOW_CATALOG=/path/to/catalog XSTREAM_PIFLOW_VERSION=1.2 python container_test.py merge`; the verifier loads the locked environment image when present.

## Additional PiFlow branches

The [public PiFlow catalog](https://repo.conodata.cn/?q=piflow) also includes adaptations from `PiFlow-v1.9.5`, `ScientificBigData`, and `PiFlow_NADC`. [additional-inventory.json](additional-inventory.json) records the reviewed names, pinned revisions, source file digests, and public artifact digests. Each source bundle includes the byte-exact upstream file, the XStream adapter, and `job.yaml` with example inputs under `fixtures/`. For the examples, make the fixture directory available as `context:/piflow/`. The standalone runner can print one selected output per Job. For graph examples, select `edges` or `vertex` in the example's `client_sink` step when running from the command line.

**Portable processing.** The Python adapters use `python-arrow@2.0`. The folder parsers use `python-arrow@2.1`, connect to `folder_items_source@1.0`, and read file contents through each Item's `bytes` View. ZIP, XML, PDF, and XLSX parsers and writers run locally in the operator container. Document parsers extract text content, with output records specified on their operator pages. File selectors use glob patterns, and regular-expression replacement uses Arrow's RE2 syntax. Scaling and graph algorithms materialize input within documented limits.

**Machine learning.** Training reads Arrow records with numeric lists in `features`, and supervised training reads a numeric `label` column. The model examples require a catalog that exposes Arrow list fields. The default JSON Lines reader accepts scalar columns. Training emits a Spark model ZIP stream, which connects to the matching prediction operator's `model` port. Prediction receives records on `source` and appends `prediction` or `topicDistribution` for LDA. Word2Vec appends an embedding array to each text record. The ML operators use the registered Spark runtime, with two execution slots, fixed seeds for stochastic algorithms, and an input limit of 32 MiB or 200,000 rows. Model and scratch files are kept in the container's temporary workspace. Inference declares the output View and avoids fitting on samples.

To reproduce a source submission using the pinned Git objects and registered runtimes:

```sh
python -m pip download --only-binary=:all: --no-deps \
  --dest examples/operators/piflow/target/excel-deps \
  openpyxl==3.1.5 et_xmlfile==2.0.0 pypdf==7.1.1
python examples/operators/piflow/portable/publish.py \
  --checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-portable
python examples/operators/piflow/ml/publish.py \
  --checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-ml
python examples/operators/piflow/audit.py --upstream-checkout /path/to/piflow
```

The repository builds the sources and the publishers verify Arrow results and inference in isolated Docker containers before approval. For a separate repository, build the Item-aware Python and Spark variants with [ItemsRuntime.Dockerfile](portable/ItemsRuntime.Dockerfile) and [SparkRuntime.Dockerfile](ml/SparkRuntime.Dockerfile). The Python build context contains `xstream_operator/` from `xstream-operator-sdk/python/`. Use the previous runtime image as `BASE_IMAGE` for each Dockerfile. Export each image with `docker save IMAGE | gzip`. Register the archives by running `python examples/operators/piflow/register_additional_runtime.py --password-file /secure/admin-password python /path/to/python.tar.gz` and the same command with `spark /path/to/spark.tar.gz`. The registration command reuses the build configurations of `python-arrow@2.0` and `piflow-ecoflow-spark@1.0`.

### Scientific reference metadata

| Operator | Input document | Output fields |
|---|---|---|
| `piflow_medline_data@1.0` | PubMed export `PubmedArticleSet` XML | PMID, article title, normalized dates, publication year and citation XML |
| `piflow_bio_project_data@1.0` | BioProject `PackageSet` XML | Project accession, title, description, release date and package XML |
| `piflow_bio_sample@1.0` | BioSample `BioSampleSet` XML | Sample accession, title, submission and publication dates, and sample XML |
| `piflow_go_data@1.0` | UTF-8 GO OBO | Stanza type, ID, name, namespace and a JSON object of ordered tag values |
| `piflow_gene@1.0` | NCBI `gene_info` TSV | Gene and taxonomy ID, symbol, names, references and modification date |
| `piflow_ensembl@1.0` | Ensembl GFF3 annotations | Feature coordinates, strand, phase and ordered values for repeated attributes |
| `piflow_interpro_data@1.0` | InterPro `interprodb` XML | Entry ID, type, name, abstract text and nested entry XML |
| `piflow_pathway@1.0` | KEGG PATHWAY flat file | Entry ID, name, description and ordered section values |
| `piflow_taxonomy_data@1.0` | `nodes.dmp`, `names.dmp`, `division.dmp` and `gencode.dmp` | Taxonomy, parent, rank, division, genetic-code name and a nested list of classified names |
| `piflow_pdb_data@1.0` | One fixed-width legacy PDB file | Entry ID, classification, deposition date, experimental techniques and grouped header records |
| `piflow_pfam_data@1.0` | Pfam Stockholm 1.0 file | Accession, family name, definition, ordered annotations and alignment text |
| `piflow_embl_data@1.0` | EMBL flat file | Entry identity, accessions, organism, available sequence, features and original entry |
| `piflow_genbank_data@1.0` | GenBank or GenPept flat file | Entry identity, accessions, organism, available sequence, features and original entry |
| `piflow_swissprot_data@1.0` | UniProtKB/Swiss-Prot flat file | Entry identity, accessions, organism, available sequence, features and original entry |

These adaptations use the [ScientificBigData source snapshot](https://github.com/cas-bigdatalab/piflow/tree/6f254537683a4af28c2b89ca5f5ad51fb71153dd/piflow-bundle/src/main/scala/cn/piflow/bundle/microorganism). Provide one document of up to 8 MiB through the `source` bytes port. The taxonomy join instead takes four bytes inputs named `nodes`, `names`, `division` and `gencode`, each limited to 8 MiB. It emits nodes with matching records in all three lookup inputs. The `result` port emits Arrow records with a fixed schema. Dates use `YYYY-MM-DD` when available. Repeated XML elements and mixed text stay in `source_xml`, and repeated OBO tags retain their order in `fields_json`. The XML adapter skips a supported external DTD declaration and rejects internal declarations or unresolved entities. GFF3 parsing ends at the optional FASTA section and PDB coordinate records remain in the original Item. The standalone Runner omits null properties inside JSON structures such as taxonomy name entries.

```sh
python examples/operators/piflow/portable/test_reference_data.py /path/to/piflow
```

The EMBL, GenBank and Swiss-Prot operators use `piflow-sequence@1.0`. Build this runtime on Linux amd64 with Python 3.12 and the image registered as `python-arrow@2.1`. The dependency lock pins the platform wheels for Biopython and NumPy.

```sh
build_dir=$(mktemp -d)
python -m pip install --only-binary=:all: --require-hashes --no-compile \
  --target "$build_dir/site-packages" -r examples/operators/piflow/portable/sequence-requirements.txt
docker build --network none --build-arg BASE_IMAGE=xstream/python-arrow-items:2.1 \
  -f examples/operators/piflow/portable/SequenceRuntime.Dockerfile \
  -t xstream/piflow-sequence:1.0 "$build_dir"
docker save xstream/piflow-sequence:1.0 | gzip > "$build_dir/runtime.tar.gz"
python examples/operators/piflow/register_additional_runtime.py \
  --password-file /secure/admin-password sequence "$build_dir/runtime.tar.gz"
```

`piflow_dataframe_row_parser@1.0` takes records whose first column contains comma-delimited strings. Set `schema` to the output column names and `separator` to the literal character between names. Each row must contain exactly as many fields as the declared schema. The result contains one string column per declared field.

## Data operator coverage

[data-operator-coverage.json](data-operator-coverage.json) records the source review for 30 upstream branch heads. It distinguishes published data operators, existing capabilities, upstream placeholders, and components that require an external backend or a scientific data contract and representative fixtures. Classification follows the operation the component performs. Training, prediction, workflow control, arbitrary scripts, and presentation-only components are outside this data migration.

The XStream data ports include multi-column sorting, decimal conversion, keyed enrichment from a lookup stream, one-second temperature aggregation, workbook collection ingestion, and RDF labels and links. When an operation consumes a table or file, it receives that content through declared streams. For example, connect a catalog-backed table to the existing join operator and connect the required attachment collection using `folder_items_source@1.0`. JDBC, HDFS, Kafka, Redis and similar PiFlow components also include service-specific authentication, delivery or persistence behavior. Matching those contracts requires a configured host-side backend and end-to-end fixtures. The published adapters run with the engine's isolated network configuration.

The workbook and RDF adapters require the following additional wheel files under `examples/operators/piflow/target/excel-deps`. The publisher verifies the pinned digests listed in the corresponding dependency JSON files.

```sh
python -m pip download --only-binary=:all: --no-deps \
  --dest examples/operators/piflow/target/excel-deps \
  xlrd==2.0.2 rdflib==7.6.0 pyparsing==3.3.2
```

The text segmenter uses the `python-jieba@1.0` runtime. [JiebaRuntime.Dockerfile](portable/JiebaRuntime.Dockerfile) adds the pinned Jieba search tokenizer, dictionary and license to the shared Python image. The required source and license digests are in [jieba-dependencies.json](portable/jieba-dependencies.json). Register the resulting image archive using `register_additional_runtime.py ... jieba /path/to/python-jieba.tar.gz`.
