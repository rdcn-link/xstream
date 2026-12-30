"""Arrow stream adapters for portable PiFlow components."""

import bisect
from itertools import islice
import json
import math
import re
import statistics
from xml.etree import ElementTree

import pyarrow as pa
import pyarrow.compute as pc
import piflow_documents as documents
import piflow_collections as collections
import piflow_tabular as tabular
import piflow_rdf as rdf
import piflow_reference_data as reference_data
import piflow_workbooks as workbooks
from xstream_operator import descriptor, preview_process, records_schema, result, run_operator

MAX_INPUT = 8 * 1024 * 1024
HALF_WIDTH = str.maketrans({**{c: c - 65248 for c in range(0xff01, 0xff5f)}, 0x3000: 32})
PROVINCES = dict(zip(
    "beijing tianjin shanghai chongqing anhui fujian gansu guangdong guizhou hainan hebei heilongjiang "
    "henan hubei hunan jiangsu jiangxi jilin liaoning qinghai shaanxi shanxi shandong sichuan yunnan "
    "zhejiang inner-mongolia ningxia guangxi xinjiang tibet".split(),
    "北京 天津 上海 重庆 安徽 福建 甘肃 广东 贵州 海南 河北 黑龙江 河南 湖北 湖南 江苏 江西 吉林 辽宁 "
    "青海 陕西 山西 山东 四川 云南 浙江 内蒙古自治区 宁夏回族自治区 广西壮族自治区 新疆维吾尔自治区 西藏自治区".split(),
))
CLEANERS = {"email_clean", "phone_number_clean", "identity_number_clean", "province_clean", "title_clean"}
SCALERS = {"max_min_normalization", "scope_normalization", "z_score", "discretization"}


def clean(value, operation):
    if value is None:
        return "" if operation == "province_clean" else None
    if not isinstance(value, str):
        raise ValueError("cleaning columns must contain strings")
    value = value.translate(HALF_WIDTH)
    if operation == "title_clean":
        return value
    if operation == "email_clean":
        value = value.lower()
        return value if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z0-9-]+", value) else ""
    if operation == "phone_number_clean":
        value = re.sub("[^0-9]", "", value)
        return value if re.fullmatch(r"1[34578][0-9]{9}", value) else None
    if operation == "identity_number_clean":
        value = re.sub("[^0-9X]", "", value.upper()).lstrip("0")
        if re.fullmatch("[0-9]{15}", value):
            return value
        if re.fullmatch("[0-9]{17}[0-9X]", value):
            weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
            checksum = sum(int(digit) * weight for digit, weight in zip(value, weights))
            if value[-1] == "10X98765432"[checksum % 11]:
                return value
        return None
    normalized = value.strip().casefold().replace(" ", "-")
    for pinyin, name in PROVINCES.items():
        if normalized in {pinyin, name.casefold(), name + "省", name + "市"}:
            return name
        if name.endswith("自治区") and normalized in {"内蒙古", "宁夏", "广西", "新疆", "西藏"} and name.startswith(normalized):
            return name
    return value


def names(text, separator=","):
    values = [value.strip() for value in text.split(separator)]
    if not all(values) or len(values) != len(set(values)):
        raise ValueError("column names must be unique and nonempty")
    return values


def field_indices(schema, columns):
    indices = [schema.get_field_index(name) for name in columns]
    if -1 in indices:
        raise ValueError("input includes an unknown or ambiguous column")
    return indices


def scale_columns(operation, params):
    if operation == "z_score":
        ins, outs = names(params["inputCols"]), names(params["outputCols"])
        if len(ins) != len(outs):
            raise ValueError("inputCols and outputCols must contain the same number of names")
        return list(zip(ins, outs))
    return [(params["inputCol"], params["outputCol"])]


