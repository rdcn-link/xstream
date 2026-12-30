"""Bounded text, JSON and table adapters for selected Galaxy programs."""

from collections import defaultdict
import csv
import io
import json
import math
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from contract import MAX_OUTPUT, lines, text


def finite(value):
    n = float(value)
    if not math.isfinite(n):
        raise ValueError("nonfinite JSON number")
    return n


def invalid_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def parse_json(value):
    try:
        return json.loads(value, parse_float=finite, parse_constant=invalid_constant)
    except RecursionError as error:
        raise ValueError("JSON nesting too deep") from error


def compact(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except RecursionError as error:
        raise ValueError("JSON nesting too deep") from error


def json_lines(values):
    output = bytearray()
    for value in values:
        row = compact(value).encode()
        if len(output) + len(row) + 1 > MAX_OUTPUT:
            raise ValueError("JSON result exceeds 8 MiB")
        output.extend(row)
        output.append(10)
    return bytes(output)


def json_to_tabular(rows):
    output = []
    for row in rows:
        if not isinstance(row, list) or any(isinstance(v, (list, dict)) for v in row):
            raise ValueError("TSV conversion requires a JSON array of scalar values per line")
        fields = ["" if v is None else v if isinstance(v, str) else compact(v) for v in row]
        escape = lambda value: value.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")
        output.append("\t".join(map(escape, fields)) + "\n")
    return "".join(output).encode()


def jq(op, inputs):
    rows = lines(inputs["source"])
    if op == "raw_lines":
        return json_lines(rows)
    if op == "merge_objects":
        originals = [parse_json(text(inputs[port])) for port in ("source", "reference")]
        if any(not isinstance(obj, dict) for obj in originals):
            raise ValueError("object merge requires two JSON objects")
        return json_lines([{**originals[0], **originals[1]}])
    values = [parse_json(row) for row in rows if row.strip()]
    if op == "slurp":
        return json_lines([values])
    if op == "to_tsv":
        return json_to_tabular(values)
    output = []
    if any(not isinstance(v, (dict, list)) for v in values):
        raise ValueError("expected objects or arrays")
    for item in values:
        entries = item.items() if isinstance(item, dict) else enumerate(item)
        output.append([{"key": key, "value": value} for key, value in entries])
    return json_lines(output)


def split_table(op, data, params):
    rows = lines(data)
    if op == "split_rows":
        size = params["rows"]
        p = params["header_lines"]
        return json_lines(
            {"part": i // size + 1, "rows": rows[:p] + rows[p + i:p + i + size]}
            for i in range(0, max(0, len(rows) - p), size)
        )
    header = rows[:1] if params["header"] else []
    groups = defaultdict(list)
    column = params["column"] - 1
    for line in rows[len(header):]:
        fields = line.split("\t")
        if len(fields) <= column:
            raise ValueError("grouping column missing in a TSV row")
        groups[fields[column]].append(line)
    return json_lines({"key": key, "rows": header + subset} for key, subset in sorted(groups.items()))


def join_tables(inputs, params):
    key_index = params["key_column"] - 1
    value_index = params["value_column"] - 1
    fill = params["fill"]
    if any(c in fill for c in "\0\t\r\n"):
        raise ValueError("fill must be a single TSV field")
    tables = []
    for port in ("source", "reference", "third"):
        table = {}
        for row in lines(inputs[port]):
            fields = row.split("\t")
            if len(fields) <= max(key_index, value_index):
                raise ValueError("selected join column missing")
            key = fields[key_index]
            if not key or key in table:
                raise ValueError("expected unique nonempty join keys per table")
            table[key] = fields[value_index]
        tables.append(table)
    all_keys = sorted(set().union(*(t.keys() for t in tables)))
    return "".join("\t".join([key, *(table.get(key, fill) for table in tables)]) + "\n"
                   for key in all_keys).encode()


WORKBOOK_PARTS = {
    "[Content_Types].xml": (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    ),
    "_rels/.rels": (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    ),
    "xl/workbook.xml": (
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'
    ),
    "xl/_rels/workbook.xml.rels": (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    ),
}


def xlsx(data):
    rows = csv.reader(io.StringIO(text(data), newline=""), strict=True)
    worksheet = ET.Element("worksheet", xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main")
    sheet_data = ET.SubElement(worksheet, "sheetData")
    cells = 0
    try:
        for index, fields in enumerate(rows, 1):
            cells += len(fields)
            if index > 25000 or len(fields) > 256 or cells > 25000:
                raise ValueError("workbook rows, columns or cells exceed limits")
            row = ET.SubElement(sheet_data, "row", r=str(index))
            for value in fields:
                if len(value) > 32767 or any(ord(c) < 32 and c not in "\t\n\r" or c in "\ufffe\uffff" for c in value):
                    raise ValueError("invalid workbook cell")
                cell = ET.SubElement(row, "c", t="inlineStr")
                content = ET.SubElement(ET.SubElement(cell, "is"), "t", {"xml:space": "preserve"})
                content.text = value
    except csv.Error as error:
        raise ValueError("invalid CSV") from error
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        for path, value in WORKBOOK_PARTS.items():
            archive.writestr(ZipInfo(path), value, compress_type=ZIP_DEFLATED)
        archive.writestr(ZipInfo("xl/worksheets/sheet1.xml"), ET.tostring(worksheet, encoding="utf-8"),
                         compress_type=ZIP_DEFLATED)
    return output.getvalue()


def execute(operation, inputs, params):
    op = operation
    if op.startswith("jq_"):
        return jq(op[3:], inputs)
    if op in {"split_rows", "split_column"}:
        return split_table(op, inputs["source"], params)
    if op == "multijoin":
        return join_tables(inputs, params)
    if op == "xlsx":
        return xlsx(inputs["source"])
    raise ValueError("unknown table operation")
