# Import XStream as a dependency

[中文](maven-dependencies_zh.md)

XStream JVM modules are published in the [XStream Maven repository](https://xstream.conodata.cn/maven/) under `cn.conodata`. Use version `0.1.1`, JDK 17 and Scala 2.13. The public repository requires no credentials.

| Module | Purpose |
| --- | --- |
| `xstream-engine` | Embed the execution engine or launch the Runner |
| `xstream-operator-sdk` | Develop operators in Scala or Java |
| `xstream-data-core` | Work with datasets, Items and DataViews |
| `xstream-execution-api` | Implement an execution plugin or use execution contracts |
| `xstream-operator-inference` | Embed structure or sample inference |
| `xstream-dacp-client` | Open remote DACP Items |

Select dataset providers and format plugins by artifact name. Keep XStream modules on the same version. See [plugin configuration](plugins.md).

## sbt

```scala
scalaVersion := "2.13.16"

resolvers ++= Seq(
  "XStream" at "https://xstream.conodata.cn/maven/",
  "Unidata" at "https://artifacts.unidata.ucar.edu/repository/unidata-all/"
)

libraryDependencies += "cn.conodata" %% "xstream-engine" % "0.1.1"
```

The engine includes the NetCDF plugin on its runtime classpath. Unidata serves its Java dependencies. With `sbt.override.build.repos=true`, add `xstream: https://xstream.conodata.cn/maven/` and the Unidata repository to the active `[repositories]` configuration.

## Maven and Gradle

In Maven, include the Scala binary suffix `_2.13` in the artifact ID:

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

Gradle uses the same Maven coordinates:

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

When running Arrow code, add `--add-opens=java.base/java.nio=ALL-UNNAMED` and `-Dio.netty.tryReflectionSetAccessible=true` to the application JVM. See [embedding and collecting results](embedding.md) to execute a Job.

## Stage a release

Publish modular JARs, POMs, sources and API documentation to an empty Maven repository directory from the XStream checkout:

```sh
scripts/stage-maven-release.sh 0.1.1 /tmp/xstream-maven-0.1.1
```

Use a new version for each published build. Verify the staged packages with a consumer build before serving the generated directory tree from the Maven repository.
