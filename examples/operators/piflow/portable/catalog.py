"""Portable PiFlow operator contracts and example inputs."""

from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import uuid

CLASSIC = "777361c4e72b2c5457479683916b7c8e635289ff"


def parameter(value, description, **schema):
    kind = {str: "string", bool: "boolean", int: "integer", float: "number", list: "array"}[type(value)]
    return ({"type": kind, "description": description, **schema}, value)


TEXT = "Replace the selected string columns while preserving other fields."
COLUMN = parameter("value", "Comma-separated names of existing string columns.", minLength=1)
IN_NUMBER = parameter("value", "Name of the numeric input column.", minLength=1)
OUT_NUMBER = parameter("scaled", "Name of the numeric result column.", minLength=1)
TEST_NUMBERS = [{"value": 0}, {"value": 1}, {"value": 2}, {"value": None}]
CATALOG = {}


def define(name, source, title, description, group, fixture, expected, output="records", **params):
    CATALOG[name] = {
        "source": source, "commit": CLASSIC, "title": title, "description": description,
        "group": group, "fixture": fixture, "expected": expected, "output_view": output,
        "params": {key: value for key, (_, value) in params.items()},
        "schema": {key: schema for key, (schema, _) in params.items()},
    }


for name, cls, title, description, sample, expected in [
    ("email_clean", "EmailClean", "Email cleaning",
     "Convert full-width characters, lowercase the address and return an empty string for malformed addresses.",
     "ＤＥＭＯ@example.org", "demo@example.org"),
    ("phone_number_clean", "PhoneNumberClean", "Mobile number cleaning",
     "Normalize digits, remove separators and keep only mainland mobile numbers with upstream prefixes 13–15, 17 or 18.",
     "１３８-００００-００００", "13800000000"),
    ("identity_number_clean", "IdentityNumberClean", "Identity number cleaning",
     "Normalize Chinese identity number text and check the final checksum character of an 18-digit number.",
     " １１１１１１１１１１１１１１１ ", "111111111111111"),
    ("province_clean", "ProvinceClean", "Province name cleaning",
     "Normalize common Chinese province names, suffixes and exact romanized names.",
     "Guizhou", "贵州"),
    ("title_clean", "TitleClean", "Title cleaning",
     "Convert full-width ASCII characters and ideographic spaces in titles.",
     "Ｔｉｔｌｅ　１", "Title 1"),
]:
    null = "" if name == "province_clean" else None
    define(name, f"clean/{cls}.scala", title, description + " " + TEXT, "Data cleaning",
           [{"value": sample, "id": 1}, {"value": None, "id": 2}],
           [{"value": expected, "id": 1}, {"value": null, "id": 2}], columnName=COLUMN)

define("max_min_normalization", "normalization/MaxMinNormalization.scala", "Min-max normalization",
       "Scale the selected column to [0, 1]. The step materializes the input; a constant column produces nulls.",
       "Statistics", TEST_NUMBERS, [{"value": row["value"], "scaled": scaled}
                                     for row, scaled in zip(TEST_NUMBERS, [0.0, 0.5, 1.0, None])],
       inputCol=IN_NUMBER, outputCol=OUT_NUMBER)
define("scope_normalization", "normalization/ScopeNormalization.scala", "Range normalization",
       "Linearly map the observed minimum and maximum to a user-specified range. Constant values map to null.",
       "Statistics", TEST_NUMBERS, [{"value": row["value"], "scaled": scaled}
                                     for row, scaled in zip(TEST_NUMBERS, [10.0, 15.0, 20.0, None])],
       inputCol=IN_NUMBER, outputCol=OUT_NUMBER,
       range=parameter([10, 20], "Lower and upper bounds, in that order.", minItems=2, maxItems=2, items={"type": "number"}))
define("z_score", "normalization/ZScore.scala", "Z-score standardization",
       "Standardize numeric columns with their sample standard deviations. A zero or undefined standard deviation produces nulls.",
       "Statistics", TEST_NUMBERS, [{"value": row["value"], "scaled": scaled}
                                     for row, scaled in zip(TEST_NUMBERS, [-1.0, 0.0, 1.0, None])],
       inputCols=parameter("value", "Comma-separated names of numeric input columns."),
       outputCols=parameter("scaled", "Comma-separated names of result columns in the same order."))
define("discretization", "normalization/Discretization.scala", "Numeric discretization",
       "Assign zero-based numeric bins using upstream equal-width unit cuts or exact equal-frequency quantiles.",
       "Statistics", TEST_NUMBERS, [{"value": row["value"], "scaled": scaled}
                                     for row, scaled in zip(TEST_NUMBERS, [0.0, 1.0, 1.0, None])],
       inputCol=IN_NUMBER, outputCol=OUT_NUMBER,
       numBins=parameter(2, "Number of buckets from 2 to 1,000.", minimum=2, maximum=1000),
       method=parameter("EqualWidth", "EqualWidth uses unit cuts and accepts values from zero through numBins. EqualFrequency uses observed quantiles.",
                        enum=["EqualWidth", "EqualFrequency"]))

JSON_RECORDS = [{"name": "sample", "id": 1}, {"name": "next", "id": None}]
define("json_parser", "json/JsonParser.scala", "JSON parser",
       "Read one UTF-8 JSON object or a top-level array of objects as Arrow records, preserving nested fields.",
       "JSON", b'[{"name":"sample","id":1},{"name":"next"}]', JSON_RECORDS)
