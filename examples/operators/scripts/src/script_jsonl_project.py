"""Select top-level keys from JSONL objects, one bounded line at a time."""
from script_support import parameters, lines, infer, preview
from script_transforms import project_jsonl
from xstream_operator import run_operator


def validate(params):
    p = parameters(params, ('fields',), ('missing',))
    fields = p['fields']
    if (not isinstance(fields, list) or not 1 <= len(fields) <= 128
            or any(not isinstance(k, str) or not 1 <= len(k) <= 256 for k in fields)
            or len(set(fields)) != len(fields)):
        raise ValueError('fields must contain 1–128 unique nonempty keys, up to 256 characters each')
    if p.get('missing', 'null') not in ('null', 'error'):
        raise ValueError('missing must be null or error')
    return p


def process(ctx):
    p = validate(ctx.params)
    out = ctx.bytes_output('result', 'jsonl')
    for chunk in project_jsonl(lines(ctx.input('source')), p['fields'], p.get('missing', 'null')):
        out.write(chunk.encode('utf-8'))


def infer_outputs(inputs, params):
    return infer(inputs, params, validate, format='jsonl')


def preview_outputs(inputs, params, limits):
    return preview(process, inputs, params, limits)


if __name__ == '__main__':
    run_operator(process, infer_outputs, preview_outputs=preview_outputs)
