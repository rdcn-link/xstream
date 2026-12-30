"""Bounded single-metric and row operations from the Galaxy GNU Datamash wrapper."""

from collections import Counter
from itertools import groupby
import math
import statistics

from contract import lines


def numeric(value):
    if len(value) > 128:
        raise ValueError("numeric field exceeds 128 characters")
    number = float(value)
    if not math.isfinite(number) or abs(number) > 1e70:
        raise ValueError("expected a finite number with magnitude at most 1e70")
    return number


def quantile(values, probability):
    sorted_values = sorted(values)
    index = (len(values) - 1) * probability
    lower = int(index)
    upper = math.ceil(index)
    return sorted_values[lower] + (index - lower) * (sorted_values[upper] - sorted_values[lower])


def moments(values, operation):
    count = len(values)
    average = statistics.fmean(values)
    offsets = [value - average for value in values]
    scale = max(map(abs, offsets))
    if scale == 0:
        return "NA"
    normalized = [offset / scale for offset in offsets]
    variance = statistics.fmean(x * x for x in normalized)
    if operation.endswith("skew"):
        population = statistics.fmean(x ** 3 for x in normalized) / variance ** 1.5
        if operation == "pskew":
            return population
        return population * math.sqrt(count * (count - 1)) / (count - 2) if count > 2 else "NA"

    population = statistics.fmean(x ** 4 for x in normalized) / variance ** 2 - 3
    if operation == "pkurt":
        return population
    if count < 4:
        return "NA"
    return (count - 1) * ((count + 1) * population + 6) / ((count - 2) * (count - 3))


NUMERIC = {
    "sum": math.fsum,
    "min": min,
    "max": max,
    "absmin": lambda v: min(v, key=abs),
    "absmax": lambda v: max(v, key=abs),
    "mean": statistics.fmean,
    "pstdev": statistics.pstdev,
    "sstdev": statistics.stdev,
    "median": statistics.median,
    "q1": lambda v: quantile(v, 0.25),
    "q3": lambda v: quantile(v, 0.75),
    "iqr": lambda v: quantile(v, 0.75) - quantile(v, 0.25),
    "pvar": statistics.pvariance,
    "svar": statistics.variance,
    "mode": lambda v: min(Counter(v).items(), key=lambda item: (-item[1], item[0]))[0],
    "antimode": lambda v: min(Counter(v).items(), key=lambda item: (item[1], item[0]))[0],
}

TEXT = {
    "count": len,
    "countunique": lambda v: len(set(v)),
    "unique": lambda v: ",".join(sorted(set(v))),
    "collapse": ",".join,
}


def aggregate(operation, values, skip_missing):
    if skip_missing:
        values = [v for v in values if v.lower() not in {"na", "nan"}]
    if not values:
        return "0" if operation in {"count", "countunique"} else "NA"
    if operation in TEXT:
        return str(TEXT[operation](values))
    numbers = [numeric(v) for v in values]
    if operation in ("sstdev", "svar") and len(numbers) < 2:
        return "NA"
    if operation == "mad":
        center = statistics.median(numbers)
        value = 1.4826 * statistics.median(abs(n - center) for n in numbers)
    elif operation in NUMERIC:
        value = NUMERIC[operation](numbers)
    else:
        value = moments(numbers, operation)
    return value if isinstance(value, str) else format(value or 0, ".12g")


def execute(operation, inputs, params):
    rows = [row.split("\t") for row in lines(inputs["source"])]
    if operation == "reverse":
        output = ["\t".join(reversed(row)) for row in rows]
        return "".join(row + "\n" for row in output).encode()
    column = params["column"] - 1
    group = params["group_column"] - 1
    header = rows.pop(0) if rows and params["header"] else None
    if any(len(row) <= max(column, group) for row in rows):
        raise ValueError("a selected table column is missing")
    if group >= 0:
        key = lambda row: row[group]
        grouped = groupby(sorted(rows, key=key), key=key)
    else:
        grouped = [(None, rows)] if rows else []
    output = []
    if header is not None:
        if len(header) <= max(column, group):
            raise ValueError("a selected header column is missing")
        fields = [f"{operation}({header[column]})"]
        if group >= 0:
            fields.insert(0, f"GroupBy({header[group]})")
        output.append("\t".join(fields))
    for key, members in grouped:
        value = aggregate(operation, [row[column] for row in members], params["skip_missing"])
        output.append(value if key is None else key + "\t" + value)
    return "".join(row + "\n" for row in output).encode()