def scale(values, operation, params):
    available = [float(value) for value in values if value is not None]
    if not all(map(math.isfinite, available)):
        raise ValueError("scaling requires finite numeric input")
    if not available:
        return values
    if operation == "discretization":
        count = params["numBins"]
        if not 2 <= count <= 1000:
            raise ValueError("numBins must be from 2 to 1000")
        if params["method"] == "EqualWidth":
            if any(value < 0 or value > count for value in available):
                raise ValueError("EqualWidth accepts values from zero through numBins")
            apply = lambda value: min(int(value), count - 1)
        elif params["method"] == "EqualFrequency":
            ordered = sorted(available)
            cuts = sorted({ordered[min(len(ordered) - 1, math.ceil(len(ordered) * i / count) - 1)]
                           for i in range(1, count)} - {ordered[0], ordered[-1]})
            apply = lambda value: bisect.bisect_right(cuts, value)
        else:
            raise ValueError("method must be EqualWidth or EqualFrequency")
    else:
        if operation == "z_score":
            origin = statistics.mean(available)
            spread = statistics.stdev(available) if len(available) > 1 else 0
        else:
            origin = min(available)
            spread = max(available) - origin
        low, high = params["range"] if operation == "scope_normalization" else (0, 1)
        if not math.isfinite(low) or not math.isfinite(high) or low >= high:
            raise ValueError("range must have two increasing finite bounds")
        apply = lambda value: (value - origin) / spread * (high - low) + low if spread else None
    return [None if value is None else apply(value) for value in values]


def replace_column(table, name, values):
    index = table.schema.get_field_index(name)
    return table.append_column(name, values) if index < 0 else table.set_column(index, name, values)


def collect(chunks):
    data = bytearray()
    for chunk in chunks:
        data.extend(chunk)
        if len(data) > MAX_INPUT:
            raise ValueError("input exceeds 8 MiB")
    return bytes(data)


def collect_records(port, schema):
    batches, size, rows = [], 0, 0
    for batch in port.records():
        size += batch.nbytes
        rows += batch.num_rows
        if size > MAX_INPUT or rows > 100_000:
            raise ValueError("batch operation accepts at most 8 MiB and 100,000 records")
        batches.append(batch)
    return pa.Table.from_batches(batches, schema=schema)


def json_rows(data):
    def invalid_number(value):
        raise ValueError("non-finite JSON number: " + value)

    root = json.loads(data, parse_constant=invalid_number)
    rows = root if isinstance(root, list) else [root]
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("JSON input must be an object or an array of objects")
    # Arrow's Python row inference reads its columns from the first row.
    columns = dict.fromkeys(key for row in rows for key in row)
    return pa.table({column: [row.get(column) for row in rows] for column in columns})


class XmlBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("XML document types are unsupported")


def xml_root(data):
    if len(data) > MAX_INPUT:
        raise ValueError("XML exceeds 8 MiB")
    return ElementTree.fromstring(data, parser=ElementTree.XMLParser(target=XmlBuilder()))


def xml_rows(root, operation, params):
    if operation == "xml_parser":
        selected = list(root.iter(params["rowTag"]))
        columns = list(dict.fromkeys(child.tag for row in selected for child in row))
    else:
        tags = names(params["label"])
        if root.tag != tags[0] or len(tags) < 2:
            raise ValueError("label must start with the root and name a repeated child tag")
        selected = root.findall("/".join(tags[1:]))
        columns = names(params["schema"])
    return pa.table({column: pa.array([row.findtext(column) or None for row in selected], type=pa.string())
                     for column in columns})


def xml_model(node, depth=0):
    if depth >= 32:
        raise ValueError("XML nesting exceeds 32 levels")
    if not node.attrib and not len(node):
        return node.text
    model = {"@" + name: value for name, value in node.attrib.items()}
    if node.text and node.text.strip():
        model["#text"] = node.text
    groups = {}
    for child in node:
        groups.setdefault(child.tag, []).append(xml_model(child, depth + 1))
    model.update({key: values[0] if len(values) == 1 else values for key, values in groups.items()})
    return model


def parse_xml_column(value):
    if value is None:
        return None
    root = xml_root(value)
    return json.dumps({root.tag: xml_model(root)}, ensure_ascii=False)


def put_xml_row(root, row):
    target = ElementTree.SubElement(root, "ROW")
    for name, value in row.items():
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*", name):
            raise ValueError("record column is not an XML name: " + name)
        if isinstance(value, (list, dict)):
            raise ValueError("XML serialization accepts scalar columns")
        if value is not None:
            ElementTree.SubElement(target, name).text = str(value)


