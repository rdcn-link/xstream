"""Grayscale image math, segmentation and measurements from Galaxy tools."""

from collections import deque
from itertools import accumulate
import math
import statistics

from images import decode_png, encode_png, filter_pixels, pixel, pointwise

BINARY = {
    "add": lambda a, b: a + b,
    "subtract": lambda a, b: a - b,
    "difference": lambda a, b: abs(a - b),
    "multiply": lambda a, b: a * b / 255,
    "divide": lambda a, b: 255 * a / b if b else (255 if a else 0),
    "minimum": min,
    "maximum": max,
    "and": lambda a, b: 255 * bool(a and b),
    "or": lambda a, b: 255 * bool(a or b),
    "equals": lambda a, b: 255 * (a == b),
}


def neighbours(x, y, width, height, connectivity):
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if (dx or dy) and (connectivity == 8 or not (dx and dy)):
                xx, yy = x + dx, y + dy
                if 0 <= xx < width and 0 <= yy < height:
                    yield xx, yy


def regions(rows, accept, connectivity):
    height, width = len(rows), len(rows[0])
    visited = set()
    for y, row in enumerate(rows):
        for x, value in enumerate(row):
            if not accept(value, value) or (x, y) in visited:
                continue
            points = []
            queue = deque([(x, y)])
            visited.add((x, y))
            while queue:
                cx, cy = queue.popleft()
                points.append((cx, cy))
                for xx, yy in neighbours(cx, cy, width, height, connectivity):
                    if (xx, yy) not in visited and accept(value, rows[yy][xx]):
                        visited.add((xx, yy))
                        queue.append((xx, yy))
            yield value, points


def raster_for(rows, points):
    output = [bytearray(len(row)) for row in rows]
    for x, y in points:
        output[y][x] = 255
    return [bytes(row) for row in output]


def peaks(rows, cutoff):
    height, width = len(rows), len(rows[0])
    for value, group in regions(rows, lambda a, b: a >= cutoff and a == b, 8):
        adjacent = (rows[yy][xx] for x, y in group for xx, yy in neighbours(x, y, width, height, 8))
        if all(other <= value for other in adjacent):
            x, y = group[0]
            yield x, y, value


def binary(rows):
    if any(value not in (0, 255) for row in rows for value in row):
        raise ValueError("expected a binary mask with values 0 or 255")
    return rows


def particles(rows, min_area, connectivity):
    for _, group in regions(binary(rows), lambda a, b: bool(b), connectivity):
        if len(group) >= min_area:
            yield group


def distance_line(values):
    sites = []
    boundaries = []
    for index, value in enumerate(values):
        if not math.isfinite(value):
            continue
        while sites:
            last = sites[-1]
            boundary = (value + index*index - values[last] - last*last) / (2*(index - last))
            if boundary > boundaries[-1]:
                break
            sites.pop()
            boundaries.pop()
        if not sites:
            boundary = -math.inf
        sites.append(index)
        boundaries.append(boundary)
    if not sites:
        return [math.inf] * len(values)
    result = []
    position = 0
    for i in range(len(values)):
        while position + 1 < len(sites) and boundaries[position + 1] < i:
            position += 1
        site = sites[position]
        result.append((i - site)**2 + values[site])
    return result


def distance(rows):
    if not any(0 in row for row in binary(rows)):
        raise ValueError("distance map requires at least one background pixel")
    horizontal = [distance_line([math.inf if x else 0 for x in row]) for row in rows]
    vertical = [distance_line(column) for column in zip(*horizontal)]
    return [bytes(pixel(math.sqrt(d)) for d in row) for row in zip(*vertical)]


def threshold(rows, method):
    counts = [0] * 256
    for row in rows:
        for value in row:
            counts[value] += 1
    n = sum(counts)
    mass = [count / n for count in counts]
    cumulative = list(accumulate(mass))
    if method == "percentile":
        return min(range(256), key=lambda t: abs(cumulative[t] - 0.5))
    first = next(i for i, count in enumerate(counts) if count)
    last = max(i for i, count in enumerate(counts) if count)
    if first == last:
        return first
    best_score, cut = -math.inf, first
    if method == "max_entropy":
        entropy = list(accumulate(-p * math.log(p) if p else 0 for p in mass))
        for t in range(first, last):
            low, high = cumulative[t], 1 - cumulative[t]
            score = entropy[t] / low + (entropy[-1] - entropy[t]) / high + math.log(low*high)
            if score > best_score + 1e-12:
                best_score, cut = score, t
    else:
        squares = list(accumulate(p*p for p in mass))
        for t in range(first, last):
            low, high = cumulative[t], 1 - cumulative[t]
            metric = squares[t] * (squares[-1] - squares[t])
            if metric <= 0 or low * high <= 0:
                continue
            score = -math.log(metric) + 2 * math.log(low * high)
            if score > best_score + 1e-12:
                best_score, cut = score, t
    return cut


def execute(operation, inputs, params):
    category, name = operation.split("/", 1)
    rows = decode_png(inputs["source"])
    width, height = len(rows[0]), len(rows)
    if category == "pair":
        other = decode_png(inputs["reference"])
        if len(other) != height or len(other[0]) != width:
            raise ValueError("both images must have the same dimensions")
        op = ((lambda a, b: a if bool(b) != params["invert"] else 0)
              if name == "mask" else BINARY[name])
        return encode_png([bytes(pixel(op(a, b)) for a, b in zip(r, s)) for r, s in zip(rows, other)])
    if category == "unary":
        if name == "log_legacy":
            return "".join("\t".join(format(math.log2(v / 255), ".12g") if v else "-inf" for v in row) + "\n"
                           for row in rows).encode()
        function = {"invert": lambda v: 255-v, "not": lambda v: 255*(v==0),
                    "log_2": lambda v: 255*math.log2(1+v/255)}[name]
        return encode_png(pointwise(rows, function))
    if category == "peak":
        points = list(peaks(rows, params["minimum"]))
        if name == "count":
            return f"count\n{len(points)}\n".encode()
        if name == "coordinates":
            return ("x\ty\tvalue\n" + "".join(f"{x}\t{y}\t{v}\n" for x, y, v in points)).encode()
        return encode_png(raster_for(rows, ((x, y) for x, y, _ in points)))
    if category == "particles":
        objects = list(particles(rows, params["min_area"], params["connectivity"]))
        if name == "measure":
            result = ["particle\tarea\tcenter_x\tcenter_y\n"]
            for index, item in enumerate(objects, 1):
                x, y = zip(*item)
                result.append(f"{index}\t{len(item)}\t{statistics.fmean(x):.12g}\t{statistics.fmean(y):.12g}\n")
            return "".join(result).encode()
        if name == "outlines":
            def inner(x, y):
                surrounding = list(neighbours(x, y, width, height, 4))
                return len(surrounding) == 4 and all(rows[yy][xx] for xx, yy in surrounding)
            points = ((x, y) for item in objects for x, y in item if not inner(x, y))
        else:
            points = (point for item in objects for point in item)
        return encode_png(raster_for(rows, points))
    if category == "threshold":
        cutoff = threshold(rows, name)
        return encode_png(pointwise(rows, lambda value: 255 if value > cutoff else 0))
    if name == "edm":
        return encode_png(distance(rows))
    radius = params["radius"]
    center = (2 * radius + 1)**2 // 2
    direction = 1 if params["bright"] else -1

    def replace(values):
        median = statistics.median(values)
        old = values[center]
        return median if (old - median) * direction > params["difference"] else old

    return encode_png(filter_pixels(rows, radius, replace))
