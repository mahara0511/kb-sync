"""OptiBot: answer a question from the File Search store, with up to 3 cited article URLs.

Shared by the CLI (scripts/ask.py) and the Chat API (kbsync/api).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

MAX_CITATIONS = 3
DEFAULT_MODEL = "gemini-3.5-flash-lite"
_ARTICLE_URL = re.compile(r"Article URL:\s*(\S+)")


@dataclass
class Citation:
    title: str
    url: str


@dataclass
class Answer:
    text: str
    citations: list[Citation] = field(default_factory=list)


def _metadata(entries) -> dict:
    out = {}
    for m in entries or []:
        value = getattr(m, "string_value", None)
        if value is None:
            value = getattr(m, "numeric_value", None)
        out[getattr(m, "key", None)] = value
    return out


def extract_citations(response) -> list[Citation]:
    """Unique articles behind the grounding chunks, in retrieval order, at most 3."""
    seen, out = set(), []
    for candidate in getattr(response, "candidates", None) or []:
        meta = getattr(candidate, "grounding_metadata", None)
        for chunk in getattr(meta, "grounding_chunks", None) or []:
            ctx = getattr(chunk, "retrieved_context", None)
            if ctx is None:
                continue
            md = _metadata(getattr(ctx, "custom_metadata", None))
            url = md.get("url") or getattr(ctx, "uri", None)
            if not url:  # fall back to the breadcrumb inside the chunk text
                m = _ARTICLE_URL.search(getattr(ctx, "text", "") or "")
                url = m.group(1).rstrip("->").strip() if m else None
            if not url or url in seen:
                continue
            seen.add(url)
            out.append(Citation(title=md.get("title") or getattr(ctx, "title", None) or url, url=url))
            if len(out) == MAX_CITATIONS:
                return out
    return out


def finalize(text: str, citations: list[Citation]) -> Answer:
    """Guarantee the reply carries `Article URL:` lines (max 3), even if the model omitted them."""
    text = (text or "").strip()
    cited = _ARTICLE_URL.findall(text)
    if not cited and citations:
        text += "\n\n" + "\n".join(f"Article URL: {c.url}" for c in citations)
    return Answer(text=text, citations=citations)


def ask(
    client,
    store_name: str,
    question: str,
    model: str = DEFAULT_MODEL,
    history: list[tuple[str, str]] | None = None,
) -> Answer:
    """`history` = earlier turns as (role, text), role in {"user", "model"}, oldest first."""
    from google.genai import types

    contents = [types.Content(role=role, parts=[types.Part(text=text)]) for role, text in history or []]
    contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    response = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store_name], top_k=5))],
            temperature=0.2,
        ),
    )
    return finalize(response.text or "", extract_citations(response))