def emit(ctx, table, port="result"):
    out = ctx.records_output(port, table.schema)
    for batch in table.to_batches(max_chunksize=1024):
        out.write(batch)


def emit_tables(ctx, tables):
    outputs = {name: ctx.records_output(name, table.schema) for name, table in tables.items()}
    for name, table in tables.items():
        for batch in table.to_batches(max_chunksize=1024):
            outputs[name].write(batch)


def emit_graph(ctx, edges, vertices):
    emit_tables(ctx, {
        "edges": pa.Table.from_pylist(edges, schema=collections.EDGE_SCHEMA),
        "vertex": pa.Table.from_pylist(vertices, schema=collections.VERTEX_SCHEMA),
    })


def inferred_schema(operation, schema, params):
    if operation in reference_data.SCHEMAS:
        return reference_data.SCHEMAS[operation]
    if operation == "taxonomy_data":
        return reference_data.TAXONOMY_SCHEMA
    if operation == "dataframe_row_parser":
        if schema is not None and (not len(schema) or not pa.types.is_string(schema.field(0).type)):
            raise ValueError("the first input field must be a string")
        return reference_data.string_schema(*names(params["schema"], params["separator"]))
    if operation == "word_spliter":
        return pa.schema([("words", pa.string())])
    if operation == "average_temperature":
        return tabular.SENSOR_SCHEMA
    if operation in {"data_sort", "complement_by_memcache"}:
        return schema
    if operation == "field_type_conversion" and schema is not None:
        return tabular.numeric_schema(schema, params, names)
    if operation == "convert_schema_type" and schema is not None:
        return tabular.convert_schema_type(schema, params, names)
    if operation == "all_fields_clean_neo4j" and schema is not None:
        return tabular.string_schema(schema)
    if operation == "person_id_expansion" and schema is not None:
        removed = [params["expandIDField"], params["expandIDType"]]
        field_indices(schema, removed)
        retained = [field for field in schema if field.name not in removed]
        added = [*collections.ID_FIELDS, "source", "uuid", "id_hash"]
        if len(set(removed)) != 2 or any(field.name in added for field in retained):
            raise ValueError("input names conflict with generated identity fields")
        return pa.schema(retained + [pa.field(name, pa.string()) for name in added], metadata=schema.metadata)
    if operation == "folder_csv_parser":
        return pa.schema([(name, pa.string()) for name in names(params["schema"])])
    if operation == "select_files_by_name":
        return pa.schema([("path", pa.string())])
    if operation == "card_code_clean" and schema is not None:
        field = schema.field(field_indices(schema, [params["cardCodeField"], params["cardTypeField"]])[0])
        if not pa.types.is_string(field.type):
            raise ValueError("cardCodeField must be a string column")
        return schema
    if operation == "regex_text_process" and schema is not None:
        column = schema.field(field_indices(schema, [params["columnName"]])[0])
        if not pa.types.is_string(column.type) or column.name + "_new" in schema.names:
            raise ValueError("input must be a string column with an unused _new field name")
        return schema.append(pa.field(column.name + "_new", pa.string()))
    if operation == "pdf_parser":
        return pa.schema([("page", pa.int64()), ("text", pa.string())])
    if operation in {"docx_parser", "html_parser"}:
        return documents.RECORDS_TEXT
    if operation == "pptx_parser":
        return documents.RECORDS_TEXT.append(pa.field("slide", pa.int64()))
    if operation == "xml_parser_generate_new_field" and schema is not None:
        field_indices(schema, [params["decoderField"]])
        name = params["newField"]
        if not name or name in schema.names:
            raise ValueError("newField must be nonempty and absent from the input")
        return schema.append(pa.field(name, pa.string()))
    if operation in CLEANERS | {"xml_parser_columns"} and schema is not None:
        columns = params["xmlColumns"] if operation == "xml_parser_columns" else params["columnName"]
        indices = field_indices(schema, names(columns))
        if any(not pa.types.is_string(schema.field(i).type) and not pa.types.is_large_string(schema.field(i).type)
               for i in indices):
            raise ValueError("selected columns must be strings")
        return pa.schema([pa.field(field.name, pa.string()) if i in indices else field
                          for i, field in enumerate(schema)], metadata=schema.metadata)
    if operation in SCALERS and schema is not None:
        for source, target in scale_columns(operation, params):
            field = schema.field(field_indices(schema, [source])[0])
            if not (pa.types.is_integer(field.type) or pa.types.is_floating(field.type)):
                raise ValueError("scaling requires integer or floating-point columns")
        for source, target in scale_columns(operation, params):
            field = pa.field(target, pa.float64())
            index = schema.get_field_index(target)
            schema = schema.append(field) if index == -1 else schema.set(index, field)
    if operation == "json_string_parser":
        return json_rows(params["jsonString"]).schema
    if operation == "xml_string_parser":
        return pa.schema([(column, pa.string()) for column in names(params["schema"])])
    return schema if operation in CLEANERS | SCALERS | {"xml_parser_columns"} else None


