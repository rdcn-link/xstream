package org.apache.spark.sql.piflow

import java.io.{ByteArrayInputStream, ByteArrayOutputStream}
import java.nio.file.{Files, Path}
import java.nio.file.attribute.{PosixFileAttributes, PosixFilePermissions}
import java.util.zip.{ZipEntry, ZipInputStream, ZipOutputStream}

import com.fasterxml.jackson.databind.JsonNode
import org.apache.arrow.memory.RootAllocator
import org.apache.arrow.vector.ipc.ArrowStreamReader
import org.apache.hadoop.fs.{FileStatus, LocalFileSystem, RawLocalFileSystem, Path => HadoopPath}
import org.apache.hadoop.fs.permission.FsPermission
import org.apache.spark.ml.{Estimator, Model}
import org.apache.spark.ml.classification._
import org.apache.spark.ml.clustering._
import org.apache.spark.ml.feature.Word2Vec
import org.apache.spark.ml.functions.{array_to_vector, vector_to_array}
import org.apache.spark.ml.util.MLWritable
import org.apache.spark.sql.{DataFrame, SparkSession}
import org.apache.spark.sql.catalyst.InternalRow
import org.apache.spark.sql.catalyst.expressions.UnsafeProjection
import org.apache.spark.sql.execution.arrow.ArrowConverters
import org.apache.spark.sql.functions.{col, split, trim}
import org.apache.spark.sql.util.ArrowUtils
import org.apache.spark.sql.vectorized.{ArrowColumnVector, ColumnarBatch}
import xstream.execution.{InferenceResult, OutputSample, PreviewLimits, StreamDescriptor}
import xstream.operator.{OperatorContext, TransformOperator}
import scala.collection.mutable.ArrayBuffer
import scala.jdk.CollectionConverters._

/** Use JVM filesystem permissions in the distroless Spark runtime. */
final class ModelFileSystem extends LocalFileSystem(new RawLocalFileSystem {
  override def setPermission(path: HadoopPath, permission: FsPermission): Unit = {
    Files.setPosixFilePermissions(pathToFile(path).toPath, PosixFilePermissions.fromString(permission.toString))
  }

  override def getFileStatus(path: HadoopPath): FileStatus = {
    val original = super.getFileStatus(path)
    val attributes = Files.readAttributes(pathToFile(path).toPath, classOf[PosixFileAttributes])
    val permissions = FsPermission.valueOf("-" + PosixFilePermissions.toString(attributes.permissions()))
    new FileStatus(original.getLen, original.isDirectory, original.getReplication, original.getBlockSize,
      attributes.lastModifiedTime().toMillis, attributes.lastAccessTime().toMillis, permissions,
      attributes.owner().getName, attributes.group().getName, original.getPath)
  }

  override def listStatus(path: HadoopPath): Array[FileStatus] =
    super.listStatus(path).map(status => getFileStatus(status.getPath))
})

abstract class SparkML(algorithm: String, phase: String) extends TransformOperator {
  private val limit = 32L * 1024 * 1024
  private val isTraining = phase == "training"
  private val isPrediction = phase == "prediction"

  override def inferOutputs(inputs: Map[String, StreamDescriptor], params: JsonNode): InferenceResult = {
    require(inputs.keySet == (if (isPrediction) Set("source", "model") else Set("source")), "unexpected input ports")
    val view = if (isTraining) "bytes" else "records"
    val format = if (isTraining) "binary" else "arrow"
    InferenceResult(Map("result" -> StreamDescriptor(Set(view), Set(format),
      certainty = if (isTraining) "known" else "unknown")))
  }

  override def previewOutputs(inputs: Map[String, StreamDescriptor], params: JsonNode, limits: PreviewLimits):
      Map[String, OutputSample] = Map.empty

  private def sparkSession(): SparkSession = {
    // The SDK has already captured the framed output stream.
    val output = System.out
    System.setOut(System.err)
    try createSparkSession() finally System.setOut(output)
  }

  private def createSparkSession(): SparkSession = {
    val spark = SparkSession.builder().master("local[2]").appName("PiFlow Spark ML")
      .config("spark.ui.enabled", "false")
      .config("spark.driver.host", "127.0.0.1")
      .config("spark.driver.bindAddress", "127.0.0.1")
      .config("spark.hadoop.fs.file.impl", classOf[ModelFileSystem].getName)
      .config("spark.sql.shuffle.partitions", "2")
      .config("spark.sql.adaptive.enabled", "false")
      .config("spark.rpc.netty.dispatcher.numThreads", "2")
      .config("spark.shuffle.io.serverThreads", "2")
      .config("spark.shuffle.io.clientThreads", "2")
      .getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    spark
  }

