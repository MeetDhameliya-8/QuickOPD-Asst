"""OpenAI API summarisation of several in-memory PDFs for doctor review."""
from __future__ import annotations

import base64


def summarize_with_openai(files: list[tuple[str, bytes]], registration: str, page_count: int,
                          api_key: str, model: str = "gpt-4o") -> str:
    from openai import OpenAI
    from .clinical import build_prompt
    content = [{"type": "text", "text": build_prompt(registration, page_count, [name for name, _ in files])}]
    for name, data in files:
        encoded = base64.b64encode(data).decode()
        content.append({"type": "file", "file": {"filename": name, "file_data": f"data:application/pdf;base64,{encoded}"}})
    client = OpenAI(api_key=api_key, timeout=300)
    reply = client.chat.completions.create(model=model, messages=[{"role": "user", "content": content}],
                                           response_format={"type": "json_object"}, temperature=0)
    return reply.choices[0].message.content or ""
