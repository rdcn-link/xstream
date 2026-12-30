"""Deterministic, memory-bounded subsets of Galaxy ImageJ and ImageMagick tools."""

from collections import Counter
import math
import random
import statistics
import struct
import zlib

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
MAX_EDGE = 512


def checked_size(width, height):
    if not 1 <= width <= MAX_EDGE or not 1 <= height <= MAX_EDGE:
        raise ValueError(f"image dimensions must be within 1–{MAX_EDGE} pixels")


def paeth(left, top, diagonal):
    point = left + top - diagonal
    nearby = (left, top, diagonal)
    return min(nearby, key=lambda value: abs(point - value))


def decode_png(data):
    if not data.startswith(PNG_HEADER):
        raise ValueError("expected a PNG image")
    offset = len(PNG_HEADER)
    width = height = 0
    compressed = bytearray()
    ended = False
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        stop = offset + 8 + size
        if stop + 4 > len(data):
            raise ValueError("truncated PNG chunk")
        payload = data[offset + 8:stop]
        crc, = struct.unpack_from(">I", data, stop)
        if zlib.crc32(kind + payload) != crc:
            raise ValueError("invalid PNG chunk checksum")
        if offset == len(PNG_HEADER) and kind != b"IHDR":
            raise ValueError("missing PNG header")
        if kind == b"IHDR":
            if offset != len(PNG_HEADER) or size != 13:
                raise ValueError("invalid PNG header")
            width, height, depth, color, mode, filtering, interlace = struct.unpack(">II5B", payload)
            checked_size(width, height)
            if (depth, color, mode, filtering, interlace) != (8, 0, 0, 0, 0):
                raise ValueError("expected an 8-bit noninterlaced grayscale PNG")
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            ended = not size and stop + 4 == len(data)
            break
        elif kind in {b"tRNS", b"acTL", b"fcTL", b"fdAT"} or not kind[0] & 32:
            raise ValueError("unsupported PNG transparency, animation or critical chunk")
        offset = stop + 4
    if not ended or not compressed:
        raise ValueError("incomplete PNG image")
    expected = (width + 1) * height
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(compressed, expected + 1)
    except zlib.error as error:
        raise ValueError("invalid PNG raster data") from error
    if len(raw) != expected or not decoder.eof or decoder.unused_data:
        raise ValueError("invalid PNG raster length")

    rows = []
    previous = bytes(width)
    for offset in range(0, len(raw), width + 1):
        kind = raw[offset]
        if kind > 4:
            raise ValueError("invalid PNG row filter")
        row = bytearray(raw[offset + 1:offset + 1 + width])
        if kind:
            for x in range(width):
                left, top = row[x - 1] if x else 0, previous[x]
                diagonal = previous[x - 1] if x else 0
                correction = (left, top, (left + top) // 2, paeth(left, top, diagonal))[kind - 1]
                row[x] = (row[x] + correction) & 255
        previous = bytes(row)
        rows.append(previous)
    return rows


def encode_png(rows):
    width, height = len(rows[0]), len(rows)
    checked_size(width, height)
    if any(len(row) != width for row in rows):
        raise ValueError("invalid raster shape")

    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">II5B", width, height, 8, 0, 0, 0, 0)
    raster = b"".join(b"\0" + row for row in rows)
    return PNG_HEADER + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raster, 6)) + chunk(b"IEND", b"")


def pixel(value):
    return max(0, min(255, math.floor(value + 0.5)))


def pointwise(rows, fn):
    return [bytes(pixel(fn(value)) for value in row) for row in rows]


POINT = {
    "add": lambda x, value: x + value,
    "subtract": lambda x, value: x - value,
    "multiply": lambda x, value: x * value,
    "divide": lambda x, value: x / value,
    "and": lambda x, value: x & value,
    "or": lambda x, value: x | value,
    "xor": lambda x, value: x ^ value,
    "min": lambda x, value: max(x, value),
    "max": lambda x, value: min(x, value),
    "gamma": lambda x, value: 255 * (x / 255) ** value,
    "set": lambda x, value: value,
    "log": lambda x, _: math.log(x) * 255 / math.log(255) if x else 0,
    "exp": lambda x, _: math.exp(x * math.log(255) / 255),
    "square": lambda x, _: x * x,
    "sqrt": lambda x, _: math.sqrt(x),
}


