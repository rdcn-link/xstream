name := "xstream-dacp-client"
organization := "cn.conodata"
version := "0.1.0-SNAPSHOT"
scalaVersion := "2.13.16"
Compile / PB.protoSources += baseDirectory.value / ".." / "proto"
PB.protocVersion := "3.25.5"
Compile / PB.targets := Seq(PB.gens.java(PB.protocVersion.value) -> (Compile / sourceManaged).value)
libraryDependencies ++= Seq(
  "org.apache.arrow" % "flight-core" % "18.3.0",
  "org.apache.arrow" % "arrow-memory-netty" % "18.3.0",
  "org.scalatest" %% "scalatest" % "3.2.19" % Test)
Test / fork := true
Test / javaOptions ++= Seq("--add-opens=java.base/java.nio=ALL-UNNAMED", "-Dio.netty.tryReflectionSetAccessible=true")

lazy val unionProtocol = RootProject(file("../xstream-dacp-protocol"))
dependsOn(unionProtocol)

lazy val scientificViews = RootProject(file("../../xstream-data/xstream-data-scientific-views"))
lazy val dataCore = RootProject(file("../../xstream-data/xstream-data-core"))
dependsOn(dataCore, scientificViews % "runtime->compile;test->compile")
