"""Graph and collections adapters shared by several PiFlow ports."""

from collections import Counter
import csv
from fnmatch import fnmatchcase
import hashlib
import io
import json
from pathlib import PurePosixPath
import uuid

import pyarrow as pa

EDGE_SCHEMA = pa.schema([("srcId", pa.int64()), ("dstId", pa.int64()), ("attr", pa.int64())])
VERTEX_SCHEMA = pa.schema([("id", pa.int64()), ("attr", pa.int64())])
GRAPH_LIMIT = 100_000
ID_FIELDS = ("0", "identity_card", "military_id", "passport", "4", "home_return_permit",
             "mainland_travel_permit_for_taiwan_residents")
FOLDER_OPERATORS = {"folder_csv_parser", "folder_json_parser", "multi_folder_json_parser", "xml_parser_folder"}


def load_graph(data):
    edges = []
    vertices = set()
    for line in data.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split()
        if len(fields) != 2:
            raise ValueError("each graph edge must contain exactly two integer vertex identifiers")
        source, target = map(int, fields)
        edges.append(dict(srcId=source, dstId=target, attr=1))
        vertices.update((source, target))
        if len(edges) > GRAPH_LIMIT:
            raise ValueError("edge limit exceeded")
    return edges, [dict(id=vertex, attr=1) for vertex in sorted(vertices)]


def label_propagation(edges, vertices, iterations):
    if not 1 <= iterations <= 50:
        raise ValueError("maxIter must be from 1 to 50")
    labels = {row["id"]: row["id"] for row in vertices}
    if len(labels) != len(vertices) or len(labels) > GRAPH_LIMIT or len(edges) > GRAPH_LIMIT:
        raise ValueError("vertex IDs must be unique and both streams support up to 100,000 rows")
    neighbors = {key: [] for key in labels}
    for edge in edges:
        source, target = edge["srcId"], edge["dstId"]
        if source not in neighbors or target not in neighbors:
            raise ValueError("each edge must reference known vertices")
        neighbors[source].append(target)
        neighbors[target].append(source)
    for _ in range(iterations):
        new_labels = {}
        for vertex, adjacent in neighbors.items():
            votes = Counter(labels[key] for key in adjacent)
            new_labels[vertex] = min(votes, key=lambda label: (-votes[label], label)) if votes else labels[vertex]
        if new_labels == labels:
            break
        labels = new_labels
    return [dict(id=key, attr=value) for key, value in sorted(labels.items())]


def folder_tables(ctx, operation, params, collect, json_rows, xml_root, xml_rows, names):
    extension = ".csv" if operation == "folder_csv_parser" else ".xml" if operation == "xml_parser_folder" else ".json"
    tables, total_bytes, count = [], 0, 0
    if extension == ".csv":
        columns = names(params["schema"])
        schema = pa.schema([(name, pa.string()) for name in columns])
        delimiter = params["delimiter"]
        if not isinstance(delimiter, str) or len(delimiter) != 1:
            raise ValueError("delimiter must be one character")
    for port in ctx.input_names:
        for item in ctx.input(port).items():
            if item["kind"] != "data" or not item["name"].lower().endswith(extension):
                continue
            count += 1
            if count > 128:
                raise ValueError("at most 128 matching input items are supported")
            with ctx.open_item(item, "bytes") as stream:
                data = collect(stream.bytes())
            total_bytes += len(data)
            if total_bytes > 24 * 1024 * 1024:
                raise ValueError("matched item contents exceed 24 MiB")
            if extension == ".csv":
                reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), delimiter=delimiter, strict=True)
                rows = []
                for index, row in enumerate(reader):
                    if index == 0 and row == columns:
                        continue
                    if len(row) != len(columns):
                        raise ValueError("CSV line width differs from the declared schema")
                    rows.append(dict(zip(columns, row)))
                table = pa.Table.from_pylist(rows, schema=schema)
            elif extension == ".xml":
                table = xml_rows(xml_root(data), "xml_parser", params)
            else:
                table = json_rows(data)
                if params["tag"]:
                    table = table.select(names(params["tag"]))
            tables.append(table)
    if not tables:
        if extension == ".csv":
            return pa.Table.from_batches([], schema=schema)
        raise ValueError("no matching items provide an output schema")
    return pa.concat_tables(tables, promote_options="default")


def excel_workbook(ctx, collect_records):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    book = Workbook(write_only=True)
    try:
        for port in ctx.input_names:
            source = ctx.input(port)
            schema = source.schema
            table = collect_records(source, schema)
            sheet = book.create_sheet(port)

            def append_row(values):
                cells = []
                for value in values:
                    if isinstance(value, (list, dict, bytes)):
                        raise ValueError("worksheet input accepts scalar values only")
                    cell = WriteOnlyCell(sheet, value=value)
                    if isinstance(value, str):
                        cell.data_type = "s"
                    cells.append(cell)
                sheet.append(cells)

            if ctx.params["header"] == "yes":
                append_row(schema.names)
            for batch in table.to_batches(max_chunksize=1024):
                for row in batch.to_pylist():
                    append_row([row[field] for field in schema.names])
        data = io.BytesIO()
        book.save(data)
        output = ctx.bytes_output("result", "xlsx")
        data.seek(0)
        while chunk := data.read(64 * 1024):
            output.write(chunk)
    finally:
        book.close()


def expand_id(row, params):
    code = row.pop(params["expandIDField"])
    group = str(row.pop(params["expandIDType"]))
    origin = params["sourceLabel"]
    row.update(dict.fromkeys(ID_FIELDS))
    if group in tuple(str(index) for index in range(len(ID_FIELDS))) and code is not None:
        row[ID_FIELDS[int(group)]] = str(code)
    digest = hashlib.sha256(json.dumps([group, code], ensure_ascii=False).encode()).hexdigest()
    row.update(source=origin, id_hash=digest, uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, origin + ":" + digest)))
    return row


def file_matches(value, pattern):
    return isinstance(value, str) and fnmatchcase(PurePosixPath(value).name, pattern)
