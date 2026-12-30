package xstream.galaxy

import java.io.InputStream
import java.util.Locale
import com.fasterxml.jackson.core.JsonPointer
import com.fasterxml.jackson.databind.{DeserializationFeature, JsonNode, ObjectMapper}
import scala.collection.mutable.ArrayBuffer
import scala.jdk.CollectionConverters._

abstract class TabularUtilities(op: String) extends ExtendedOperator(op) {
  private val mapper = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)

  override protected def format: String = operation match {
    case "table_to_geojson" => "geojson"
    case "jq_path" => "json"
    case "draw_stacked_barplot" => "svg"
    case _ => "tsv"
  }

  override protected def validate(p: JsonNode): Unit = {
    super.validate(p)
    if (operation == "jq_path") {
      val pointer = param(p, "pointer").asText
      require(pointer.matches("(?:/(?:[^/~]|~[01])*)*"), "expected a JSON Pointer")
    }
    if (operation == "table_to_geojson")
      require(param(p, "latitude_column") != param(p, "longitude_column"), "coordinate columns must differ")
  }

  protected def run(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val line = (value: String) => emit(value + "\n")
    operation match {
      case "filter_tabular" => filter(input, line, p)
      case "table_compute" => compute(input, line, p)
      case "summary_statistics" => summary(input, line, p)
      case "table_to_geojson" => geojson(input, emit, p)
      case "jq_path" => project(input, line, p)
      case "draw_stacked_barplot" => stacked(input, line)
    }
  }

  private def fields(line: String): Array[String] = line.split("\t", -1)

  private def number(value: String): Double = {
    require(value.length <= 128, "numeric field is too long")
    val n = value.toDouble
    require(n.isFinite && math.abs(n) <= 1e100, "expected a bounded finite number")
    n
  }

  private def fixed(value: Double): String = {
    require(value.isFinite, "numeric result outside the supported domain")
    String.format(Locale.ROOT, "%.6f", Double.box(if (value == 0) 0d else value))
  }

  private def filter(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val skip = param(p, "skip").asInt
    val dropComments = param(p, "drop_comments").asBoolean
    val appendNumber = param(p, "append_number").asBoolean
    val columns = param(p, "columns").elements.asScala.map(_.asInt - 1).toVector
    var inputRow = 0L
    var outputRow = 0L
    lines(input) { row =>
      inputRow += 1
      if (inputRow > skip && !(dropComments && row.startsWith("#"))) {
        outputRow += 1
        val selected = if (columns.isEmpty) row else {
          val parts = fields(row)
          require(columns.forall(_ < parts.length), "selected column is missing")
          require(columns.iterator.map(i => parts(i).length.toLong + 1).sum <= 1048576,
            "selected fields exceed the output row budget")
          columns.map(parts(_)).mkString("\t")
        }
        emit(if (appendNumber) selected + "\t" + outputRow else selected)
      }
    }
  }

  private def compute(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val column = param(p, "column").asInt - 1
    val header = param(p, "header").asBoolean
    val evaluate: Double => Double = param(p, "function").asText match {
      case "log" => math.log
      case "log10" => math.log10
      case "exp" => math.exp
      case "floor" => math.floor
      case "ceil" => math.ceil
      case "sqrt" => math.sqrt
    }
    var first = true
    lines(input) { row =>
      if (first && header) emit(row)
      else {
        val parts = fields(row)
        require(column < parts.length, "numeric column is missing")
        parts(column) = fixed(evaluate(number(parts(column))))
        emit(parts.mkString("\t"))
      }
      first = false
    }
  }

  private def summary(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val column = param(p, "column").asInt - 1
    val values = ArrayBuffer.empty[Double]
    lines(input) { row =>
      if (row.nonEmpty && !row.startsWith("#")) {
        val parts = fields(row)
        require(column < parts.length, "summary column is missing")
        val value = parts(column)
        if (value.nonEmpty && value != "NA") {
          require(values.size < 100000, "summary exceeds 100000 observations")
          values += number(value)
        }
      }
    }
    require(values.nonEmpty, "summary requires at least one observation")
    val sorted = values.sorted
    def quantile(probability: Double): Double = {
      val rank = (sorted.size - 1) * probability
      val lower = rank.toInt
      val upper = math.ceil(rank).toInt
      sorted(lower) + (rank - lower) * (sorted(upper) - sorted(lower))
    }
    val total = values.sum
    val mean = total / values.size
    val deviation = if (values.size == 1) "NA"
      else fixed(math.sqrt(values.iterator.map(v => (v - mean) * (v - mean)).sum / (values.size - 1)))
    emit("#sum\tmean\tstdev\t0%\t25%\t50%\t75%\t100%")
    val quantiles = Vector(0d, 0.25, 0.5, 0.75, 1d).map(q => fixed(quantile(q)))
    emit((Vector(fixed(total), fixed(mean), deviation) ++ quantiles).mkString("\t"))
  }

  private def geojson(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val latitude = param(p, "latitude_column").asInt - 1
    val longitude = param(p, "longitude_column").asInt - 1
    val header = param(p, "has_header").asBoolean
    var names = Option.empty[Array[String]]
    var written = false
    emit("""{"type":"FeatureCollection","features":[""")
    lines(input) { row =>
      val parts = fields(row)
      require(parts.length > math.max(latitude, longitude) && parts.length <= 128, "coordinate columns are missing")
      val isHeader = header && names.isEmpty
      if (names.isEmpty) {
        val labels = if (header) parts else parts.indices.map(i => s"column_${i + 1}").toArray
        require(labels.distinct.length == labels.length && labels.forall(_.nonEmpty), "column names must be unique and nonempty")
        names = Some(labels)
      }
      if (!isHeader) {
        require(parts.length == names.get.length, "table rows must have the same width")
        val lat = number(parts(latitude))
        val lon = number(parts(longitude))
        require(math.abs(lat) <= 90 && math.abs(lon) <= 180, "coordinates must be WGS 84 longitude and latitude")
        val feature = mapper.createObjectNode().put("type", "Feature")
        feature.putObject("geometry").put("type", "Point").putArray("coordinates").add(lon).add(lat)
        val properties = feature.putObject("properties")
        parts.indices.filter(i => i != latitude && i != longitude).foreach(i => properties.put(names.get(i), parts(i)))
        if (written) emit(",")
        emit(mapper.writeValueAsString(feature))
        written = true
      }
    }
    emit("]}\n")
  }

  private def project(input: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    val pointer = JsonPointer.compile(param(p, "pointer").asText)
    lines(input) { row =>
      if (row.trim.nonEmpty) {
        val value = mapper.readTree(row).at(pointer)
        emit(if (value.isMissingNode) "null" else mapper.writeValueAsString(value))
      }
    }
  }

  private def stacked(input: InputStream, emit: String => Unit): Unit = {
    def escape(s: String): String = {
      require(s.length <= 80 && !s.exists(Character.isISOControl), "chart labels must be at most 80 printable characters")
      s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")
    }
    val palette = Vector("#2563eb", "#0f766e", "#b45309", "#7c3aed", "#be123c", "#475569")
    val series = ArrayBuffer.empty[(String, Vector[Double])]
    var labels = Vector.empty[String]
    lines(input) { row =>
      val parts = fields(row)
      require(parts.length >= 2 && parts.length <= 25, "expected a category and up to 24 criteria")
      if (labels.isEmpty) labels = parts.drop(1).map(escape).toVector
      else {
        require(series.size < 24 && parts.length == labels.size + 1, "expected up to 24 equal-width category rows")
        val values = parts.drop(1).map(number).toVector
        require(values.forall(_ >= 0), "stacked bars require nonnegative values")
        series += escape(parts.head) -> values
      }
    }
    require(labels.nonEmpty && series.nonEmpty, "chart needs a header and category rows")
    val width = 100 + labels.size * 120
    val height = 322 + series.size * 18
    val maximum = labels.indices.map(i => series.iterator.map(_._2(i)).sum).max
    val scale = if (maximum == 0) 0d else 230d / maximum
    emit(s"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 $width $height" role="img">""")
    emit("<title>Stacked counts by criterion</title>")
    labels.zipWithIndex.foreach { case (label, index) =>
      active()
      val x = 42 + index * 120
      var top = 256d
      series.zipWithIndex.foreach { case ((category, values), color) =>
        val size = values(index) * scale
        top -= size
        emit(s"""<rect x="$x" y="${fixed(top)}" width="66" height="${fixed(size)}" fill="${palette(color % palette.size)}"><title>$category: ${values(index)}</title></rect>""")
      }
      emit(s"""<text x="$x" y="276">$label</text>""")
    }
    series.zipWithIndex.foreach { case ((category, _), i) =>
      emit(s"""<text x="42" y="${310 + i * 18}" fill="${palette(i % palette.size)}">$category</text>""")
    }
    emit("</svg>")
  }
}

abstract class ConcatenatedText(op: String) extends PairedStreams(op) {
  protected def runPair(reference: InputStream, source: InputStream, emit: String => Unit, p: JsonNode): Unit = {
    lines(source)(value => emit(value + "\n"))
    lines(reference)(value => emit(value + "\n"))
  }
}
