"""Run a fixed filter from the reviewed Galaxy jq wrapper."""

import json
import selectors
import subprocess
import time

from contract import MAX_OUTPUT, text

JQ = "/opt/galaxy/bin/jq"


def execute(program, inputs, params):
    source = inputs["source"]
    text(source)
    if len(source) > 1024 * 1024:
        raise ValueError("jq input exceeds 1 MiB")
    if "path" in params:
        path = json.loads(params["path"])
        if not isinstance(path, list) or len(path) > 16 or any(
            not (type(part) is int and -25000 <= part <= 25000 or isinstance(part, str) and len(part) <= 128)
            for part in path
        ):
            raise ValueError("path requires up to 16 bounded string keys and integer indices")
    command = [JQ, "-c", "-L", "/opt/galaxy/empty"]
    for name, value in params.items():
        command.extend(["--argjson", name, json.dumps(value, ensure_ascii=True)])
    command.extend(["--", program])
    output = bytearray()
    diagnostic = bytearray()
    data = memoryview(source)
    deadline = time.monotonic() + 8
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={"LC_ALL": "C.UTF-8"}) as process:
        try:
            with selectors.DefaultSelector() as selector:
                if data:
                    selector.register(process.stdin, selectors.EVENT_WRITE, "input")
                else:
                    process.stdin.close()
                selector.register(process.stdout, selectors.EVENT_READ, output)
                selector.register(process.stderr, selectors.EVENT_READ, diagnostic)
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError("jq execution exceeded eight seconds")
                    for key, _ in selector.select(remaining):
                        if key.data == "input":
                            try:
                                count = process.stdin.write(data[:4096])
                                process.stdin.flush()
                                data = data[count:]
                            except BrokenPipeError:
                                data = data[len(data):]
                            if not data:
                                selector.unregister(process.stdin)
                                process.stdin.close()
                        else:
                            chunk = key.fileobj.read1(16384)
                            if not chunk:
                                selector.unregister(key.fileobj)
                                continue
                            limit = MAX_OUTPUT if key.data is output else 8192
                            if len(key.data) + len(chunk) > limit:
                                raise ValueError("jq output or diagnostics exceed the adapter limit")
                            key.data.extend(chunk)
            if process.wait(timeout=max(0.1, deadline - time.monotonic())) != 0:
                raise ValueError("jq rejected this input: " + diagnostic.decode(errors="replace").strip()[:512])
        finally:
            if process.poll() is None:
                process.kill()
    return bytes(output)
