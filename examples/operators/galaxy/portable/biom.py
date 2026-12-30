"""Checked in-memory BIOM 1.0 table transformations for the Galaxy BIOM wrappers."""

import math

from contract import lines, text
from tables import json_lines, parse_json


def checked_ids(records):
    if not isinstance(records, list) or len(records) > 256 or any(
            not isinstance(r, dict) or not isinstance(r.get("id"), str)
            or not r["id"] or len(r["id"]) > 256 or any(c in r["id"] for c in "\t\r\n")
            for r in records):
        raise ValueError("invalid BIOM axis records")
    if len({r["id"] for r in records}) != len(records):
        raise ValueError("BIOM axis identifiers must be unique")
    return records


def values(data):
    table = parse_json(text(data))
    if not isinstance(table, dict) or table.get("format") not in ("Biological Observation Matrix 1.0",
                                                              "Biological Observation Matrix 1.0.0"):
        raise ValueError("expected a BIOM 1.0 JSON object")
    rows, columns = checked_ids(table.get("rows")), checked_ids(table.get("columns"))
    h, w = len(rows), len(columns)
    if table.get("shape") != [h, w]:
        raise ValueError("BIOM table shape and axis lengths differ")
    entries = table.get("data")

    def count(n):
        if type(n) not in (int, float) or not 0 <= n <= 1e100 or not math.isfinite(n):
            raise ValueError("invalid BIOM abundance")
        return n

    if table.get("matrix_type") == "dense":
        if not isinstance(entries, list) or len(entries) != h or any(
                not isinstance(row, list) or len(row) != w for row in entries):
            raise ValueError("invalid dense BIOM table")
        return table, [[count(n) for n in row] for row in entries]
    if table.get("matrix_type") != "sparse" or not isinstance(entries, list):
        raise ValueError("matrix_type must be dense or sparse")
    matrix = [[0] * w for _ in range(h)]
    used = set()
    for cell in entries:
        if not isinstance(cell, list) or len(cell) != 3:
            raise ValueError("invalid sparse BIOM entry")
        i, j, n = cell
        if type(i) is not int or type(j) is not int or not 0 <= i < h or not 0 <= j < w or (i, j) in used:
            raise ValueError("invalid or repeated sparse BIOM coordinate")
        used.add((i, j))
        matrix[i][j] = count(n)
    return table, matrix


def execute(operation, inputs, params):
    table, matrix = values(inputs["source"])
    axis = params.get("axis")
    h, w = table["shape"]
    if operation == "summarize":
        if axis == "observation":
            entries, counts = table["rows"], matrix
        else:
            entries, counts = table["columns"], [[row[j] for row in matrix] for j in range(w)]
        totals = [sum(x > 0 for x in row) if params["qualitative"] else math.fsum(row) for row in counts]
        rows = [entry["id"] + "\t" + format(v, ".12g") + "\n" for entry, v in zip(entries, totals)]
        return ("id\tcount\n" + "".join(rows)).encode()
    if operation == "relative":
        if axis == "observation":
            totals = list(map(math.fsum, matrix))
            matrix = [[v / totals[i] if totals[i] else 0.0 for v in row] for i, row in enumerate(matrix)]
        else:
            totals = [math.fsum(row[j] for row in matrix) for j in range(w)]
            matrix = [[v / totals[j] if totals[j] else 0.0 for j, v in enumerate(row)] for row in matrix]
        table["matrix_element_type"] = "float"
    if operation == "presence":
        matrix = [[int(v > 0) for v in row] for row in matrix]
        table["matrix_element_type"] = "int"
    if operation == "subset":
        wanted = set(lines(inputs["reference"]))
        if axis == "observation":
            keep = [i for i, entry in enumerate(table["rows"]) if entry["id"] in wanted]
            table["rows"] = [table["rows"][i] for i in keep]
            matrix = [matrix[i] for i in keep]
            h = len(keep)
        else:
            keep = [j for j, entry in enumerate(table["columns"]) if entry["id"] in wanted]
            table["columns"] = [table["columns"][j] for j in keep]
            matrix = [[row[j] for j in keep] for row in matrix]
            w = len(keep)
        table["shape"] = [h, w]
    table["data"] = (matrix if table["matrix_type"] == "dense" else
                     [[i, j, v] for i, row in enumerate(matrix) for j, v in enumerate(row) if v != 0])
    return json_lines([table])