define("json_string_parser", "json/JsonStringParser.scala", "JSON text source",
       "Parse a literal JSON object or array of objects into a records stream.",
       "JSON", None, [{"name": "sample", "id": 1}],
       jsonString=parameter('{"name":"sample","id":1}', "JSON object or array of objects supplied as a string."))
define("json_save", "json/JsonSave.scala", "JSON Lines writer",
       "Serialize records as UTF-8 JSON Lines. The result is a bytes stream and each line is one JSON object.",
       "JSON", JSON_RECORDS, b'{"name": "sample", "id": 1}\n{"name": "next", "id": null}\n', output="bytes")

XML_DATA = b"<sites><site><name>Alpha</name><url>a.example</url></site><site><name>Beta</name></site></sites>"
XML_RECORDS = [{"name": "Alpha", "url": "a.example"}, {"name": "Beta", "url": None}]
define("xml_parser", "xml/XmlParser.scala", "XML record parser",
       "Parse repeated XML elements into string columns from direct child tags.",
       "XML", XML_DATA, XML_RECORDS,
       rowTag=parameter("site", "Element name whose occurrences provide the output rows."))
define("xml_string_parser", "xml/XmlStringParser.scala", "XML text source",
       "Read selected direct child elements from repeated XML rows supplied as a literal parameter.",
       "XML", None, XML_RECORDS,
       XmlString=parameter(XML_DATA.decode(), "XML document supplied as a string."),
       label=parameter("sites,site", "Comma-separated element path beginning at the root."),
       schema=parameter("name,url", "Comma-separated child tags to emit as columns."))
define("xml_parser_columns", "xml/XmlParserColumns.scala", "XML column conversion",
       "Replace XML strings in selected record columns with JSON text, preserving other fields.",
       "XML", [{"data": "<node id=\"2\"><tag>A</tag><tag>B</tag></node>", "keep": 1}, {"data": None, "keep": 2}],
       [{"data": '{"node": {"@id": "2", "tag": ["A", "B"]}}', "keep": 1}, {"data": None, "keep": 2}],
       xmlColumns=parameter("data", "Comma-separated names of columns containing XML strings."))
define("xml_save", "xml/XmlSave.scala", "XML record writer",
       "Serialize scalar records as one XML document. ROWS wraps ROW elements; null fields are omitted.",
       "XML", XML_RECORDS, b"<ROWS><ROW><name>Alpha</name><url>a.example</url></ROW><ROW><name>Beta</name></ROW></ROWS>",
       output="bytes")

SCIENCE = "6f254537683a4af28c2b89ca5f5ad51fb71153dd"
NADC = "f9bb5542e253fddea75a338a8dd476270f86ce59"

define("evaluate_json_path", "json/EvaluateJsonPath.scala", "JSON field extraction",
       "Extract one field from each JSON object. Dot-separated paths traverse nested objects; missing fields return null.",
       "JSON", b'[{"site":{"name":"North"}},{"site":{}}]', [{"name": "North"}, {"name": None}],
       tag=parameter("site.name", "Field path with object keys separated by a dot."))
CATALOG["evaluate_json_path"]["commit"] = SCIENCE

define("flatten_xml_parser", "xml/FlattenXmlParser.scala", "Flatten XML child collection",
       "Flatten a selected XML parent and optionally emit one row per child of a nested collection.",
       "XML", b'<r><record><id>A</id><items><item><value>2</value></item></items></record></r>',
       [{"id": "A", "items_value": "2"}],
       tagPath=parameter("r,record", "Comma-separated path from the root to a single parent element."),
       openTag=parameter("items", "Name of the direct child containing repeated items. Use the empty string to skip expansion."),
       returnField=parameter("id", "Comma-separated parent fields to keep. Use the empty string to retain all scalar siblings."))
CATALOG["flatten_xml_parser"]["commit"] = SCIENCE

define("xml_parser_generate_new_field", "nsfc/XmlParserGenerateNewField.scala", "Extract XML into a new record field",
       "Add a string column containing text from a plain XML element path.",
       "XML", [{"document": "<root><value>A</value></root>", "id": 1}, {"document": None, "id": 2}],
       [{"document": "<root><value>A</value></root>", "id": 1, "value": "A"},
        {"document": None, "id": 2, "value": None}],
       decoderField=parameter("document", "Name of the column containing an XML document."),
       tagXPath=parameter("/root/value", "Slash-separated element path beginning at the root."),
       newField=parameter("value", "Name of the new string column. It must be absent from the input."))
CATALOG["xml_parser_generate_new_field"]["commit"] = NADC

define("html_parser", "unstructured/HtmlParser.scala", "HTML text extraction",
       "Extract visible UTF-8 text in document order. Each logical text block becomes one record.",
       "Documents", b'<html><head><title>Hidden</title></head><body><h1>Example</h1><p>A &amp; B</p></body></html>',
       [{"text": "Example"}, {"text": "A & B"}])
CATALOG["html_parser"]["extension"] = "html"


def office_fixture(filename, data):
    import io
    import zipfile

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as source:
        source.writestr(zipfile.ZipInfo(filename), data)
    return payload.getvalue()