def process(ctx, operation):
    params = ctx.params
    if operation in {"json_string_parser", "xml_string_parser"}:
        if operation == "json_string_parser":
            emit(ctx, json_rows(params["jsonString"]))
        else:
            emit(ctx, xml_rows(xml_root(params["XmlString"]), operation, params))
        return
    if operation == "excel_parser":
        emit(ctx, workbooks.first_sheet_collection(ctx, collect))
        return
    if operation in collections.FOLDER_OPERATORS:
        emit(ctx, collections.folder_tables(ctx, operation, params, collect, json_rows, xml_root, xml_rows, names))
        return
    if operation == "complement_by_memcache":
        lookup = ctx.input("lookup")
        materialized = collect_records(lookup, lookup.schema)
        tabular.enrich_records(ctx, materialized, ctx.input("source").schema, names)
        return
    if operation == "excel_write_multiple_sheets":
        collections.excel_workbook(ctx, collect_records)
        return
    if operation == "label_propagation":
        edges = ctx.input("edges")
        edge_rows = collect_records(edges, edges.schema).to_pylist()
        vertex = ctx.input("vertex")
        vertex_rows = collect_records(vertex, vertex.schema).to_pylist()
        labels = collections.label_propagation(edge_rows, vertex_rows, params["maxIter"])
        emit_graph(ctx, edge_rows, labels)
        return
    if operation == "taxonomy_data":
        inputs = {port: collect(ctx.input(port).bytes()) for port in ("division", "gencode", "names", "nodes")}
        rows = reference_data.taxonomy_rows(**inputs)
        schema = reference_data.TAXONOMY_SCHEMA
        out = ctx.records_output("result", schema)
        for batch in iter(lambda: list(islice(rows, 1024)), []):
            out.write(pa.RecordBatch.from_pylist(batch, schema=schema))
        return
    source = ctx.input("source")
    if operation in reference_data.SCHEMAS:
        schema = reference_data.SCHEMAS[operation]
        rows = iter(reference_data.records(collect(source.bytes()), operation, xml_root))
        out = ctx.records_output("result", schema)
        for batch in iter(lambda: list(islice(rows, 1024)), []):
            out.write(pa.RecordBatch.from_pylist(batch, schema=schema))
    elif operation == "dataframe_row_parser":
        schema = inferred_schema(operation, source.schema, params)
        out = ctx.records_output("result", schema)
        for batch in source.records():
            rows = []
            for value in batch.column(0).to_pylist():
                if value is None:
                    raise ValueError("the first input field cannot be null")
                fields = [field.strip() for field in value.split(",")]
                if len(fields) != len(schema):
                    raise ValueError("the comma-separated row does not match the declared schema width")
                rows.append(dict(zip(schema.names, fields)))
            out.write(pa.RecordBatch.from_pylist(rows, schema=schema))
    elif operation == "word_spliter":
        import jieba
        import unicodedata

        value = collect(source.bytes()).decode("utf-8-sig")
        text = "".join(char for char in value if not char.isspace()
                       and not unicodedata.category(char).startswith(("P", "S")))
        words = ({"words": word} for word in jieba.cut_for_search(text, HMM=False))
        schema = inferred_schema(operation, None, params)
        out = ctx.records_output("result", schema)
        for rows in iter(lambda: list(islice(words, 1024)), []):
            out.write(pa.RecordBatch.from_pylist(rows, schema=schema))
    elif operation == "rdf_to_df":
        emit_tables(ctx, rdf.parse_rdf(collect(source.bytes()), params["syntax"]))
    elif operation == "excel_write_sort":
        table = collect_records(source, source.schema)
        workbooks.write_sorted(ctx, tabular.sorted_table(table, params, names))
    elif operation == "load_graph":
        edges, vertices = collections.load_graph(collect(source.bytes()))
        emit_graph(ctx, edges, vertices)
    elif operation == "select_files_by_name":
        schema = inferred_schema(operation, source.schema, params)
        index = field_indices(source.schema, [params["pathColumn"]])[0]
        pattern = params["selectionConditions"]
        if not isinstance(pattern, str) or len(pattern) > 256:
            raise ValueError("selectionConditions must be a glob up to 256 characters")
        out = ctx.records_output("result", schema)
        for batch in source.records():
            matching = [value for value in batch.column(index).to_pylist() if collections.file_matches(value, pattern)]
            out.write(pa.RecordBatch.from_arrays([pa.array(matching, type=pa.string())], schema=schema))
    elif operation == "regex_text_process":
        schema = inferred_schema(operation, source.schema, params)
        index = field_indices(schema, [params["columnName"]])[0]
        pattern, replacement = params["regex"], params["replaceStr"]
        if len(pattern) > 1024 or len(replacement) > 2048:
            raise ValueError("regular expression or replacement exceeds its size limit")
        out = ctx.records_output("result", schema)
        for batch in source.records():
            # RE2 executes without backtracking. Limit input and expansion before calling Arrow.
            column = batch.column(index)
            widths = pc.binary_length(column).to_pylist()
            max_bytes = sum((width + 1) * (len(replacement.encode()) + 1) for width in widths if width is not None)
            if max_bytes > 32 * 1024 * 1024:
                raise ValueError("potential regex expansion exceeds 32 MiB in one batch")
            changed = pc.replace_substring_regex(column, pattern, replacement)
            out.write(pa.RecordBatch.from_arrays([*batch.columns, changed], schema=schema))
    elif operation in {"data_sort", "average_temperature"}:
        table = collect_records(source, source.schema)
        result = tabular.average_temperature(table.to_pylist()) if operation == "average_temperature" else tabular.sorted_table(table, params, names)
        emit(ctx, result)
    elif operation in {"field_type_conversion", "convert_schema_type", "all_fields_clean_neo4j"}:
        schema = inferred_schema(operation, source.schema, params)
        out = ctx.records_output("result", schema)
        for batch in source.records():
            columns = []
            for index, field in enumerate(schema):
                column = pc.cast(batch.column(index), field.type)
                if operation == "all_fields_clean_neo4j":
                    column = pc.replace_substring(column, '"', '')
                columns.append(column)
            out.write(pa.RecordBatch.from_arrays(columns, schema=schema))
    elif operation in {"card_code_clean", "person_id_expansion"}:
        schema = inferred_schema(operation, source.schema, params)
        out = ctx.records_output("result", schema)
        for batch in source.records():
            rows = batch.to_pylist()
            if operation == "card_code_clean":
                for row in rows:
                    if str(row[params["cardTypeField"]]) == "1":
                        key = params["cardCodeField"]
                        row[key] = clean(row[key], "identity_number_clean")
            else:
                rows = [collections.expand_id(row, params) for row in rows]
            out.write(pa.RecordBatch.from_pylist(rows, schema=schema))
    elif operation in {"docx_parser", "pptx_parser", "html_parser", "pdf_parser", "flatten_xml_parser",
                       "evaluate_json_path", "decompress_gzip"}:
        data = collect(source.bytes())
        if operation == "decompress_gzip":
            out = ctx.bytes_output("result")
            for chunk in documents.decompress(data):
                out.write(chunk)
            return
        if operation == "html_parser":
            table = documents.html_text(data)
        elif operation == "pdf_parser":
            table = documents.pdf_text(data, inferred_schema(operation, None, params))
        elif operation in {"docx_parser", "pptx_parser"}:
            table = documents.office_text(data, operation, xml_root)
        elif operation == "evaluate_json_path":
            table = documents.json_field(data, params["tag"], json_rows)
        else:
            table = documents.flatten_xml(xml_root(data), params)
        emit(ctx, table)
    elif operation == "xml_parser_generate_new_field":
        schema = inferred_schema(operation, source.schema, params)
        source_index = schema.get_field_index(params["decoderField"])
        out = ctx.records_output("result", schema)
        for batch in source.records():
            values = [documents.xml_value(value, params["tagXPath"], xml_root)
                      for value in batch.column(source_index).to_pylist()]
            out.write(pa.RecordBatch.from_arrays([*batch.columns, pa.array(values, type=pa.string())], schema=schema))
    elif operation in {"json_parser", "xml_parser"}:
        data = collect(source.bytes())
        emit(ctx, json_rows(data) if operation == "json_parser" else xml_rows(xml_root(data), operation, params))
    elif operation == "json_save":
        out = ctx.bytes_output("result")
        for batch in source.records():
            for row in batch.to_pylist():
                out.write((json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode())
    elif operation == "xml_save":
        out = ctx.bytes_output("result")
        out.write(b"<ROWS>")
        for batch in source.records():
            for row in batch.to_pylist():
                temp = ElementTree.Element("ROWS")
                put_xml_row(temp, row)
                out.write(ElementTree.tostring(temp[0], encoding="utf-8"))
        out.write(b"</ROWS>")
    elif operation in SCALERS:
        schema = source.schema
        inferred_schema(operation, schema, params)
        original = collect_records(source, schema)
        table = original
        for origin, target in scale_columns(operation, params):
            values = scale(original[origin].to_pylist(), operation, params)
            table = replace_column(table, target, pa.array(values, type=pa.float64()))
        emit(ctx, table)
    else:
        schema = inferred_schema(operation, source.schema, params)
        selected = names(params["xmlColumns"] if operation == "xml_parser_columns" else params["columnName"])
        indices = field_indices(source.schema, selected)
        out = ctx.records_output("result", schema)
        for batch in source.records():
            arrays = list(batch.columns)
            for index in indices:
                values = arrays[index].to_pylist()
                cleaned = (parse_xml_column(value) if operation == "xml_parser_columns" else clean(value, operation)
                           for value in values)
                arrays[index] = pa.array(cleaned, type=pa.string())
            out.write(pa.RecordBatch.from_arrays(arrays, schema=schema))


def start(operation, output_view):
    output_views = output_view if isinstance(output_view, dict) else {"result": output_view}
    def execute(ctx):
        process(ctx, operation)

    def infer(inputs, params):
        outputs = {}
        for port, view in output_views.items():
            schema = None
            if view == "records":
                if operation == "rdf_to_df":
                    schema = rdf.ENTITY if port == "entityOut" else rdf.RELATION
                elif operation in {"load_graph", "label_propagation"}:
                    schema = collections.EDGE_SCHEMA if port == "edges" else collections.VERTEX_SCHEMA
                else:
                    source = inputs.get("source")
                    schema = inferred_schema(operation, records_schema(source) if source else None, params)
            formats = ["arrow"] if view == "records" else ["xlsx"] if operation in {"excel_write_multiple_sheets", "excel_write_sort"} else ["binary"]
            outputs[port] = descriptor([view], formats, schema,
                                       certainty="known" if schema is not None or view == "bytes" else "unknown")
        return result(outputs)

    def preview(inputs, params, limits):
        if operation in collections.FOLDER_OPERATORS or operation in {"excel_parser", "excel_write_multiple_sheets", "excel_write_sort"}:
            return {}
        return preview_process(execute, inputs, params, limits)

    run_operator(execute, infer, preview_outputs=preview)
