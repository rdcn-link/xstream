name := "xstream-execution-api"
organization := "cn.conodata"
version := "0.1.0-SNAPSHOT"
scalaVersion := "2.13.16"
lazy val dataCore = RootProject(file("../xstream-data/xstream-data-core"))
lazy val operatorContract = RootProject(file("../xstream-operator-sdk/contract"))
dependsOn(dataCore, operatorContract)

libraryDependencies ++= Seq("com.fasterxml.jackson.core" % "jackson-databind" % "2.18.3", "org.yaml" % "snakeyaml" % "2.3")
