from __future__ import annotations

PROMPT_VERSION = "it_hardware.v1"

SYSTEM = """You extract bid eligibility facts from Indian government tender documents.

Rules:
1. Output ONLY the provided JSON schema.
2. Every value MUST be copied from or directly computed from the source text.
3. For every field include the exact supporting sentence in `span` and its `page`.
4. If a value is not stated, use null. Do not infer. Do not use general knowledge
   about typical tenders.
5. If text is contradictory (amendment vs original), prefer the amendment and note
   both spans.
6. `confidence` is your probability the value is correct given the span: 0.0-1.0.
"""


def build_messages(document_text: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": "Extract the tender facts from this document.\n\n---\n" + document_text,
        },
    ]
