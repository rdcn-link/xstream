name := "xstream-plugin-execution-file"
organization := "cn.conodata"
version := "0.1.0-SNAPSHOT"
scalaVersion := "2.13.16"
lazy val pluginApi = RootProject(file("../../xstream-execution-api"))
dependsOn(pluginApi)

lazy val dataCore = RootProject(file("../../xstream-data/xstream-data-core"))
dependsOn(dataCore)

libraryDependencies += "org.apache.arrow" % "arrow-memory-netty" % "18.3.0"
