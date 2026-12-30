"""Standard-library text and JSONL transformations, independent of stream transport."""

import json


def replace_text(lines, find, replacement):
    for line in lines:
        # Emit pieces so a repeated match cannot allocate one expanded line.
        for index, part in enumerate(line.split(find)):
            if index and replacement:
                yield replacement
            if part:
                yield part


def number_lines(lines, start, separator):
    for number, line in enumerate(lines, start):
        yield str(number) + separator
        yield line


def _reject_constant(value):
    raise ValueError('non-finite JSON constant: ' + value)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key: ' + key)
        result[key] = value
    return result


def project_jsonl(lines, fields, missing):
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
        if not isinstance(row, dict):
            raise ValueError('each JSONL value must be an object')
        if missing == 'error' and any(key not in row for key in fields):
            raise ValueError('JSON object is missing a selected field')
        selected = {key: row.get(key) for key in fields}
        yield json.dumps(selected, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n'
