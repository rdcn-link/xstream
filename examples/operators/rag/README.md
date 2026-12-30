# RAG data transformation with citations

[中文](README_zh.md)

This local XStream Job follows the nine stages in the [RAG pipeline diagram](https://datascale-ai.github.io/data_engineering_book/images/part7/Du-Chap21-Fig01-EN.svg). The Job adds a Client Sink to return the final JSON to the caller.

| Stage | Step | Output |
| --- | --- | --- |
| Raw data | `read` | Bytes from a catalog Item |
| Document parsing | `parse` | Document records with IDs, source references and extracted text |
| Cleaning and structuring | `clean` | Records with normalized whitespace and nonempty text |
| Chunking | `chunk` | Overlapping passages with stable IDs and offsets in the cleaned text |
| Indexing | `index` | Records with token sequences for lexical scoring |
| Retrieval and reranking | `retrieve` | BM25 candidates reranked by query-term coverage |
| Context assembly | `context` | A JSON evidence bundle with numbered passages |
| Answer generation | `generate` | Original excerpts by default, or a local language model response |
| Final answer with citations | `cite` | JSON with the answer and validated references to original passages |

## Run

Use the [XStream runner](../../../docs/quickstart.md), Docker access, the local image `xstream/operator-python:1.0` with the XStream Python SDK, and an operator repository containing `item_source@1.0` and `client_sink@1.0`. Set the repository URL in [engine.yaml](engine.yaml) if your repository runs elsewhere. From the XStream repository root:

```bash
xstream-engine/target/universal/stage/bin/xstream-runner \
  examples/operators/rag/engine.yaml \
  examples/operators/rag/job.yaml \
  examples/operators/rag/variables.yaml > answer.json
python3 -m json.tool answer.json
```

The default question asks where information can be lost during parsing, chunking and indexing. Change `QUESTION`, `CHUNK_SIZE`, `OVERLAP` or `TOP_K` in [variables.yaml](variables.yaml). `CORPUS_URI` identifies a JSONL Item. Each line has string fields `id`, `source`, `format` and `text`. The supplied fixture uses plain text and HTML. To include PDF pages, database rows or other formats, first export them as text records and put page or row identifiers in `source`.

The index is rebuilt for each question and held in memory at retrieval. The demo limits the input to 2 MiB, 128 documents and 4,096 chunks. Parsing, cleaning, chunking and tokenization pass records downstream as they become available. The returned citation offsets address normalized text, and each citation also carries the evidence text and source reference.

## Generate with a local language model

The supplied `extractive` mode runs without model weights or API credentials. To use `local_model`, configure the `rag_python` runtime image with an executable at `/usr/local/bin/rag-generate`. The executable consumes UTF-8 JSON with `instruction`, `question` and `evidence` fields from stdin and writes one JSON object to stdout:

```json
{"answer": "Parsing may omit scanned text. [1]", "citations": [1]}
```

[llama_adapter.py](llama_adapter.py) implements this interface with [llama-cpp-python](https://llama-cpp-python.readthedocs.io/en/latest/#json-and-json-schema-mode). Install it as the executable above in an XStream Python runtime containing that package and a compatible chat GGUF at `/opt/rag/model.gguf`. Point `inline_runtimes.rag_python.image` at the resulting local image and set `GENERATION: local_model`. The adapter runs in the isolated container with the model already present. Choose a model that fits the container memory, or pass a [Job resource policy](../../../docs/execution-policy.md) as the fourth runner argument.

The citation step checks that each marker refers to retrieved evidence and that the answer markers match the returned IDs. Assess factual support against the attached source text.

The Job uses [inline SDK operators](../../../docs/inline-operators.md). To run it on DACP or Union, publish the eight transforms to an approved operator repository and replace the inline references with versioned references.
