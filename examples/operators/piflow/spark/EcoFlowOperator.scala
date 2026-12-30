package org.apache.spark.sql.dacp

import _root_.xstream.execution.{InferenceDiagnostic,InferenceResult,OutputSample,PreviewLimits,StreamDescriptor}


import cn.piflow.{JobContext,JobInputStream,JobOutputStream}
import cn.piflow.conf.ConfigurableStop
import com.fasterxml.jackson.databind.JsonNode
import xstream.operator.{TransformOperator,OperatorContext}
import org.apache.arrow.memory.RootAllocator
import org.apache.arrow.vector.ipc.ArrowStreamReader
import org.apache.spark.sql.{DataFrame,SparkSession}
import org.apache.spark.sql.catalyst.InternalRow
import org.apache.spark.sql.catalyst.expressions.UnsafeProjection
import org.apache.spark.sql.execution.arrow.ArrowConverters
import org.apache.spark.sql.util.ArrowUtils
import org.apache.spark.sql.vectorized.{ArrowColumnVector,ColumnarBatch}
import java.io.ByteArrayInputStream
import scala.collection.mutable.ArrayBuffer
import scala.jdk.CollectionConverters._

/** Shared Spark environment, thin wrappers, explicit bounded input materialization. */
abstract class EcoFlowOperator(className:String,ports:Map[String,String],required:Set[String]) extends TransformOperator {
  private val number = "[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
  private val field = "[A-Za-z_][A-Za-z0-9_]{0,99}"
  private val numeric = Set("longitude","latitude","maxValue","minValue","flagValue","qualityControlMarkerValue",
    "multiple","para_H","equipmentHeightDifference","time_interval","partitionNum","mdv_num")
  private val comparison = s"$field\\s*(?:<=|>=|<>|!=|=|<|>)\\s*$number"

  private def validated(params:JsonNode):Map[String,Any]={
    require(params.isObject && params.fieldNames.asScala.toSet==required,"missing or unexpected parameters")
    params.fields.asScala.map { entry =>
      val key=entry.getKey
      val value=entry.getValue
      require(value.isTextual,"parameter must be a string: "+key)
      val text=value.asText
      require(text.length<=2048,"parameter is too long: "+key)
      if (key=="additionalCondition")
        require(text.isEmpty || text.matches(s"(?i)$comparison(?:\\s+(?:AND|OR)\\s+$comparison)*"),"expected numeric column comparisons")
      else if (key=="statisticalType") require(Set("stddev","variance")(text),"expected stddev or variance")
      else if (numeric(key)) {
        val parts=text.split(",",-1).map(_.trim)
        require((parts.length==1 || key=="equipmentHeightDifference") &&
          parts.forall(p=>p.matches(number) && p.toDouble.isFinite),"expected finite numeric value: "+key)
        if (key=="partitionNum") require(text.toInt>=1 && text.toInt<=8,"partitionNum must be between 1 and 8")
        if (key=="mdv_num") require(text.toInt>=1 && text.toInt<=365,"mdv_num must be between 1 and 365")
      } else require(text.split(",",-1).forall(_.trim.matches(field)),"expected column identifiers: "+key)
      key->text
    }.toMap
  }

  final def inferOutputs(inputs:Map[String,StreamDescriptor],params:JsonNode):InferenceResult={
    require(inputs.keySet==ports.keySet,"unexpected input ports")
    validated(params)
    InferenceResult(Map("result"->StreamDescriptor(Set("records"),Set("arrow"),certainty="unknown")),
      Vector(InferenceDiagnostic("warning","spark_dynamic_schema","Spark output schema requires execution")))
  }

  override def previewOutputs(inputs:Map[String,StreamDescriptor],params:JsonNode,limits:PreviewLimits):Map[String,OutputSample]=
    Map.empty

