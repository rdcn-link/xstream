#!/usr/local/bin/python
"""Optional model adapter. Install as /usr/local/bin/rag-generate in the runtime."""

import json
import sys

from llama_cpp import Llama


def main():
    request = json.load(sys.stdin)
    model = Llama(model_path="/opt/rag/model.gguf", n_ctx=8192, verbose=False)
    completion = model.create_chat_completion(
        messages=[
            {"role": "system", "content": request["instruction"]},
            {"role": "user", "content": json.dumps({
                "question": request["question"], "evidence": request["evidence"],
            }, ensure_ascii=False)},
        ],
        response_format={"type": "json_object"},
        temperature=0,
        max_tokens=512,
    )
    print(completion["choices"][0]["message"]["content"])


if __name__ == "__main__":
    main()