def neighbourhood(rows, radius):
    width, height = len(rows[0]), len(rows)
    for y in range(height):
        yield (
            [rows[max(0, min(height - 1, y + dy))][max(0, min(width - 1, x + dx))]
             for dy in range(-radius, radius + 1) for dx in range(-radius, radius + 1)]
            for x in range(width)
        )


def filter_pixels(rows, radius, fn):
    return [bytes(pixel(fn(samples)) for samples in group) for group in neighbourhood(rows, radius)]


def gaussian_filter(rows):
    kernel = (1, 2, 1, 2, 4, 2, 1, 2, 1)
    return filter_pixels(rows, 1, lambda v: sum(a * b for a, b in zip(v, kernel)) / 16)


def local_variance(values):
    mean = sum(values) / len(values)
    return sum(x * x for x in values) / len(values) - mean * mean


def neighbourhood_filter(rows, op, params):
    if op == "gaussian_blur":
        return gaussian_filter(rows)
    radius = params.get("radius", 1)
    if op == "unsharp_mask":
        blurred = gaussian_filter(rows)
        return [bytes(pixel(a + params["amount"] * (a - b)) for a, b in zip(row, smooth))
                for row, smooth in zip(rows, blurred)]
    if op == "top_hat":
        opened = filter_pixels(filter_pixels(rows, radius, min), radius, max)
        return [bytes(max(0, a - b) for a, b in zip(row, damped)) for row, damped in zip(rows, opened)]
    math_filters = {"mean": statistics.fmean, "median": statistics.median, "minimum": min,
                    "maximum": max, "variance": local_variance}
    if op in math_filters:
        return filter_pixels(rows, radius, math_filters[op])
    if op == "sharpen":
        return filter_pixels(rows, 1, lambda v: (12 * v[4] - sum(v) + v[4]) / 4)

    def magnitude(v):
        top, bottom = v[0] + 2 * v[1] + v[2], v[6] + 2 * v[7] + v[8]
        left, right = v[0] + 2 * v[3] + v[6], v[2] + 2 * v[5] + v[8]
        return math.hypot(right - left, bottom - top)

    if op == "edges":
        return filter_pixels(rows, 1, magnitude)
    raise ValueError("unknown image filter")