define("docx_parser", "unstructured/DocxParser.scala", "DOCX paragraph extraction",
       "Extract nonempty text paragraphs from the main document part of a DOCX package, in document order.",
       "Documents", office_fixture("word/document.xml",
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body><w:p><w:r><w:t>One</w:t></w:r></w:p></w:body></w:document>'), [{"text": "One"}])
CATALOG["docx_parser"]["extension"] = "docx"

define("pptx_parser", "unstructured/PptxParser.scala", "PPTX slide text extraction",
       "Extract paragraph text from PPTX slide parts in numerical part order, with the one-based slide number.",
       "Documents", office_fixture("ppt/slides/slide1.xml",
           '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
           '<a:p><a:r><a:t>Slide</a:t></a:r></a:p></p:sld>'), [{"text": "Slide", "slide": 1}])
CATALOG["pptx_parser"]["extension"] = "pptx"


define("decompress_gzip", "hdfs/UnzipFilesOnHDFS.scala", "Decompress gzip",
       "Decode the gzip member stream and return bytes. A tar.gz input returns the decompressed TAR bytes.",
       "Archives", gzip.compress(b"example\n", mtime=0), b"example\n", output="bytes")
CATALOG["decompress_gzip"].update(commit=SCIENCE, extension="gz")

class ItemsFixture(dict):
    """Map a fixture's logical filenames to the bytes supplied by the item service."""


EDGES = [{"srcId": 1, "dstId": 2, "attr": 1}, {"srcId": 2, "dstId": 3, "attr": 1}]
VERTICES = [{"id": 1, "attr": 1}, {"id": 2, "attr": 1}, {"id": 3, "attr": 1}]
GRAPH_VIEWS = {"edges": "records", "vertex": "records"}
define("load_graph", "graphx/LoadGraph.scala", "Load a graph edge list",
       "Read whitespace-separated integer edges and output edge and distinct vertex records.",
       "Graphs", b"# Source and destination\n1 2\n2 3\n", {"edges": EDGES, "vertex": VERTICES}, output=GRAPH_VIEWS)
CATALOG["load_graph"].update(version="1.1", extension="txt", output_descriptions={
    "edges": "Directed edges with srcId, dstId and default attr 1.",
    "vertex": "Distinct vertex IDs in ascending order, with default attr 1.",
})

define("label_propagation", "graphx/LabelPropagation.scala", "Graph label propagation",
       "Run synchronous label propagation using both directions of each edge. The lowest label wins a tie.",
       "Graphs", {"edges": EDGES, "vertex": VERTICES},
       {"edges": EDGES, "vertex": [{"id": 1, "attr": 2}, {"id": 2, "attr": 1}, {"id": 3, "attr": 2}]},
       output=GRAPH_VIEWS, maxIter=parameter(1, "Number of label-propagation rounds.", minimum=1, maximum=50))
CATALOG["label_propagation"]["version"] = "1.1"
CATALOG["label_propagation"]["output_descriptions"] = {
    "edges": "Original edges with srcId, dstId and attr.",
    "vertex": "Output vertices with id and their propagated community label as attr.",
}

define("folder_csv_parser", "csv/FolderCsvParser.scala", "Parse a collection of CSV items",
       "Read CSV items from one folder. Skip a first row matching the configured schema and preserve field text.",
       "CSV", ItemsFixture({"one.csv": b"id,name\n1,Alpha\n", "two.csv": b"id,name\n2,Beta\n"}),
       [{"id": "1", "name": "Alpha"}, {"id": "2", "name": "Beta"}],
       schema=parameter("id,name", "Comma-separated output column names."),
       delimiter=parameter(",", "One-character CSV field delimiter.", minLength=1, maxLength=1))
CATALOG["folder_csv_parser"]["commit"] = SCIENCE

define("folder_json_parser", "json/FolderJsonParser.scala", "Parse a collection of JSON items",
       "Read JSON objects and arrays from one folder and concatenate by field name.",
       "JSON", ItemsFixture({"one.json": b'{"id":1,"name":"Alpha"}', "two.json": b'[{"id":2,"name":"Beta"}]'}),
       [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"}],
       tag=parameter("id,name", "Comma-separated fields to select. Use the empty string for all fields."))
CATALOG["folder_json_parser"]["commit"] = SCIENCE

define("multi_folder_json_parser", "json/MultiFolderJsonParser.scala", "Combine JSON across two folders",
       "Read JSON documents from two independently connected item collections and combine records by field name.",
       "JSON", {"left": ItemsFixture({"one.json": b'{"id":1}'}), "right": ItemsFixture({"two.json": b'{"id":2}'})},
       [{"id": 1}, {"id": 2}], tag=parameter("", "Comma-separated fields to select. Use the empty string for all fields."))
CATALOG["multi_folder_json_parser"]["commit"] = SCIENCE

define("xml_parser_folder", "xml/XmlParserFolder.scala", "Parse a collection of XML items",
       "Read repeated XML elements from multiple documents and merge their direct text children by field name.",
       "XML", ItemsFixture({"one.xml": b"<r><row><id>1</id></row></r>", "two.xml": b"<r><row><id>2</id></row></r>"}),
       [{"id": "1"}, {"id": "2"}], rowTag=parameter("row", "Repeated element carrying one result row."))

define("excel_write_multiple_sheets", "excel/ExcelWriteMultipleSheets.scala", "Write a multi-sheet Excel workbook",
       "Write one worksheet for each of the left and right record inputs, and return one XLSX stream.",
       "Excel", {"left": [{"city": "Xi'an"}], "right": [{"station": "Lijiang"}]},
       [["city", "Xi'an"], ["station", "Lijiang"]], output="bytes",
       header=parameter("yes", "Set yes to write input field names in the first row of each worksheet.", enum=["yes", "no"]))
CATALOG["excel_write_multiple_sheets"]["wheel_lock"] = "excel-dependencies.json"

define("card_code_clean", "nsfc/clean/CardCodeClean.scala", "Clean identity codes by document type",
       "Normalize the configured identity column for document type 1. Preserve all other document numbers.",
       "Data cleaning", [{"type": "1", "code": " invalid "}, {"type": "3", "code": "PASSPORT-TEST"}],
       [{"type": "1", "code": None}, {"type": "3", "code": "PASSPORT-TEST"}],
       cardCodeField=parameter("code", "Existing string column containing the document code."),
       cardTypeField=parameter("type", "Column indicating document type. 1 selects a Chinese identity number."))
CATALOG["card_code_clean"].update(commit=NADC, supporting_source=["util/CleanUtil.scala"])


_hash = hashlib.sha256(json.dumps(["3", "PASSPORT-TEST"]).encode()).hexdigest()
define("person_id_expansion", "nsfc/distinct/PersonIdExpansion.scala", "Expand typed document columns",
       "Split a document type and number pair into the corresponding identity field and append deterministic source identifiers.",
       "Data cleaning", [{"id_type": "3", "code": "PASSPORT-TEST", "label": "example"}],
       [{"label": "example", "0": None, "identity_card": None, "military_id": None, "passport": "PASSPORT-TEST",
         "4": None, "home_return_permit": None, "mainland_travel_permit_for_taiwan_residents": None,
         "source": "fixture", "id_hash": _hash, "uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, "fixture:" + _hash))}],
       expandIDField=parameter("code", "Field containing the document number."),
       expandIDType=parameter("id_type", "Field holding the document type code, from 0 through 6."),
       sourceLabel=parameter("fixture", "Origin label used for the source column and deterministic UUID."))
CATALOG["person_id_expansion"].update(commit=NADC, supporting_source=["util/NSFCUtil.scala"])

define("select_files_by_name", "hdfs/SelectFilesByName.scala", "Select filenames by pattern",
       "Filter input path records on a case-sensitive filename glob and emit their original paths.",
       "Files", [{"path": "/input/a.csv"}, {"path": "/input/b.json"}], [{"path": "/input/a.csv"}],
       selectionConditions=parameter("*.csv", "A glob matched against the final path segment.", maxLength=256),
       pathColumn=parameter("path", "Column containing logical paths."))

define("regex_text_process", "file/RegexTextProcess.scala", "Replace regular-expression matches",
       "Append a text column with all matches of an RE2 regular expression replaced.",
       "Text", [{"value": "site-01"}, {"value": None}], [{"value": "site-01", "value_new": "station-01"},
                                                        {"value": None, "value_new": None}],
       columnName=parameter("value", "String column to transform. Output uses its name followed by _new."),
       regex=parameter("^site-", "A RE2 pattern. Matching is case-sensitive.", maxLength=1024),
       replaceStr=parameter("station-", "Replacement string. Use a backslash followed by the group number to expand a capture.",
                            maxLength=2048))


def make_pdf():
    text = b"BT /F1 10 Tf 20 40 Td (Sample) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
               b"<< /Length " + str(len(text)).encode() + b" >>\nstream\n" + text + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    data = bytearray(b"%PDF-1.4\n")
    positions = []
    for index, obj in enumerate(objects, start=1):
        positions.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for index in positions:
        data.extend(f"{index:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


define("pdf_parser", "unstructured/PdfParser.scala", "Read PDF page text",
       "Extract native text from ordinary unencrypted PDF pages. Each record contains a page number and its text layer.",
       "Documents", make_pdf(), [{"page": 1, "text": "Sample"}])
CATALOG["pdf_parser"].update(extension="pdf", wheel_lock="portable/pdf-dependencies.json")

RELEASE_15 = "db177aa6d9b84d91078caa9a591574b1fe3cf20c"
FLINK = "6adc7ef5c9d7a4a636e4730ebcc1fa7e88397abe"

define("data_sort", "common/DataSort.scala", "Sort records",
       "Globally sort a bounded input on one or more fields. Ascending order places nulls first, and descending places them last.",
       "Data processing", [{"sensor": "B", "value": 1}, {"sensor": "A", "value": 2}, {"sensor": "A", "value": None}],
       [{"sensor": "A", "value": None}, {"sensor": "A", "value": 2}, {"sensor": "B", "value": 1}],
       sortField=parameter("sensor,value", "Comma-separated column names in sort precedence order."),
       sortOrder=parameter("asc", "Direction shared by all sort columns.", enum=["asc", "desc"]))
CATALOG["data_sort"]["commit"] = RELEASE_15


define("field_type_conversion", "common/FieldTypeConversion.scala", "Convert numeric field types",
       "Cast selected fields to double precision, 32-bit integer or fixed-precision decimal. Preserve other columns.",
       "Data conversion", [{"measurement": "21.5", "count": "2", "price": "12.25", "station": "A"}],
       [{"measurement": 21.5, "count": 2, "price": Decimal("12.25"), "station": "A"}],
       doubleTypeField=parameter("measurement", "Comma-separated names to cast to double, or empty to skip."),
       intTypeField=parameter("count", "Comma-separated names to cast to a 32-bit integer, or empty to skip."),
       decimalTypeField=parameter("price", "Comma-separated names to cast to fixed-precision decimal, or empty to skip."),
       decimalTypePrecision=parameter("DECIMAL(12, 2)", "Decimal precision and scale with precision from 1 to 38."))
CATALOG["field_type_conversion"]["commit"] = RELEASE_15

define("all_fields_clean_neo4j", "neo4j/AllFieldsCleanNeo4j.scala", "Clean quote characters in graph fields",
       "Convert scalar fields to text and remove double quotation marks. Preserve nulls.",
       "Graphs", [{"node": '"Example"', "code": 3}, {"node": None, "code": 7}],
       [{"node": "Example", "code": "3"}, {"node": None, "code": "7"}])
CATALOG["all_fields_clean_neo4j"]["commit"] = NADC

define("average_temperature", "stream/AverageTemperature.scala", "Average sensor temperature by second",
       "Convert Fahrenheit readings to Celsius and compute one mean per sensor and one-second event-time window.",
       "Statistics", [{"id": "a", "timestamp": 1100, "temperature": 32.0},
                      {"id": "a", "timestamp": 1600, "temperature": 50.0},
                      {"id": "a", "timestamp": 2000, "temperature": 68.0}],
       [{"id": "a", "timestamp": 2000, "temperature": 5.0},
        {"id": "a", "timestamp": 3000, "temperature": 20.0}])
CATALOG["average_temperature"].update(commit=FLINK, supporting_source=["util/SensorReading.scala"])

define("complement_by_memcache", "memcached/ComplementByMemcache.scala", "Enrich records from a lookup stream",
       "Replace selected columns on a lookup key hit. Rows without a matching key keep their original values.",
       "Data processing", {"lookup": [{"code": "A", "label": "Air"}],
                           "source": [{"code": "A", "label": "old"}, {"code": "B", "label": "keep"}]},
       [{"code": "A", "label": "Air"}, {"code": "B", "label": "keep"}],
       keyFile=parameter("code", "Key column shared by the source and lookup streams."),
       replaceField=parameter("label", "Comma-separated columns to copy from the lookup stream."))
CATALOG["complement_by_memcache"]["commit"] = SCIENCE


_FIXTURES = Path(__file__).resolve().parent / "fixtures"
define("excel_parser", "excel/ExcelParser.scala", "Combine first sheets from Excel workbooks",
       "Read the first sheet of each XLS or XLSX Item. Normalize first-row headers and merge string columns by name.",
       "Excel", ItemsFixture({name: (_FIXTURES / name).read_bytes() for name in ("source.xls", "source.xlsx")}),
       [{"station_id": "A", "value": "7"}, {"station_id": "B", "value": "8"}])
CATALOG["excel_parser"].update(commit=SCIENCE, supporting_source=["util/ExcelToJson.java"],
                               wheel_lock="portable/excel-items-dependencies.json")

define("excel_write_sort", "excel/ExcelWriteSort.scala", "Sort records and export Excel",
       "Sort records on the selected columns and emit an XLSX byte stream with data written at the requested cell.",
       "Excel", [{"sensor": "B", "value": 1}, {"sensor": "A", "value": 2}],
       [["sensor", "value", "A", "B"]], output="bytes",
       sortField=parameter("sensor", "Comma-separated sort columns, in priority order."),
       sortOrder=parameter("asc", "Sort direction.", enum=["asc", "desc"]),
       header=({"type": "boolean", "description": "Write field names above the data."}, True),
       dataAddress=parameter("Readings!A1", "Worksheet and starting cell."))
CATALOG["excel_write_sort"].update(commit=RELEASE_15, wheel_lock="excel-dependencies.json")

_RDF = b"""<urn:example:A> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <urn:example:Station> .
<urn:example:A> <urn:example:name> "Alpha"@en .
<urn:example:A> <urn:example:linkedTo> <urn:example:B> .
"""
define("rdf_to_df", "rdf/RdfToDF.scala", "Convert RDF triples into entity and relationship records",
       "Parse RDF triples with explicit syntax. Output entity labels and literal properties, plus linked resources.",
       "Graphs", _RDF,
       {"entityOut": [{"id": "urn:example:A", "labels": ["urn:example:Station"],
                       "properties": [{"predicate": "urn:example:name", "value": "Alpha",
                                       "language": "en", "datatype": None}]},
                      {"id": "urn:example:B", "labels": [], "properties": []}],
        "relationshipOut": [{"source": "urn:example:A", "predicate": "urn:example:linkedTo",
                             "target": "urn:example:B"}]},
       output={"entityOut": "records", "relationshipOut": "records"},
       syntax=parameter("nt", "Input RDF syntax: nt for N-Triples or turtle for Turtle.", enum=["nt", "turtle"]))
CATALOG["rdf_to_df"].update(extension="nt", wheel_lock="portable/rdf-dependencies.json",
                           output_descriptions={"entityOut": "Resource IDs with RDF types and literal properties.",
                                                "relationshipOut": "Source, predicate and target identifiers for resource links."})

define("word_spliter", "nlp/WordSpliter.scala", "Segment Chinese text into search tokens",
       "Remove whitespace and punctuation, then emit Jieba search-mode tokens in input order.",
       "Text", "中国，科学。".encode(), [{"words": "中国"}, {"words": "科学"}])
CATALOG["word_spliter"]["extension"] = "txt"

define("convert_schema_type", "common/ConvertSchemaType.scala", "Convert record schema to string or integer",
       "Convert all input fields to text or cast selected fields to string and 32-bit integer.",
       "Data conversion", [{"amount": "12", "active": True}, {"amount": None, "active": False}],
       [{"amount": 12, "active": "true"}, {"amount": None, "active": "false"}],
       all=parameter(False, "Convert every field to text when enabled."),
       stringType=parameter("active", "Comma-separated fields to convert to text, or empty to skip."),
       integerType=parameter("amount", "Comma-separated fields to convert to integers, or empty to skip."))
CATALOG["convert_schema_type"]["commit"] = "3b751243e8803ccb175b369a090f911ea1ecd474"


MEDLINE_CITATION = (
    '<MedlineCitation><PMID>00123</PMID>'
    '<DateCompleted><Year>2025</Year><Month>02</Month><Day>03</Day></DateCompleted>'
    '<Article><ArticleTitle>A <i>dataset</i> paper</ArticleTitle><Journal>'
    '<JournalIssue><PubDate><Year>2024</Year><Month>Oct</Month><Day>06</Day></PubDate></JournalIssue>'
    '</Journal></Article></MedlineCitation>'
)
BIOPROJECT_PACKAGE = (
    '<Package><Project><Project><ProjectID><ArchiveID accession="PRJNA1" /></ProjectID>'
    '<ProjectDescr><Title>River survey</Title><Description>Example public metadata</Description>'
    '<ProjectReleaseDate>2025-04-08T09:00:00Z</ProjectReleaseDate></ProjectDescr>'
    '</Project></Project></Package>'
)
BIOSAMPLE_RECORD = (
    '<BioSample accession="SAMN1" submission_date="2025-04-08T09:00:00Z">'
    '<Description><Title>River sample</Title></Description>'
    '<Attributes><Attribute attribute_name="station">A1</Attribute>'
    '<Attribute attribute_name="replicate">2</Attribute></Attributes></BioSample>'
)

define("medline_data", "microorganism/MedlineData.scala", "Parse MEDLINE citations",
       "Convert PubMed export XML into citation records with PMID, title, normalized dates and the nested citation XML. Input is one document up to 8 MiB.",
       "XML", ('<?xml version="1.0"?>\n<!DOCTYPE PubmedArticleSet SYSTEM "pubmed.dtd">\n'
               '<PubmedArticleSet><PubmedArticle>' + MEDLINE_CITATION +
               '</PubmedArticle></PubmedArticleSet>').encode(),
       [{"pmid": "00123", "title": "A dataset paper", "created_date": None,
         "completed_date": "2025-02-03", "revised_date": None, "publication_year": 2024,
         "publication_date": "2024-10-06", "article_date": None, "source_xml": MEDLINE_CITATION}])
define("bio_project_data", "microorganism/BioProjetData.scala", "Parse BioProject project metadata",
       "Convert BioProject PackageSet XML into one record per project package with accession, title, description, release date and nested XML. Input is one document up to 8 MiB.",
       "XML", ("<PackageSet>" + BIOPROJECT_PACKAGE + "</PackageSet>").encode(),
       [{"accession": "PRJNA1", "title": "River survey", "description": "Example public metadata",
         "release_date": "2025-04-08", "source_xml": BIOPROJECT_PACKAGE}])
define("bio_sample", "microorganism/BioSample.scala", "Parse BioSample sample metadata",
       "Convert BioSampleSet XML into one record per sample with accession, title, submission and publication dates, and nested XML. Input is one document up to 8 MiB.",
       "XML", ("<BioSampleSet>" + BIOSAMPLE_RECORD + "</BioSampleSet>").encode(),
       [{"accession": "SAMN1", "title": "River sample", "submission_date": "2025-04-08",
         "publication_date": None, "source_xml": BIOSAMPLE_RECORD}])
define("go_data", "microorganism/GoData.scala", "Parse Gene Ontology OBO stanzas",
       "Parse a UTF-8 OBO document up to 8 MiB. Return one record per stanza with its type, identifier and a JSON object retaining each tag's ordered values.",
       "Scientific metadata",
       b"format-version: 1.2\n\n[Term]\nid: GO:0000001\nname: Sample term\nnamespace: biological_process\n"
       b"synonym: first\nsynonym: second",
       [{"stanza_name": "Term", "id": "GO:0000001", "name": "Sample term", "namespace": "biological_process",
         "fields_json": '{"id":["GO:0000001"],"name":["Sample term"],"namespace":["biological_process"],'
                        '"synonym":["first","second"]}'}])
for name in ("medline_data", "bio_project_data", "bio_sample", "go_data"):
    CATALOG[name].update(commit=SCIENCE, extension="obo" if name == "go_data" else "xml")


define("gene", "microorganism/Gene.scala", "Read NCBI gene_info metadata",
       "Convert up to 8 MiB of tab-delimited gene_info metadata to records with integer identifiers and ISO dates. "
       "Supports legacy 15-field rows and the 16-field export with Feature_type. Missing values become null.",
       "Scientific metadata", b"#tax_id\tGeneID\tSymbol\n3702\t4\tEXAMPLE\t-\tEX\t-\t1\t-\tExample gene\tprotein-coding"
       b"\t-\t-\t-\t-\t20250104\t-\n",
       [{"tax_id": 3702, "gene_id": 4, "symbol": "EXAMPLE", "locus_tag": None, "synonyms": "EX", "dbxrefs": None,
         "chromosome": "1", "map_location": None, "description": "Example gene", "type_of_gene": "protein-coding",
         "symbol_from_nomenclature_authority": None, "full_name_from_nomenclature_authority": None,
         "nomenclature_status": None, "other_designations": None, "modification_date": "2025-01-04", "feature_type": None}])
CATALOG["gene"].update(commit=SCIENCE, extension="tsv")

define("ensembl", "microorganism/Ensembl.scala", "Read Ensembl GFF3 annotations",
       "Convert up to 8 MiB of GFF3 annotations to records. Preserve coordinates, strand, phase and repeated multivalue "
       "attributes. An optional embedded FASTA section is outside the annotation records.",
       "Scientific metadata", b"##gff-version 3\nchr1\tannotation\tgene\t10\t19\t.\t+\t.\tID=g1;Name=A%2CB;Alias=X,Y\n"
       b"##FASTA\n>chr1\n",
       [{"reference_sequence": "chr1", "source": "annotation", "type": "gene", "start_position": 10, "end_position": 19,
         "score": None, "strand": "+", "phase": None, "attributes_json": '{"ID":["g1"],"Name":["A,B"],"Alias":["X","Y"]}'}])
CATALOG["ensembl"].update(commit=SCIENCE, extension="gff3", supporting_source=["microorganism/util/ParserGff3Data.scala"])

INTERPRO_ENTRY = '<interpro id="IPR000001" type="Family"><name>Example family</name><abstract>Known <i>features</i>.</abstract></interpro>'
define("interpro_data", "microorganism/InterproData.scala", "Read InterPro entry metadata",
       "Read one InterPro XML export up to 8 MiB. Return identifier, type, name, abstract text and the complete nested entry XML.",
       "Scientific metadata", ('<!DOCTYPE interprodb SYSTEM "interpro.dtd"><interprodb><release />' + INTERPRO_ENTRY +
                               '</interprodb>').encode(),
       [{"id": "IPR000001", "type": "Family", "name": "Example family", "abstract": "Known features.",
         "source_xml": INTERPRO_ENTRY}])
CATALOG["interpro_data"].update(commit=SCIENCE, extension="xml")

define("pathway", "microorganism/Pathway.scala", "Read KEGG PATHWAY flat files",
       "Read up to 8 MiB of UTF-8 KEGG PATHWAY entries. Return the identifier, name, description and a JSON object "
       "preserving all section values and continuation lines.",
       "Scientific metadata", b"ENTRY       map00001       Pathway\nNAME        Example map\n"
       b"DESCRIPTION Example description\nCLASS       First\n            Second\n///\n",
       [{"entry": "map00001", "name": "Example map", "description": "Example description",
         "fields_json": '{"ENTRY":["map00001       Pathway"],"NAME":["Example map"],'
                        '"DESCRIPTION":["Example description"],"CLASS":["First","Second"]}'}])
CATALOG["pathway"].update(commit=SCIENCE, extension="txt",
                          supporting_source=["microorganism/util/KeggPathway.java", "microorganism/util/ReadSection.java"])

define("dataframe_row_parser", "script/DataFrameRowParser.scala", "Parse comma-delimited record fields",
       "Split the first string field of each record on literal commas, trim whitespace and assign values to the "
       "declared string columns. Input rows must match the declared width.",
       "Data conversion", [{"line": " north, 12 ", "ignored": 1}, {"line": "south,", "ignored": 2}],
       [{"station": "north", "count": "12"}, {"station": "south", "count": ""}],
       schema=parameter("station|count", "Delimited list of unique output column names.", minLength=1),
       separator=parameter("|", "Literal separator used in the schema parameter.", minLength=1, maxLength=1))
CATALOG["dataframe_row_parser"]["commit"] = "bbb4887c8d221318f9dd44263481c3b1bcde4299"


def taxdump(*fields):
    return ("\t|\t".join(fields) + "\t|\n").encode()


define("taxonomy_data", "microorganism/TaxonomyData.scala", "Join NCBI taxonomy dump tables",
       "Join nodes to names, divisions and genetic-code names by their identifiers. Preserve every matching name "
       "and its category in a nested list. Each of the four inputs supports up to 8 MiB of dump data.",
       "Scientific metadata", {
           "nodes": taxdump("1", "1", "no rank", "", "0", "0", "1", "0", "0"),
           "names": taxdump("1", "root", "", "scientific name") + taxdump("1", "ancestor", "root synonym", "synonym"),
           "division": taxdump("0", "UNA", "Unassigned", ""),
           "gencode": taxdump("1", "SGC0", "Standard", "", ""),
       }, [{"tax_id": 1, "parent_tax_id": 1, "rank": "no rank", "embl_code": None, "division_id": 0,
            "genetic_code_id": 1, "mitochondrial_genetic_code_id": 0,
            "names": [{"name": "root", "unique_name": None, "class": "scientific name"},
                      {"name": "ancestor", "unique_name": "root synonym", "class": "synonym"}],
            "division_name": "Unassigned", "division_code": "UNA", "genetic_code_name": "Standard"}])
CATALOG["taxonomy_data"].update(commit=SCIENCE, extension="dmp")

PDB_HEADER = f"{'EXAMPLE CLASS':<40}04-JAN-25   1ABC"
define("pdb_data", "microorganism/PDBData.scala", "Read PDB entry header metadata",
       "Parse one legacy fixed-width PDB file up to 8 MiB. Return the entry identity, classification, deposition "
       "date, title, techniques, and grouped preamble and annotation records. Coordinate rows stay in the source Item.",
       "Scientific metadata", f"HEADER    {PDB_HEADER}\nTITLE     EXAMPLE STRUCTURE\nEXPDTA    X-RAY DIFFRACTION\nEND\n".encode(),
       [{"id": "1ABC", "classification": "EXAMPLE CLASS", "deposition_date": "2025-01-04", "title": "EXAMPLE STRUCTURE",
         "techniques": ["X-RAY DIFFRACTION"], "header_records_json": json.dumps({
             "HEADER": ["    " + PDB_HEADER], "TITLE": ["    EXAMPLE STRUCTURE"], "EXPDTA": ["    X-RAY DIFFRACTION"]
         }, separators=(",", ":"))}])
CATALOG["pdb_data"].update(commit=SCIENCE, extension="pdb", supporting_source=["microorganism/util/PDB.java"])

STOCKHOLM = "# STOCKHOLM 1.0\n#=GF ID Example\n#=GF AC PF00001.1\n#=GF DE Example family\n#=GF CC First\n#=GF CC Second\n//\n"
define("pfam_data", "microorganism/PfamData.scala", "Read Pfam Stockholm alignment metadata",
       "Read up to 8 MiB of Pfam Stockholm 1.0 data. Return one record per alignment with its accession, "
       "name, definition, ordered global annotations and the full alignment text.",
       "Scientific metadata", STOCKHOLM.encode(),
       [{"accession": "PF00001.1", "identification": "Example", "definition": "Example family",
         "annotations_json": '{"ID":["Example"],"AC":["PF00001.1"],"DE":["Example family"],"CC":["First","Second"]}',
         "stockholm": STOCKHOLM}])
CATALOG["pfam_data"].update(commit=SCIENCE, extension="sto", supporting_source=["microorganism/util/Pfam.java"])

GENBANK = """LOCUS       DEMO0001                   4 bp    DNA     linear   PLN 04-JAN-2025
DEFINITION  Example flat-file entry.
ACCESSION   DEMO0001
VERSION     DEMO0001.1
SOURCE      Arabidopsis thaliana
  ORGANISM  Arabidopsis thaliana
            Eukaryota; Viridiplantae.
FEATURES             Location/Qualifiers
     source          1..4
                     /organism="Arabidopsis thaliana"
ORIGIN
        1 acgt
//
"""
EMBL = """ID   DEMO0001; SV 1; linear; genomic DNA; STD; PLN; 4 BP.
XX
AC   DEMO0001;
XX
DE   Example flat-file entry
XX
OS   Arabidopsis thaliana
OC   Eukaryota; Viridiplantae.
XX
FH   Key             Location/Qualifiers
FH
FT   source          1..4
FT                   /organism="Arabidopsis thaliana"
XX
SQ   Sequence 4 BP; 1 A; 1 C; 1 G; 1 T; 0 other;
     acgt                                                                      4
//
"""
SWISSPROT = """ID   SAMPLE_ARATH             Reviewed;           4 AA.
AC   P00001;
DT   04-JAN-2025, integrated into UniProtKB/Swiss-Prot.
DT   04-JAN-2025, sequence version 1.
DT   04-JAN-2025, entry version 1.
DE   RecName: Full=Example entry;
OS   Arabidopsis thaliana.
OC   Eukaryota; Viridiplantae.
OX   NCBI_TaxID=3702;
PE   5: Uncertain;
SQ   SEQUENCE   4 AA;  0 MW;  0000000000000000 CRC64;
     ACDE
//
"""

SEQUENCE_SOURCE = "Read up to 8 MiB of {format} flat-file records. Return the entry identity, accessions, " \
                  "description, organism, available sequence, structured feature annotations and the original entry."
EXAMPLE_FEATURES = [{"type": "source", "location": "[0:4](+)", "qualifiers_json": '{"organism":["Arabidopsis thaliana"]}'}]
for name, source, format_name, extension, fixture, identifier, entry_name, description, organism, sequence, features in [
    ("embl_data", "EmblData", "EMBL", "embl", EMBL, "DEMO0001.1", "DEMO0001", "Example flat-file entry",
     "Arabidopsis thaliana", "ACGT", EXAMPLE_FEATURES),
    ("genbank_data", "GenBankData", "GenBank", "gb", GENBANK, "DEMO0001.1", "DEMO0001", "Example flat-file entry",
     "Arabidopsis thaliana", "ACGT", EXAMPLE_FEATURES),
    ("swissprot_data", "SwissprotData", "UniProtKB/Swiss-Prot", "dat", SWISSPROT, "P00001", "SAMPLE_ARATH",
     "RecName: Full=Example entry;", "Arabidopsis thaliana", "ACDE", []),
]:
    define(name, f"microorganism/{source}.scala", f"Read {format_name} flat files", SEQUENCE_SOURCE.format(format=format_name),
           "Scientific metadata", fixture.encode(), [{"id": identifier, "name": entry_name, "description": description,
                                                       "organism": organism, "accessions": [identifier.split(".")[0]],
                                                       "sequence_length": len(sequence), "sequence": sequence,
                                                       "features": features, "source_flatfile": fixture}])
    CATALOG[name].update(commit=SCIENCE, extension=extension, runtime="piflow-sequence",
                         supporting_source=["microorganism/util/Process.java"])
