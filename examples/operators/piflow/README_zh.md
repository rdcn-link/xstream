# PiFlow EcoFlow 对应算子

将 [PiFlow EcoFlow](https://github.com/cas-bigdatalab/piflow/tree/EcoFlow) 的算子适配为 XStream 算子。审阅基线固定为提交 `84de10436a0d382e0d8d2ce1ab3a82f71ebafc29`，该分支包含 67 个 `ConfigurableStop` 派生算子。完整清单、上游类名、源文件和 SHA-256 位于 [inventory.json](inventory.json)。只有通过对应契约测试的实现才能发布；清单中的 `pending` 不是已实现能力。

上游 Scala / Java 原文保存在 `upstream/`，许可证见 [LICENSE](LICENSE)。适配实现、修改说明与输入输出契约随每个算子的源码包提供。这里不是 PiFlow 工作流文件的兼容执行器；任务使用 XStream 的端口和参数合同。

[公开仓库](https://repo.conodata.cn/?q=piflow)提供已实现的 EcoFlow 算子。六个主要 Scala 算子使用 `2.0`，其余算子使用 Python 或共享 Spark 运行时。上游清单覆盖固定版本中的 67 个算子。依赖外部服务或 PiFlow 引擎特定契约的条目，其范围见审查表。

## 编写和使用

每个 Python 算子位于 `operators/`，实现 `process(ctx)`，使用 XStream SDK 读写 Arrow 流。发布名称采用 `piflow_` 前缀。普通单输入单输出端口为 `source` / `result`，双输入通常为 `left` / `right`；具体以 [specs.json](specs.json) 为准。参数示例和执行模式也记录在该文件。

例如，`piflow_select_field@1.0` 的参数为：

```json
{"columnNames":"station_id,temperature"}
```

输入为 `records`，包含 `station_id`、`temperature` 等列；输出仍为 `records`，仅保留指定列并按指定顺序排列。它逐批处理，保留空输入的输出模式。列名必须唯一且存在。`piflow_drop_field@1.0` 使用相同参数结构，删除指定列；与上游一样忽略不存在的列，但不允许删除全部列。

纯 Python 算子复用 `xstream/operator-python:1.0` 的固定镜像摘要。SDK 安装于共享 Runtime，当前算子包只包含业务代码。源码通过 `pyproject.toml` 声明依赖并选择 Python 依赖提供器；仓库在执行前锁定额外依赖，按内容指纹缓存环境。Job 执行期间不安装依赖。参见[依赖环境指南](../../../docs/dependency-environments_zh.md)。

## 逐个验证、发布

先准备一个包含 `identity_python/1.1/manifest.json` 及其 runtime blob 的本地目录。清空在线仓库时保留的备份可以作为该目录。以下命令在项目根目录执行：

```bash
.venv/bin/python examples/operators/piflow/test.py select_field
.venv/bin/python examples/operators/piflow/publish.py select_field \
  --runtime-catalog /path/to/runtime-catalog \

```

本地打包工具先执行对应测试，在 `examples/operators/piflow/target/catalog` 生成开发产物，不会公开发布。仓库发布采用下方的标准化源码提交流程，每次可提交一个算子。

`mode: streaming` 表示按 Arrow 批次增量处理；需要全局比较或全局状态的实现必须明确标为相应模式，并设置资源上限。Arrow 流接口不意味着所有算法都能在常量内存中执行。外部数据库、HDFS、Hive、SSH 等算子的完整集成验证还需要可访问的测试服务和节点授权。

## 发布到算子仓库

使用固定版本的 EcoFlow 检出目录，确保源码包中的上游原文与 Git 字节一致。发布工具通过仓库接口构建，验证产物的 Arrow 执行和结构推导，并在审批后核对公开下载。已有的六个 Scala 版本由 `../scala-piflow` 工程维护。

```sh
python examples/operators/piflow/repository_publish.py --kind python \
  --upstream-checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-publication
python examples/operators/piflow/repository_publish.py --kind spark \
  --upstream-checkout /path/to/piflow --password-file /secure/admin-password \
  --output /tmp/piflow-publication
```

发布工具使用已注册的 `python-arrow@2.0` 和 `piflow-ecoflow-spark@1.0` 运行时。源码包附有审阅过的代码和示例参数。运行示例时，将各个 `item_source` URI 指向公开对应视图的 Item。标准 Parquet 测试数据可先转换为逐行 JSON，再由目录型数据集提供 records 视图。在 `client_sink` 连接 `fork` 或 `route` 的所需输出端口。


## 移植范围与差异

[移植审阅表](review_zh.md) 列出全部 67 个上游算子的对应名称、状态和限制；[英文表](review.md) 同步维护。`inventory.json` 的状态记录移植工程进度，不能替代当前仓库的实际发布清单。参数、端口、执行器和执行模式见 `specs.json`。科学 Scala 算子的构建方式见 [spark/README.md](spark/README_zh.md)。

通用 SQL 和绘图数据算子使用 SQLite，不能直接套用所有 Spark SQL 函数。图表算子输出用于绘图的记录，不生成图片。`Fork` 固定输出 `left/right`，`Route` 固定输出 `result/matched/unmatched`。CSV 读取和 Excel 读取均输出字符串列，不自动猜测类型；Excel 空单元格为 null。文件保存类算子返回字节流，不要求服务端保存结果文件。算子输入输出示例见审阅表。

`MockData` 声明的 `source` 是触发输入，消费并丢弃其内容，再按 `schema/count` 生成记录。它不把现有数据改写成随机数据，输出与输入内容独立。`ReichsteinCheck` 采用直接的 Python 实现，避免为多次小样本统计启动 Spark 作业；明确修复分箱边界、阈值排序和无效阈值参与中位数的问题，并从估计样本中排除缺测值。

### Excel 依赖

Excel 算子复用 Python 运行环境，将固定版本的纯 Python 依赖及其许可证随代码包提供，不在执行时联网安装。构建前下载 wheel；发布脚本按照 `excel-dependencies.json` 校验 SHA-256：

```bash
mkdir -p examples/operators/piflow/target/excel-deps
.venv/bin/pip download --only-binary=:all: --no-deps \
  --dest examples/operators/piflow/target/excel-deps \
  openpyxl==3.1.5 et_xmlfile==2.0.0
```

Excel 仅支持 XLSX，不支持旧 XLS。写出会序列化临时工作簿，读取会缓存压缩文件；均不是常量内存的逐字节转换。限制输入及展开后文件为 128 MiB，读取范围最多一百万单元格，写出最多一百万行。可选择工作表和起始单元格；读取也支持矩形范围。日期输出为 ISO 文本，公式只读取已有缓存值，写出时以 `=` 开头的文本仍保存为文本。

```json
{"header":true,"dataAddress":"'Weather Station'!B2:C100"}
```

上例用于 `piflow_excel_read`；写出只接受起始单元格，例如 `"'Weather Station'!B2"`。Excel 参数中的 `header` 是 JSON 布尔值。

## 验证与资源

Python 发布现在依次执行 SDK 契约测试、构建、打包后容器测试、HTTP 上传；失败即停止发布。也可以单独重测已构建的包：

```bash
.venv/bin/python examples/operators/piflow/container_test.py select_field
.venv/bin/python examples/operators/piflow/spark/test.py add_day_id \
  --spark-home /tmp/dacp-piflow-spark --docker
```

测试覆盖跨批次记录、空输入、Unicode、CSV 引号及换行、多输入多输出、参数错误与科学算法数值样例，具体以每个算子的测试分支为准。`integration_test.py` 检查真实 Flight 提交、远程算子解析、三步 CSV 工作流和最终结果；其文件头说明临时测试节点配置。DACP 节点至少需要三个任务槽位以并行连接这三个步骤。

容器测试使用只读根目录、禁网、1 GiB 内存、128 进程/线程、512 MiB 临时空间。Spark 算子可能使用临时 shuffle 文件，Excel 写出可能使用临时工作簿文件；这些不属于持久化结果或 checkpoint。Python 有状态算法通常限制物化输入或状态为 128 MiB，但中间对象仍有额外内存开销。科学算子的 JAR 约 230 KB，Spark 共享运行环境约 413 MB；Python 运行环境独立共享，Excel 代码包额外包含约 270 KB 的压缩依赖。


运行 `python examples/operators/piflow/audit.py --upstream-checkout /path/to/piflow --reports /tmp/piflow-publication`，核对固定版本的上游源码、发布信息、源码浏览和下载哈希。

## 有界输出样例

所有 Python 适配算子均显式注册 `preview_outputs`。已有的 Python 适配实现通过 SDK `preview_process`，只对上游有界样例执行其纯变换逻辑；CSV 保存算子返回字节流样例，不写文件。接口是必需的，缺失时明确报错。详情见[样例接口与限制](../../../docs/structure-inference_zh.md#必需的样例接口与现有算子)。从仓库根目录运行 `./.venv/bin/python scripts/test-operator-previews.py` 验证六个已部署算子的样例及大小限制。

仓库只接收源码，旧示例中的本地构建仅用于开发验证；公开发布采用[源码提交与审核流程](../../../docs/operator-submission_zh.md)。

`piflow_merge@1.1` 按字段名推导并合并左右输入结构：保留左侧字段顺序，追加右侧独有字段，缺失字段补 null 并标为可空。同名字段类型须一致（null 类型可提升到另一侧类型），嵌套结构保留，不隐式转换不兼容类型。执行按先左后右逐批追加记录，样例复用相同逻辑；它不是按键 Join。任一输入结构未知时，完整输出结构仍标为未知。

当前公开算子推荐版本为 `2.0`，使用 `python-arrow@2.0`；SDK 由共享 Runtime 提供，算子包包含业务代码。源码包含 `pyproject.toml` 并选择 Python 依赖提供器。额外依赖在构建阶段锁定，执行时不安装包。使用 `DACP_PIFLOW_CATALOG=/path/to/catalog XSTREAM_PIFLOW_VERSION=1.2 python container_test.py merge` 可验证实际包与环境。

六个主要示例采用 [Scala 实现](../scala-piflow/README_zh.md)；本目录中的 Python 实现用于演示 Python 接入。

## 其他 PiFlow 分支

[公开 PiFlow 算子目录](https://repo.conodata.cn/?q=piflow)还包含来自 `PiFlow-v1.9.5`、`ScientificBigData` 和 `PiFlow_NADC` 的移植算子。[additional-inventory.json](additional-inventory.json) 记录已审核的算子名称、固定的上游提交、原始源码摘要和公开制品摘要。每个源码包都包含与上游逐字节一致的源码、XStream 适配实现，以及 `job.yaml` 和 `fixtures/` 目录中的示例输入。运行示例时，将示例数据目录挂载为 `context:/piflow/`。独立运行器每个 Job 仅可向标准输出写一个选定端口。通过命令行运行图算子时，可在示例的 `client_sink` 步骤中选留 `edges` 或 `vertex`。

**通用处理。** Python 适配算子使用 `python-arrow@2.0`。目录解析算子使用 `python-arrow@2.1`，连接 `folder_items_source@1.0`，通过各 Item 的 `bytes` View 读取文件内容。ZIP、XML、PDF 和 XLSX 的解析或写出在算子容器内执行。文档解析算子提取文本，输出结构见各算子详情。文件名筛选使用 glob，正则替换使用 Arrow 的 RE2 语法。数值归一化与图算法会在文档规定的限额内收齐输入。

**机器学习。** 训练读取 Arrow 记录，`features` 为数值列表。监督训练还读取数值类型的 `label`。运行模型示例所用的数据目录须能提供 Arrow 列表字段。普通 JSON Lines 读取器支持标量列。训练输出 Spark 模型的 ZIP 字节流，可接到对应预测算子的 `model` 端口。预测从 `source` 读取记录，新增 `prediction`，LDA 新增 `topicDistribution`。Word2Vec 为每条文本记录新增一个向量数组。机器学习算子使用已注册的 Spark 运行时，采用两个执行槽，随机算法使用固定种子，输入上限为 32 MiB 或 20 万行。模型和中间文件保存在容器临时工作区。结构推导声明输出 View，样本预览阶段无需拟合模型。

以下命令以固定的 Git 提交及已注册运行时重新提交源码：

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

仓库构建源码，发布工具在隔离的 Docker 容器中检查 Arrow 结果和结构推导，通过后再审批。在独立仓库部署时，可用 [ItemsRuntime.Dockerfile](portable/ItemsRuntime.Dockerfile) 和 [SparkRuntime.Dockerfile](ml/SparkRuntime.Dockerfile) 构建支持 Item 的 Python 运行时和 Spark 运行时。Python 构建上下文包含来自 `xstream-operator-sdk/python/` 的 `xstream_operator/` 目录。两份 Dockerfile 的 `BASE_IMAGE` 都取自相应的原有运行时。使用 `docker save IMAGE | gzip` 导出镜像，然后运行 `python examples/operators/piflow/register_additional_runtime.py --password-file /secure/admin-password python /path/to/python.tar.gz` 注册 Python 运行时，替换为 `spark /path/to/spark.tar.gz` 即可注册 Spark 运行时。注册命令复用 `python-arrow@2.0` 与 `piflow-ecoflow-spark@1.0` 的构建环境。

### 科学数据元数据

| 算子 | 输入文档 | 输出字段 |
|---|---|---|
| `piflow_medline_data@1.0` | PubMed 导出的 `PubmedArticleSet` XML | PMID、文章标题、标准化日期、发表年份和引文 XML |
| `piflow_bio_project_data@1.0` | BioProject `PackageSet` XML | 项目登录号、标题、描述、发布日期和包 XML |
| `piflow_bio_sample@1.0` | BioSample `BioSampleSet` XML | 样本登录号、标题、提交和发布日期，以及样本 XML |
| `piflow_go_data@1.0` | UTF-8 GO OBO | 段类型、标识、名称、命名空间和按顺序保留各标签值的 JSON 对象 |
| `piflow_gene@1.0` | NCBI `gene_info` TSV | 基因和分类单元 ID、符号、名称、引用和修改日期 |
| `piflow_ensembl@1.0` | Ensembl GFF3 注释 | 特征坐标、链方向、相位及按顺序保留的重复属性值 |
| `piflow_interpro_data@1.0` | InterPro `interprodb` XML | 条目 ID、类型、名称、摘要文本和嵌套条目 XML |
| `piflow_pathway@1.0` | KEGG PATHWAY 平面文件 | 条目 ID、名称、描述及按顺序保留的各段字段值 |
| `piflow_taxonomy_data@1.0` | `nodes.dmp`、`names.dmp`、`division.dmp` 和 `gencode.dmp` | 分类单元、父分类、阶元、分区、遗传密码名称及带类别的嵌套名称列表 |
| `piflow_pdb_data@1.0` | 一个旧版定宽 PDB 文件 | 条目 ID、分类、提交日期、实验技术和按类型分组的头部记录 |
| `piflow_pfam_data@1.0` | Pfam Stockholm 1.0 文件 | 登录号、家族名称、定义、按顺序保留的注释和比对文本 |
| `piflow_embl_data@1.0` | EMBL 平面文件 | 条目标识、登录号、物种、可用序列、特征和原始条目 |
| `piflow_genbank_data@1.0` | GenBank 或 GenPept 平面文件 | 条目标识、登录号、物种、可用序列、特征和原始条目 |
| `piflow_swissprot_data@1.0` | UniProtKB/Swiss-Prot 平面文件 | 条目标识、登录号、物种、可用序列、特征和原始条目 |

这组算子采用固定的 [ScientificBigData 源码版本](https://github.com/cas-bigdatalab/piflow/tree/6f254537683a4af28c2b89ca5f5ad51fb71153dd/piflow-bundle/src/main/scala/cn/piflow/bundle/microorganism)。通过 `source` 字节端口输入单个文档，大小上限为 8 MiB。分类关联使用 `nodes`、`names`、`division` 和 `gencode` 四个字节端口，每个输入上限为 8 MiB，输出能在三个查找输入中同时匹配到的节点。`result` 端口输出固定 Schema 的 Arrow 记录。完整日期表示为 `YYYY-MM-DD`。XML 的重复元素和混排文本保存在 `source_xml`，OBO 的重复标签值按原顺序保存在 `fields_json`。XML 适配器跳过支持的外部 DTD 声明，并拒绝内部声明或未解析的实体。GFF3 解析在可选的 FASTA 段开始处结束，PDB 坐标记录保留在原始 Item 中。独立 Runner 输出 JSON 时会省略分类名称条目等嵌套对象中的空属性。

```sh
python examples/operators/piflow/portable/test_reference_data.py /path/to/piflow
```

EMBL、GenBank 和 Swiss-Prot 算子使用 `piflow-sequence@1.0`。在 Linux amd64 上用 Python 3.12 和已注册为 `python-arrow@2.1` 的镜像构建运行时。依赖锁文件固定了 Biopython 和 NumPy 对应该平台的 wheel。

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

`piflow_dataframe_row_parser@1.0` 接受首列包含逗号分隔字符串的记录。用 `schema` 指定输出列名，用 `separator` 指定列名之间的实际分隔字符。每行的字段数必须和声明的列数匹配。每个声明字段对应输出中的一个字符串列。

## 数据算子覆盖范围

[data-operator-coverage.json](data-operator-coverage.json) 记录了对 30 个上游分支的源码审查，区分已发布数据算子、可以复用的现有能力、上游占位组件，以及需要外部后端或专门数据契约和样例的组件。分类取决于组件实际执行的操作。训练、预测、流程控制、任意脚本执行和只负责展示的组件不在这轮数据迁移范围内。

XStream 数据适配算子包括多列排序、十进制定点转换、根据查找流补全字段、按秒聚合温度、合并工作簿和提取 RDF 类型及关系。算子所处理的表格或文件通过声明的流端口传入。例如，可将目录提供的表连接到现有 Join 算子，并通过 `folder_items_source@1.0` 接入附件集合。PiFlow 的 JDBC、HDFS、Kafka 和 Redis 等组件还包含针对外部服务的身份验证、投递或持久化语义。对齐这些行为需要配置宿主侧后端并提供端到端样例。已发布适配算子在引擎的网络隔离配置下运行。

工作簿和 RDF 适配算子需要在 `examples/operators/piflow/target/excel-deps` 下准备以下 wheel 文件。发布程序会按照对应的依赖 JSON 文件校验固定摘要。

```sh
python -m pip download --only-binary=:all: --no-deps \
  --dest examples/operators/piflow/target/excel-deps \
  xlrd==2.0.2 rdflib==7.6.0 pyparsing==3.3.2
```

文本切词算子使用 `python-jieba@1.0` 运行时。[JiebaRuntime.Dockerfile](portable/JiebaRuntime.Dockerfile) 将固定版本的 Jieba 搜索分词程序、词典和许可添加到共享 Python 镜像。源码和许可的摘要见 [jieba-dependencies.json](portable/jieba-dependencies.json)。用 `register_additional_runtime.py ... jieba /path/to/python-jieba.tar.gz` 注册导出的镜像归档。
