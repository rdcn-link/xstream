"""Shared bytes-stream contract for the reviewed Galaxy adapters."""

import base64
import math

from xstream_operator import bounded_sample, descriptor, result, run_operator, sample_bytes

MAX_INPUT = 4 * 1024 * 1024
MAX_OUTPUT = 8 * 1024 * 1024
MAX_ROWS = 25000


def collect(chunks, limit=MAX_INPUT):
    data = bytearray()
    for chunk in chunks:
        if len(chunk) + len(data) > limit:
            raise ValueError(f"input exceeds {limit} bytes")
        data.extend(chunk)
    return bytes(data)


def text(data):
    decoded = data.decode("utf-8")
    if "\0" in decoded:
        raise ValueError("NUL characters are invalid in text")
    return decoded


def lines(data):
    rows = text(data).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if rows[-1] == "":
        rows.pop()
    if len(rows) > MAX_ROWS or any(len(row) > 65536 for row in rows):
        raise ValueError("too many rows or oversized text row")
    return rows


def validate(params, schema):
    if not isinstance(params, dict) or params.keys() - schema.keys():
        raise ValueError("unknown operator parameter")
    configured = {}
    for key, spec in schema.items():
        value = params.get(key, spec["default"])
        kind = spec["type"]
        if kind == "integer":
            valid = type(value) is int
        elif kind == "number":
            valid = type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)
        elif kind == "boolean":
            valid = type(value) is bool
        elif kind == "string":
            valid = isinstance(value, str) and len(value) <= spec.get("maxLength", 64)
        else:
            raise ValueError("unsupported parameter declaration")
        if not valid or kind in ("integer", "number") and not spec["minimum"] <= value <= spec["maximum"]:
            raise ValueError(f"invalid parameter: {key}")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"invalid parameter: {key}")
        configured[key] = value
    return configured


class Adapter:
    def __init__(self, operation, ports, format, schema, execute):
        self.operation = operation
        self.ports = set(ports)
        self.format = format
        self.schema = schema
        self.execute = execute

    def _check(self, inputs, params):
        if set(inputs) != self.ports:
            raise ValueError("incorrect input ports")
        return validate(params, self.schema)

    def _execute(self, inputs, params):
        output = self.execute(self.operation, inputs, params)
        if len(output) > MAX_OUTPUT:
            raise ValueError("result exceeds 8 MiB")
        return output

    def process(self, context):
        params = self._check(context.input_names, context.params)
        inputs = {name: collect(context.input(name).bytes()) for name in context.input_names}
        output = self._execute(inputs, params)
        writer = context.bytes_output("result", self.format)
        for offset in range(0, len(output), 65536):
            writer.write(output[offset:offset + 65536])

    def infer_outputs(self, inputs, params):
        self._check(inputs, params)
        if any(value["representations"] and "bytes" not in value["representations"] for value in inputs.values()):
            raise ValueError("expected a bytes input")
        return result({"result": descriptor(["bytes"], [self.format], certainty="known")})

    def preview_outputs(self, inputs, params, limits):
        params = self._check(inputs, params)
        samples = {}
        for name, value in inputs.items():
            sample = value.get("sample")
            if not sample or sample["representation"] != "bytes" or sample["truncated"]:
                return {}
            samples[name] = base64.b64decode(sample["data_base64"], validate=True)
        if any(len(data) > 4096 for data in samples.values()):
            return {}
        try:
            data = self._execute(samples, params)
        except ValueError:
            return {}
        sample = bounded_sample(sample_bytes(data, format=self.format), limits)
        return {"result": sample}

    def main(self):
        run_operator(self.process, self.infer_outputs, preview_outputs=self.preview_outputs)