  private def readRecords(ctx: OperatorContext, spark: SparkSession): DataFrame = {
    val input = ctx.input("source")
    val schema = ArrowUtils.fromArrowSchema(input.schema)
    val project = UnsafeProjection.create(schema)
    val rows = ArrayBuffer.empty[InternalRow]
    var bytes = 0L
    input.foreachRecords { root =>
      bytes += root.getFieldVectors.asScala.map(_.getBufferSize.toLong).sum
      require(bytes <= limit && rows.size.toLong + root.getRowCount <= 200000, "Spark input exceeds 32 MiB or 200,000 rows")
      val batch = new ColumnarBatch(root.getFieldVectors.asScala.map(v => new ArrowColumnVector(v)).toArray, root.getRowCount)
      batch.rowIterator().asScala.foreach(row => rows += project(row).copy())
    }
    spark.asInstanceOf[org.apache.spark.sql.classic.SparkSession]
      .internalCreateDataFrame(spark.sparkContext.parallelize(rows.toVector, 2), schema)
  }

  private def emitRecords(ctx: OperatorContext, frame: DataFrame): Unit = {
    val schema = ArrowUtils.toArrowSchema(frame.schema, "UTC", true, false)
    val output = ctx.recordsOutput("result", schema)
    val allocator = new RootAllocator()
    val batches = ArrowConverters.toBatchWithSchemaIterator(frame.queryExecution.toRdd.map(_.copy()).toLocalIterator,
      frame.schema, 1024, 1024 * 1024, "UTC", true, false)
    try while (batches.hasNext) {
      val reader = new ArrowStreamReader(new ByteArrayInputStream(batches.next()), allocator)
      try while (reader.loadNextBatch()) output.write(reader.getVectorSchemaRoot)
      finally reader.close()
    } finally {
      batches.close()
      allocator.close()
    }
  }

  private def saveModel(model: MLWritable, dir: Path, ctx: OperatorContext): Unit = {
    model.save(dir.toUri.toString)
    val files = Files.walk(dir)
    val data = new ByteArrayOutputStream()
    val zip = new ZipOutputStream(data)
    var size = 0L
    try files.iterator().asScala.filter { file =>
      Files.isRegularFile(file) && !file.getFileName.toString.startsWith(".") &&
        !file.getFileName.toString.startsWith("_")
    }.foreach { file =>
      size += Files.size(file)
      require(size <= limit, "Spark model exceeds 32 MiB")
      zip.putNextEntry(new ZipEntry(dir.relativize(file).toString))
      Files.copy(file, zip)
      zip.closeEntry()
    } finally {
      files.close()
      zip.close()
    }
    val output = ctx.bytesOutput("result")
    data.toByteArray.grouped(64 * 1024).foreach(output.write(_))
  }

  private def unpackModel(ctx: OperatorContext, dir: Path): Unit = {
    val input = new ByteArrayOutputStream()
    ctx.input("model").foreachBytes { chunk =>
      require(input.size().toLong + chunk.length <= limit, "compressed Spark model exceeds 32 MiB")
      input.write(chunk)
    }
    val zip = new ZipInputStream(new ByteArrayInputStream(input.toByteArray))
    val buffer = new Array[Byte](16 * 1024)
    var size = 0L
    var count = 0
    try Iterator.continually(zip.getNextEntry).takeWhile(_ != null).foreach { entry =>
      val name = entry.getName
      require(!entry.isDirectory && name.matches("(?:[A-Za-z][A-Za-z0-9_-]{0,50}/){1,5}part-[A-Za-z0-9_.-]+"), "unexpected Spark model entry")
      count += 1
      require(count <= 128, "Spark model contains too many entries")
      val file = dir.resolve(name)
      Files.createDirectories(file.getParent)
      val output = Files.newOutputStream(file, java.nio.file.StandardOpenOption.CREATE_NEW, java.nio.file.StandardOpenOption.WRITE)
      try Iterator.continually(zip.read(buffer)).takeWhile(_ != -1).foreach { n =>
        size += n
        require(size <= limit, "expanded Spark model exceeds 32 MiB")
        output.write(buffer, 0, n)
      } finally output.close()
    } finally zip.close()
    require(Files.isDirectory(dir.resolve("metadata")) && Files.isDirectory(dir.resolve("data")), "incomplete Spark model")
  }

