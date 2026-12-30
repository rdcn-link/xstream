# 带出处的 RAG 数据处理

[English](README.md)

这个本地 XStream Job 对应 [RAG 流程图](https://datascale-ai.github.io/data_engineering_book/images/part7/Du-Chap21-Fig01-EN.svg)中的九个阶段。末尾增加一个 Client Sink，把最终 JSON 返回给调用方。

| 阶段 | 步骤 | 输出 |
| --- | --- | --- |
| 原始数据 | `read` | 从目录 Item 读取的字节流 |
| 文档解析 | `parse` | 带文档 ID、来源和抽取文本的记录 |
| 清洗与结构化 | `clean` | 统一空白并去掉空文本后的记录 |
| 分块 | `chunk` | 带稳定 ID 和清洗后字符偏移量的重叠片段 |
| 建索引 | `index` | 带词元序列的记录，供关键词评分使用 |
| 检索和重排 | `retrieve` | 用 BM25 检索候选，再按问题词元覆盖度重排 |
| 组装上下文 | `context` | 包含编号证据片段的 JSON |
| 生成答案 | `generate` | 默认摘录原文，也可使用本地语言模型 |
| 带出处的最终答案 | `cite` | 包含答案和已核对证据引用的 JSON |

## 运行

需要 [XStream runner](../../../docs/quickstart_zh.md)、Docker 访问权限、包含 XStream Python SDK 的本地镜像 `xstream/operator-python:1.0`，以及已发布 `item_source@1.0` 和 `client_sink@1.0` 的算子仓库。仓库运行在其他地址时，修改 [engine.yaml](engine.yaml) 中的仓库地址。在 XStream 仓库根目录运行：

```bash
xstream-engine/target/universal/stage/bin/xstream-runner \
  examples/operators/rag/engine.yaml \
  examples/operators/rag/job.yaml \
  examples/operators/rag/variables.yaml > answer.json
python3 -m json.tool answer.json
```

默认问题询问解析、分块和建索引时在哪里可能丢失信息。可在 [variables.yaml](variables.yaml) 中修改 `QUESTION`、`CHUNK_SIZE`、`OVERLAP` 和 `TOP_K`。 `CORPUS_URI` 指向一个 JSONL Item，每行须包含字符串字段 `id`、`source`、`format`、`text`。示例语料包含纯文本和 HTML。要纳入 PDF 页面、数据库记录或其他格式，可先导出文本记录，将页码或记录标识填入 `source`。

索引按每次提问重建，检索时保存在内存中。示例限制输入为 2 MiB、128 篇文档和 4,096 个分块。解析、清洗、分块和分词处理完成一条记录即可向下游发送。引用的字符偏移量以清洗后的文本为准，每条引用同时附带证据文本和来源。

## 使用本地语言模型

默认的 `extractive` 模式不需要模型权重或 API 凭证。使用 `local_model` 时，在 `rag_python` 运行镜像中准备可执行文件 `/usr/local/bin/rag-generate`。它从标准输入读取带有 `instruction`、`question` 和 `evidence` 字段的 UTF-8 JSON，并向标准输出写出一个 JSON 对象：

```json
{"answer": "Parsing may omit scanned text. [1]", "citations": [1]}
```

[llama_adapter.py](llama_adapter.py) 提供基于 [llama-cpp-python](https://llama-cpp-python.readthedocs.io/en/latest/#json-and-json-schema-mode) 的实现。在含该依赖的 XStream Python 运行镜像中，将它安装到上述可执行路径，并在 `/opt/rag/model.gguf` 放置兼容的对话 GGUF 模型。配置 `inline_runtimes.rag_python.image` 指向这个本地镜像，再设定 `GENERATION: local_model`。适配器在隔离容器内使用预置的模型。选择适合容器内存的模型，或将 [Job 资源策略](../../../docs/execution-policy_zh.md)作为 runner 的第四个参数。

引用步骤核对答案标记与返回的编号，并确认编号指向实际检索到的证据。答案中的事实是否有依据，可以对照附带的原文判断。

Job 使用 [inline SDK 算子](../../../docs/inline-operators_zh.md)。如需在 DACP 或 Union 运行，先将八个处理算子发布到经审核的算子仓库，再用带版本的引用替换 inline 引用。
