organization := "cn.conodata"
name := "xstream-engine"
version := "0.1.0-SNAPSHOT"
scalaVersion := "2.13.16"
lazy val XstreamOperatorInference = RootProject(file("../xstream-operator-inference"))
dependsOn(XstreamOperatorInference)
lazy val executionApi = RootProject(file("../xstream-execution-api"))
dependsOn(executionApi)
libraryDependencies ++= Seq("com.github.docker-java" % "docker-java-core" % "3.4.1", "com.github.docker-java" % "docker-java-transport-httpclient5" % "3.4.1", "org.scalatest" %% "scalatest" % "3.2.19" % Test)
// Keep Maven's nearest dependency selection compatible with the bundled format plugins.
libraryDependencies ++= Seq(
  "commons-io" % "commons-io" % "2.20.0",
  "commons-codec" % "commons-codec" % "1.19.0")
Test / fork := true
Test / javaOptions ++= Seq("--add-opens=java.base/java.nio=ALL-UNNAMED", "-Dio.netty.tryReflectionSetAccessible=true")
libraryDependencies ++= Seq("org.apache.arrow" % "arrow-memory-netty" % "18.3.0")
lazy val testDatasets = RootProject(file("../xstream-data/xstream-data-files"))
lazy val testStatic = RootProject(file("../xstream-data/xstream-data-catalog-static"))
lazy val testFormats = RootProject(file("../xstream-data/xstream-data-formats-basic"))
dependsOn(testDatasets % "test->compile", testStatic % "test->compile", testFormats % "test->compile")

enablePlugins(JavaAppPackaging)
Compile / mainClass := Some("xstream.runner.Main")
executableScriptName := "xstream-runner"
Universal / javaOptions ++= Seq("-J--add-opens=java.base/java.nio=ALL-UNNAMED", "-J-Dio.netty.tryReflectionSetAccessible=true")

lazy val bundledDatasets = RootProject(file("../xstream-data/xstream-data-files"))
lazy val bundledCatalog = RootProject(file("../xstream-data/xstream-data-catalog-static"))
lazy val bundledFormats = RootProject(file("../xstream-data/xstream-data-formats-basic"))
dependsOn(bundledDatasets % "runtime->compile", bundledCatalog % "runtime->compile", bundledFormats % "runtime->compile")
lazy val XstreamPluginOperatorExecutors = RootProject(file("../plugins/xstream-plugin-operator-executors"))
dependsOn(XstreamPluginOperatorExecutors % "runtime->compile")
lazy val executionFile = RootProject(file("../plugins/xstream-plugin-execution-file"))
dependsOn(executionFile % "runtime->compile;test->compile")

lazy val dataScientificcodecs = RootProject(file("../xstream-data/xstream-data-scientific-views"))
dependsOn(dataScientificcodecs % "runtime->compile;test->compile")

lazy val dataNetcdf = RootProject(file("../xstream-data/xstream-data-netcdf"))
dependsOn(dataNetcdf % "runtime->compile;test->compile")

lazy val dataFits = RootProject(file("../xstream-data/xstream-data-fits"))
dependsOn(dataFits % "runtime->compile;test->compile")

lazy val dataFasta = RootProject(file("../xstream-data/xstream-data-fasta"))
dependsOn(dataFasta % "runtime->compile;test->compile")


lazy val dataCore = RootProject(file("../xstream-data/xstream-data-core"))
dependsOn(dataCore)

lazy val testArchives = RootProject(file("../xstream-data/xstream-data-archives"))
dependsOn(testArchives % "runtime->compile;test->compile")
