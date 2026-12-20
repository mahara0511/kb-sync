from types import SimpleNamespace as NS

from kbsync.assistant import SYSTEM_PROMPT, Citation, extract_citations, finalize


def chunk(url=None, title=None, text=""):
    meta = [NS(key="url", string_value=url), NS(key="title", string_value=title)] if url else None
    return NS(retrieved_context=NS(custom_metadata=meta, title=None, uri=None, text=text))


def response(*chunks):
    return NS(candidates=[NS(grounding_metadata=NS(grounding_chunks=list(chunks)))])


def test_system_prompt_is_verbatim():
    assert SYSTEM_PROMPT.splitlines() == [
        "You are OptiBot, the customer-support bot for OptiSigns.com.",
        "• Tone: helpful, factual, concise.",
        "• Only answer using the uploaded docs.",
        "• Max 5 bullet points; else link to the doc.",
        '• Cite up to 3 "Article URL:" lines per reply.',
    ]


def test_citations_are_unique_ordered_and_capped_at_three():
    r = response(
        chunk("https://a", "A"),
        chunk("https://a", "A"),
        chunk("https://b", "B"),
        chunk("https://c", "C"),
        chunk("https://d", "D"),
    )
    assert [c.url for c in extract_citations(r)] == ["https://a", "https://b", "https://c"]


def test_citation_falls_back_to_breadcrumb_in_chunk_text():
    r = response(chunk(text="<!-- Article: T | Article URL: https://kb/a/1 -->\nstep 1"))
    assert extract_citations(r)[0].url == "https://kb/a/1"


def test_no_grounding_means_no_citations():
    assert extract_citations(NS(candidates=[NS(grounding_metadata=None)])) == []


def test_finalize_appends_article_urls_when_model_omitted_them():
    a = finalize("- Step one", [Citation("A", "https://a")])
    assert a.text.endswith("Article URL: https://a")
    b = finalize("- Step\nArticle URL: https://a", [Citation("A", "https://a")])
    assert b.text.count("Article URL:") == 1
