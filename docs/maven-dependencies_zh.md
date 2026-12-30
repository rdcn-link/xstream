# 将 XStream 导入为依赖

[English](maven-dependencies.md)

XStream 的 JVM 模块发布在 [XStream Maven 仓库](https://xstream.conodata.cn/maven/)，组 ID 为 `cn.conodata`。使用 `0.1.1` 版、JDK 17 和 Scala 2.13。公开仓库无需凭证。

| 模块 | 用途 |
| --- | --- |
| `xstream-engine` | 嵌入执行引擎或启动 Runner |
| `xstream-operator-sdk` | 用 Scala 或 Java 开发算子 |
| `xstream-data-core` | 使用数据集、Item 和 DataView |
| `xstream-execution-api` | 实现执行插件或使用执行契约 |
| `xstream-operator-inference` | 嵌入结构或样本推断 |
| `xstream-dacp-client` | 打开远程 DACP Item |

按构件名选择数据集 Provider 和格式插件。同一应用中的 XStream 模块请使用相同版本。参见[插件配置](plugins_zh.md)。

## sbt

```scala
scalaVersion := "2.13.16"

resolvers ++= Seq(
  "XStream" at "https://xstream.conodata.cn/maven/",
  "Unidata" at "https://artifacts.unidata.ucar.edu/repository/unidata-all/"
)

libraryDependencies += "cn.conodata" %% "xstream-engine" % "0.1.1"
```

引擎在运行时 classpath 中包含 NetCDF 插件，相关 Java 依赖由 Unidata 提供。启用 `sbt.override.build.repos=true` 时，在实际使用的 `[repositories]` 配置中加入 `xstream: https://xstream.conodata.cn/maven/` 和 Unidata 仓库。

## Maven 和 Gradle

Maven 的构件 ID 包含 Scala 二进制版本后缀 `_2.13`：

```xml
<repositories>
  <repository>
    <id>xstream</id>
    <url>https://xstream.conodata.cn/maven/</url>
  </repository>
</repositories>
<dependencies>
  <dependency>
    <groupId>cn.conodata</groupId>
    <artifactId>xstream-engine_2.13</artifactId>
    <version>0.1.1</version>
  </dependency>
</dependencies>
```

Gradle 使用相同的 Maven 坐标：

```kotlin
repositories {
    mavenCentral()
    maven { url = uri("https://xstream.conodata.cn/maven/") }
    maven { url = uri("https://artifacts.unidata.ucar.edu/repository/unidata-all/") }
}

dependencies {
    implementation("cn.conodata:xstream-engine_2.13:0.1.1")
}
```

运行 Arrow 程序时，给应用 JVM 增加 `--add-opens=java.base/java.nio=ALL-UNNAMED` 和 `-Dio.netty.tryReflectionSetAccessible=true`。Job 执行示例见[嵌入引擎与收集结果](embedding_zh.md)。

## 准备发布

在 XStream 源码目录中执行以下命令，将各模块的 JAR、POM、源码和 API 文档发布到空的 Maven 仓库目录：

```sh
scripts/stage-maven-release.sh 0.1.1 /tmp/xstream-maven-0.1.1
```

每次公开发布使用新版本。先用独立的依赖方项目验证构件，再通过 Maven 仓库对外提供生成的目录。