  def process(ctx:OperatorContext):Unit={
    require(ctx.inputNames.toSet==ports.keySet,"unexpected input ports")
    val p=validated(ctx.params)
    val stop=Class.forName(className).getDeclaredConstructor().newInstance().asInstanceOf[ConfigurableStop]
    stop.setProperties(p)
    if(className.contains("StorageItemPM_")){
      val heights=p("equipmentHeightDifference").toString.split(",").map(_.trim.toDouble)
      require(heights.length==7 && heights.forall(x=>x.isFinite && x>=0),"seven finite nonnegative layer heights required")
      require(p("everyTaFields").toString.split(",").length==7,"seven temperature fields required")
      p.get("everyPvaporFields").foreach(x=>require(x.toString.split(",").length==7,"seven vapor fields required"))
      require(p("time_interval").toString.toInt>0,"positive interval in seconds required")
    }
    if(className.contains("WildSpotCulling")){
      require(!p("fields").toString.contains(",") && p("fields").toString.nonEmpty,"this outlier adapter accepts one field per step")
      require(Set("stddev","variance").contains(p("statisticalType").toString),"statisticalType must be stddev or variance")
      require(p("multiple").toString.toDouble>=0,"multiple must be nonnegative")
      require(p("flagValue").toString.toDouble.isFinite,"flagValue must be finite")
    }
    p.get("mdv_num").foreach { value=>
      val window=value.toString.toInt
      require(window>0 && (!className.endsWith("MDV_G") || window%2==1),"positive window required; sliding MDV requires odd window")
    }
    val spark=SparkSession.builder().master("local[2]").appName("DACP EcoFlow")
      .config("spark.ui.enabled","false").config("spark.driver.host","127.0.0.1")
      .config("spark.driver.bindAddress","127.0.0.1").config("spark.sql.shuffle.partitions","2")
      .config("spark.sql.adaptive.enabled","false").config("spark.sql.autoBroadcastJoinThreshold","-1")
      .config("spark.rpc.netty.dispatcher.numThreads","2").config("spark.shuffle.io.serverThreads","2")
      .config("spark.shuffle.io.clientThreads","2")
      .config("spark.sql.session.timeZone","UTC").config("spark.sql.ansi.enabled","false")
      .config("spark.sql.legacy.allowUntypedScalaUDF","true").getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    val allocator=new RootAllocator()
    try {
      val inputs=ctx.inputNames.map { name=>
        val in=ctx.input(name);require(in.representation=="records","records input required")
        val schema=ArrowUtils.fromArrowSchema(in.schema)
        val projection=UnsafeProjection.create(schema)
        val rows=ArrayBuffer.empty[InternalRow];var bytes=0L
        in.foreachRecords { root=>
          bytes+=root.getFieldVectors.asScala.map(_.getBufferSize.toLong).sum
          require(bytes<=128L*1024*1024 && rows.size+root.getRowCount<=1000000,"Spark input exceeds 128 MiB or one million rows")
          val batch=new ColumnarBatch(root.getFieldVectors.asScala.map(v=>new ArrowColumnVector(v)).toArray,root.getRowCount)
          batch.rowIterator().asScala.foreach(row=>rows+=projection(row).copy())
          // The SDK owns and closes the vectors; do not close the borrowed ColumnarBatch.
        }
        val classic=spark.asInstanceOf[org.apache.spark.sql.classic.SparkSession]
        ports(name)->classic.internalCreateDataFrame(spark.sparkContext.parallelize(rows.toVector,2),schema)
      }.toMap
      val input=new JobInputStream {
        def read():DataFrame={require(inputs.size==1,"named input required");inputs.values.head}
        def read(port:String):DataFrame=inputs.getOrElse(port,throw new IllegalArgumentException("unknown upstream input: "+port))
      }
      var result:Option[DataFrame]=None
      val output=new JobOutputStream { def write(df:DataFrame):Unit={require(result.isEmpty,"single output expected");result=Some(df)} }
      val context=new JobContext { def get[T]()(implicit m:Manifest[T]):T={require(m.runtimeClass==classOf[SparkSession]);spark.asInstanceOf[T]} }
      stop.perform(input,output,context)
      val df=result.getOrElse(throw new IllegalStateException("upstream operator produced no result"))
      val schema=ArrowUtils.toArrowSchema(df.schema,"UTC",true,false)
      val out=ctx.recordsOutput("result",schema)
      // Spark execution iterators reuse UnsafeRow storage; copy before partition collection.
      val batches=ArrowConverters.toBatchWithSchemaIterator(df.queryExecution.toRdd.map(_.copy()).toLocalIterator,
        df.schema,1024,1024*1024,"UTC",true,false)
      try while(batches.hasNext){
        val reader=new ArrowStreamReader(new ByteArrayInputStream(batches.next()),allocator)
        try while(reader.loadNextBatch())out.write(reader.getVectorSchemaRoot)finally reader.close()
      }finally batches.close()
    }finally {allocator.close();spark.stop()}
  }
}
