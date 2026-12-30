"""Read-only, fixed SQLite reports derived from Galaxy Query Tabular."""

from contextlib import closing
import math
import sqlite3
import time

from contract import MAX_OUTPUT, lines
from datamash import numeric


def loaded(data, key_column, value_column, second_column, header):
    for ordinal, row in enumerate(lines(data)[int(header):], 1):
        fields = row.split("\t")
        columns = max(key_column, value_column, second_column)
        if len(fields) < columns:
            raise ValueError("a selected input column is missing")
        key = fields[key_column - 1]
        if len(key) > 1024:
            raise ValueError("table key exceeds 1024 characters")
        value = fields[value_column - 1]
        second = fields[second_column - 1] if second_column else ""
        yield (ordinal, key, numeric(value) if value and value != "NA" else None,
               numeric(second) if second and second != "NA" else None)


def format_value(value):
    if value is None:
        return "NA"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("numeric result is not finite")
        return format(value or 0, ".12g")
    return str(value)


def execute(query, inputs, params):
    deadline = time.monotonic() + 6
    result = bytearray()
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA trusted_schema=OFF")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            for port in ("source", "reference"):
                if port in inputs:
                    db.execute(f"CREATE TABLE {port} (i INTEGER PRIMARY KEY, k TEXT, v REAL, w REAL)")
                    db.executemany(
                        f"INSERT INTO {port} VALUES (?, ?, ?, ?)",
                        loaded(inputs[port], params["key_column"], params["value_column"],
                               params["second_column"], params["header"]),
                    )
                    db.execute(f"CREATE INDEX {port}_key ON {port}(k)")
            db.execute("PRAGMA query_only=ON")
            cursor = db.execute(query, params)
            result.extend(("\t".join(column[0] for column in cursor.description) + "\n").encode())
            for row in cursor:
                encoded = ("\t".join(map(format_value, row)) + "\n").encode()
                if len(result) + len(encoded) > MAX_OUTPUT:
                    raise ValueError("SQL report exceeds 8 MiB")
                result.extend(encoded)
    except sqlite3.Error as error:
        raise ValueError("SQLite rejected the report: " + str(error)) from error
    return bytes(result)
