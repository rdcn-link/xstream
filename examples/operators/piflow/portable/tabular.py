"""Arrow implementations of PiFlow's data sorting and numeric-field operations."""

import math
import re

import pyarrow as pa
import pyarrow.compute as pc

SENSOR_SCHEMA = pa.schema([("id", pa.string()), ("timestamp", pa.int64()), ("temperature", pa.float64())])


def sorted_table(table, params, names):
    keys = names(params["sortField"])
    if any(table.schema.get_field_index(key) < 0 for key in keys):
        raise ValueError("each sort field must identify one input column")
    order = params["sortOrder"]
    if order not in {"asc", "desc"}:
        raise ValueError("sortOrder must be asc or desc")
    direction = "ascending" if order == "asc" else "descending"
    nulls = "at_start" if order == "asc" else "at_end"
    return table.take(pc.sort_indices(table, sort_keys=[(key, direction) for key in keys], null_placement=nulls))


def numeric_schema(schema, params, names):
    size = re.fullmatch(r"(?i)decimal\(\s*([0-9]{1,2})\s*,\s*([0-9]{1,2})\s*\)", params["decimalTypePrecision"])
    if not size:
        raise ValueError("decimalTypePrecision must have the form DECIMAL(precision, scale)")
    precision, scale = map(int, size.groups())
    if not 1 <= precision <= 38 or not 0 <= scale <= precision:
        raise ValueError("decimal precision must be 1..38 and scale from zero to precision")
    changes = {}
    for name, dtype in (("doubleTypeField", pa.float64()), ("intTypeField", pa.int32()),
                        ("decimalTypeField", pa.decimal128(precision, scale))):
        selection = params[name]
        for column in names(selection) if selection else []:
            index = schema.get_field_index(column)
            if index < 0 or index in changes:
                raise ValueError("cast columns must be unique and present in the input")
            changes[index] = dtype
    return pa.schema([field.with_type(changes[i]) if i in changes else field
                      for i, field in enumerate(schema)], metadata=schema.metadata)


def string_schema(schema):
    return pa.schema([field.with_type(pa.string()) for field in schema], metadata=schema.metadata)


def convert_schema_type(schema, params, names):
    if params["all"]:
        return string_schema(schema)
    changes = {}
    for setting, dtype in (("stringType", pa.string()), ("integerType", pa.int32())):
        selection = params[setting]
        for name in names(selection) if selection else []:
            index = schema.get_field_index(name)
            if index < 0 or index in changes:
                raise ValueError("cast columns must be unique and present in the input")
            changes[index] = dtype
    return pa.schema([field.with_type(changes[i]) if i in changes else field
                      for i, field in enumerate(schema)], metadata=schema.metadata)


def average_temperature(rows):
    totals = {}
    for row in rows:
        sensor, millis, fahrenheit = (row[field] for field in ("id", "timestamp", "temperature"))
        if not isinstance(sensor, str) or type(millis) is not int or fahrenheit is None or not math.isfinite(fahrenheit):
            raise ValueError("each reading requires a sensor ID, integer epoch milliseconds and finite Fahrenheit")
        end = (millis // 1000 + 1) * 1000
        total, count = totals.get((end, sensor), (0.0, 0))
        totals[end, sensor] = (total + (fahrenheit - 32.0) * (5.0 / 9.0), count + 1)
    rows = [dict(id=sensor, timestamp=end, temperature=total / count)
            for (end, sensor), (total, count) in sorted(totals.items())]
    return pa.Table.from_pylist(rows, schema=SENSOR_SCHEMA)


def enrich_records(ctx, lookup, schema, names):
    key = ctx.params["keyFile"]
    fields = names(ctx.params["replaceField"])
    source = ctx.input("source")
    original = source.schema
    if original.get_field_index(key) < 0 or lookup.schema.get_field_index(key) < 0:
        raise ValueError("both streams must provide the key column")
    if original.field(key).type != lookup.schema.field(key).type:
        raise ValueError("lookup and input keys must have the same type")
    if any(original.get_field_index(field) < 0 or lookup.schema.get_field_index(field) < 0 for field in fields):
        raise ValueError("each replacement field must occur in both streams")
    if key in fields or any(original.field(field).type != lookup.schema.field(field).type for field in fields):
        raise ValueError("replacement fields must have matching types and cannot include the key")
    by_key = {}
    for row in lookup.to_pylist():
        value = row[key]
        if value is None:
            continue
        if value in by_key:
            raise ValueError("duplicate lookup key")
        by_key[value] = {field: row[field] for field in fields}
    result = ctx.records_output("result", schema)
    for batch in source.records():
        rows = batch.to_pylist()
        for row in rows:
            row.update(by_key.get(row[key], {}))
        result.write(pa.RecordBatch.from_pylist(rows, schema=schema))
