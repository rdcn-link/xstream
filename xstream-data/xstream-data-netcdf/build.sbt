name := "xstream-data-netcdf"
organization := "cn.conodata"
version := "0.1.0-SNAPSHOT"
scalaVersion := "2.13.16"
lazy val dataCore=RootProject(file("../xstream-data-core"))
dependsOn(dataCore)
libraryDependencies ++= Seq("edu.ucar" % "cdm-core" % "5.5.3")