  private def estimator(params: JsonNode, inputWidth: Int): Estimator[_] = {
    val seed = 17L
    val maxIter = params.path("maxIter").asInt(8)
    val maxDepth = params.path("maxDepth").asInt(5)
    val k = params.path("k").asInt(2)
    require(maxIter >= 1 && maxIter <= 100 && maxDepth >= 1 && maxDepth <= 15 && k >= 2 && k <= 32,
      "expected maxIter in 1..100, maxDepth in 1..15 and k in 2..32")
    algorithm match {
      case "decision_tree" => new DecisionTreeClassifier().setMaxDepth(maxDepth).setSeed(seed)
      case "gbt" => new GBTClassifier().setMaxDepth(maxDepth).setMaxIter(maxIter).setSeed(seed)
      case "logistic_regression" => new LogisticRegression().setMaxIter(maxIter)
      case "multilayer_perceptron" =>
        val hidden = params.path("hiddenLayerSize").asInt(4)
        require(hidden >= 1 && hidden <= 256, "hiddenLayerSize must be in 1..256")
        new MultilayerPerceptronClassifier().setLayers(Array(inputWidth, hidden, 2)).setMaxIter(maxIter).setSeed(seed)
      case "naive_bayes" =>
        val smoothing = params.path("smoothing").asDouble(1)
        require(smoothing.isFinite && smoothing >= 0, "smoothing must be finite and nonnegative")
        new NaiveBayes().setSmoothing(smoothing)
      case "random_forest" =>
        val trees = params.path("numTrees").asInt(8)
        require(trees >= 1 && trees <= 100, "numTrees must be in 1..100")
        new RandomForestClassifier().setNumTrees(trees).setMaxDepth(maxDepth).setSeed(seed)
      case "bisecting_kmeans" => new BisectingKMeans().setK(k).setMaxIter(maxIter).setSeed(seed)
      case "gaussian_mixture" => new GaussianMixture().setK(k).setMaxIter(maxIter).setSeed(seed)
      case "kmeans" => new KMeans().setK(k).setMaxIter(maxIter).setSeed(seed)
      case "lda" => new LDA().setOptimizer("online").setK(k).setMaxIter(maxIter).setSeed(seed)
    }
  }

  private def load(uri: String): Model[_] = algorithm match {
    case "decision_tree" => DecisionTreeClassificationModel.load(uri)
    case "gbt" => GBTClassificationModel.load(uri)
    case "logistic_regression" => LogisticRegressionModel.load(uri)
    case "multilayer_perceptron" => MultilayerPerceptronClassificationModel.load(uri)
    case "naive_bayes" => NaiveBayesModel.load(uri)
    case "random_forest" => RandomForestClassificationModel.load(uri)
    case "bisecting_kmeans" => BisectingKMeansModel.load(uri)
    case "gaussian_mixture" => GaussianMixtureModel.load(uri)
    case "kmeans" => KMeansModel.load(uri)
    case "lda" => LocalLDAModel.load(uri)
  }

  private def features(frame: DataFrame, training: Boolean): DataFrame = {
    require(frame.columns.contains("features"), "expected a numeric list column named features")
    require(!frame.columns.contains("prediction") && !frame.columns.contains("topicDistribution"),
      "prediction and topicDistribution are reserved output fields")
    val classification = Set("decision_tree", "gbt", "logistic_regression", "multilayer_perceptron", "naive_bayes", "random_forest")
    val input = frame.withColumn("features", array_to_vector(col("features")))
    if (training && classification(algorithm)) input.withColumn("label", col("label").cast("double")) else input
  }

  private def embedding(frame: DataFrame, params: JsonNode): DataFrame = {
    val column = params.path("column").asText("text")
    val dimensions = params.path("vectorSize").asInt(4)
    require(dimensions >= 1 && dimensions <= 256, "vectorSize must be in 1..256")
    require(column.matches("[a-zA-Z_][a-zA-Z0-9_]*") && frame.columns.contains(column), "unknown text column")
    require(!frame.columns.contains("tokens") && !frame.columns.contains("embedding"), "tokens and embedding are reserved")
    val words = frame.withColumn("tokens", split(trim(col(column)), "\\s+"))
    val model = new Word2Vec().setInputCol("tokens").setOutputCol("embedding")
      .setVectorSize(dimensions).setMinCount(1).setMaxIter(5).setNumPartitions(1).setSeed(17L).fit(words)
    model.transform(words).drop("tokens").withColumn("embedding", vector_to_array(col("embedding")))
  }

  override def process(ctx: OperatorContext): Unit = {
    val temporary = Files.createTempDirectory("piflow-spark-ml-")
    val modelDir = temporary.resolve("model")
    try {
      if (isPrediction) unpackModel(ctx, modelDir)
      val spark = sparkSession()
      try {
        val frame = readRecords(ctx, spark)
        if (algorithm == "word_to_vec") emitRecords(ctx, embedding(frame, ctx.params))
        else if (isTraining) {
          val data = features(frame, training = true)
          val width = frame.select("features").first().getSeq[Any](0).size
          val model = estimator(ctx.params, width).fit(data).asInstanceOf[MLWritable]
          saveModel(model, modelDir, ctx)
        } else {
          val input = features(frame, training = false)
          val predicted = load(modelDir.toUri.toString).transform(input)
          val name = if (algorithm == "lda") "topicDistribution" else "prediction"
          val value = if (algorithm == "lda") vector_to_array(col(name)) else col(name).cast("double")
          val scalarResult = predicted.withColumn(name, value).withColumn("features", vector_to_array(col("features")))
          val columns = frame.columns.map(scalarResult.col).toIndexedSeq :+ scalarResult.col(name)
          emitRecords(ctx, scalarResult.select(columns: _*))
        }
      } finally spark.stop()
    } finally {
      val paths = Files.walk(temporary)
      try paths.iterator().asScala.toVector.reverse.foreach(Files.deleteIfExists)
      finally paths.close()
    }
  }
}