def geometry(rows, op, params):
    width, height = len(rows[0]), len(rows)
    if op == "flip":
        return list(reversed(rows))
    if op == "flop":
        return [row[::-1] for row in rows]
    if op == "rotate_90":
        return [bytes(column) for column in zip(*reversed(rows))]
    if op == "rotate_270":
        return [bytes(column) for column in reversed(list(zip(*rows)))]
    if op == "rotate_180":
        return [row[::-1] for row in reversed(rows)]
    if op == "resize":
        target_width = max(1, pixel_dimension(width * params["percent"] / 100))
        target_height = max(1, pixel_dimension(height * params["percent"] / 100))
        checked_size(target_width, target_height)
        columns = [(2 * x + 1) * width // (2 * target_width) for x in range(target_width)]
        return [bytes(rows[(2 * y + 1) * height // (2 * target_height)][x] for x in columns)
                for y in range(target_height)]
    if op == "trim":
        side, n = params["edge"], params["pixels"]
        return geometry(rows, "crop", dict(
            x=n if side == "west" else 0, y=n if side == "north" else 0,
            width=width - n if side in ("east", "west") else width,
            height=height - n if side in ("north", "south") else height))
    x, y, w, h = (params[p] for p in ("x", "y", "width", "height"))
    if w < 1 or h < 1 or x + w > width or y + h > height:
        raise ValueError("crop rectangle lies outside the image")
    return [row[x:x + w] for row in rows[y:y + h]]


def pixel_dimension(value):
    return math.floor(value + 0.5)


def tonal(rows, op, params):
    histogram = Counter(value for row in rows for value in row)
    count = sum(histogram.values())
    if op == "threshold_manual":
        return pointwise(rows, lambda x: 255 if params["low"] <= x <= params["high"] else 0)
    if op in ("threshold_mean", "threshold_otsu"):
        total = sum(x * n for x, n in histogram.items())
        threshold = total / count
        if op == "threshold_otsu":
            best = -1
            seen = weighted = 0
            for x in range(255):
                seen += histogram[x]
                weighted += x * histogram[x]
                if 0 < seen < count:
                    score = (weighted * count - total * seen) ** 2 / (seen * (count - seen))
                    if score > best:
                        best, threshold = score, x
        return pointwise(rows, lambda x: 255 if x > threshold else 0)
    lo, hi = min(histogram), max(histogram)
    if lo == hi:
        return rows
    if op == "stretch":
        return pointwise(rows, lambda x: (x - lo) * 255 / (hi - lo))
    count_min = histogram[lo]
    cumulative = 0
    table = {}
    for x in sorted(histogram):
        cumulative += histogram[x]
        table[x] = 255 * (cumulative - count_min) / (count - count_min)
    return pointwise(rows, table.__getitem__)


def noise(rows, op, params):
    rng = random.Random(params["seed"])
    if op == "gaussian_noise":
        return pointwise(rows, lambda x: x + rng.gauss(0, params["sigma"]))
    probability = params["probability"]
    def impulse(x):
        draw = rng.random()
        return 0 if draw < probability / 2 else 255 if draw < probability else x
    return pointwise(rows, impulse)


def compare(rows, other, op):
    if len(rows) != len(other) or len(rows[0]) != len(other[0]):
        raise ValueError("comparison requires images with the same dimensions")
    left, right = b"".join(rows), b"".join(other)
    error = [abs(a - b) for a, b in zip(left, right)]
    mse = statistics.fmean(x * x for x in error) / 255 ** 2
    if op == "ncc":
        a, b = statistics.fmean(left), statistics.fmean(right)
        numerator = math.fsum((x - a) * (y - b) for x, y in zip(left, right))
        denominator = math.sqrt(math.fsum((x - a) ** 2 for x in left) * math.fsum((y - b) ** 2 for y in right))
        value = numerator / denominator if denominator else "NA"
    elif op == "psnr":
        value = -10 * math.log10(mse) if mse else "inf"
    else:
        metrics = {"ae": lambda: sum(n != 0 for n in error), "mae": lambda: statistics.fmean(error) / 255,
                   "mse": lambda: mse, "pae": lambda: max(error) / 255, "rmse": lambda: math.sqrt(mse)}
        value = metrics[op]()
    formatted = value if isinstance(value, str) else format(value or 0, ".12g")
    return f"metric\tvalue\n{op.upper()}\t{formatted}\n".encode()


def execute(operation, inputs, params):
    rows = decode_png(inputs["source"])
    category, op = operation.split("/", 1)
    if category == "compare":
        return compare(rows, decode_png(inputs["reference"]), op)
    if category == "combine":
        other = decode_png(inputs["reference"])
        if op == "montage":
            left, right = len(rows[0]), len(other[0])
            checked_size(left + right, max(len(rows), len(other)))
            output = [(rows[y] if y < len(rows) else bytes(left)) +
                      (other[y] if y < len(other) else bytes(right))
                      for y in range(max(len(rows), len(other)))]
        else:
            if len(rows) != len(other) or len(rows[0]) != len(other[0]):
                raise ValueError("composite requires images with the same dimensions")
            weight = params["opacity"]
            output = [bytes(pixel((1 - weight) * a + weight * b) for a, b in zip(r1, r2))
                      for r1, r2 in zip(rows, other)]
        return encode_png(output)
    if category == "point":
        value = params.get("value")
        if op == "divide" and value == 0:
            raise ValueError("divisor must be positive")
        output = pointwise(rows, lambda x: POINT[op](x, value))
    elif category == "geometry":
        output = geometry(rows, op, params)
    elif category == "filter":
        output = neighbourhood_filter(rows, op, params)
    elif category == "tone":
        if op == "threshold_manual" and params["low"] > params["high"]:
            raise ValueError("minimum threshold exceeds maximum")
        output = tonal(rows, op, params)
    else:
        output = noise(rows, op, params)
    return encode_png(output)
