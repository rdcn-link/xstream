"""Bounded trailing and centered windows adapted from Galaxy's Pandas wrapper."""

from collections import defaultdict
import math
import statistics

from contract import MAX_OUTPUT, lines
from datamash import moments, numeric, quantile

COSINE = {
    "blackman": (0.42, -0.50, 0.08),
    "hamming": (0.54, -0.46),
    "blackmanharris": (0.35875, -0.48829, 0.14128, -0.01168),
    "nuttall": (0.3635819, -0.4891775, 0.1365995, -0.0106411),
}

STATISTICS = {
    "sum": math.fsum,
    "mean": statistics.fmean,
    "median": statistics.median,
    "min": min,
    "max": max,
    "std": statistics.stdev,
    "var": statistics.variance,
}
WINDOWS = {"triang", "bartlett", "parzen", "bohman", "barthann", *COSINE}


def weight(method, index, size):
    fractional = index / (size - 1)
    d = abs(2 * fractional - 1)
    if method in COSINE:
        return math.fsum(c * math.cos(2 * math.pi * k * fractional) for k, c in enumerate(COSINE[method]))
    if method == "triang":
        return 1 - d * (size - 1) / (size + size % 2)
    if method == "bartlett":
        return 1 - d
    if method == "parzen":
        u = d * (size - 1) / size
        return 1 - 6*u*u + 6*u**3 if u <= 0.5 else 2 * (1 - u)**3
    if method == "bohman":
        return (1 - d) * math.cos(math.pi * d) + math.sin(math.pi * d) / math.pi if d < 1 else 0.0
    return 0.62 - 0.24*d - 0.38 * math.cos(2 * math.pi * fractional)


def statistic(method, values, secondary, params):
    if method == "count":
        return sum(x is not None for x in values)
    if None in values:
        return None
    if method in STATISTICS:
        return STATISTICS[method](values)
    if method == "quantile":
        return quantile(values, params["quantile"])
    if method in ("skew", "kurt"):
        n = len(values)
        if n < (3 if method == "skew" else 4):
            return None
        if min(values) == max(values):
            return 0 if method == "skew" else -3
        return moments(values, "sskew" if method == "skew" else "skurt")
    if None in secondary:
        return None
    if method == "cov":
        return statistics.covariance(values, secondary)
    if min(values) == max(values) or min(secondary) == max(secondary):
        return None
    return statistics.correlation(values, secondary)


def calc(method, values, secondary, weights, params):
    if weights is None:
        return statistic(method, values, secondary, params)
    denominator = math.fsum(weights)
    if None in values or abs(denominator) < 1e-14:
        return None
    return math.fsum(v * w for v, w in zip(values, weights)) / denominator


def execute(method, inputs, params):
    rows = lines(inputs["source"])
    groups = defaultdict(list)
    result = ["NA"] * len(rows)
    window = params["window"]
    group, value, second = params["group_column"], params["value_column"], params.get("second_column", 0)
    last = max(group, value, second)
    for i, row in enumerate(rows):
        fields = row.split("\t", last)
        if len(fields) < last:
            raise ValueError("selected rolling column missing")
        x = fields[value - 1]
        w = fields[second - 1] if second else ""
        groups[fields[group - 1] if group else ""].append(
            (i, None if x in ("", "NA") else numeric(x), None if w in ("", "NA") else numeric(w))
        )
    lookback = window // 2 if params["center"] else window - 1
    weights = [weight(method, i, window) for i in range(window)] if method in WINDOWS else None
    for batch in groups.values():
        for start in range(len(batch) - window + 1):
            segment = batch[start:start + window]
            position = segment[lookback][0]
            val = calc(method, [r[1] for r in segment], [r[2] for r in segment], weights, params)
            if val is not None and val != "NA":
                if not math.isfinite(val):
                    raise ValueError("rolling statistic overflow")
                result[position] = format(val or 0, ".12g")
    output = bytearray()
    for row, v in zip(rows, result):
        data = (row + "\t" + v + "\n").encode()
        if len(output) + len(data) > MAX_OUTPUT:
            raise ValueError("rolling output exceeds 8 MiB")
        output.extend(data)
    return bytes(output)
