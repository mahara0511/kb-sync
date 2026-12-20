"""Zendesk article HTML -> clean, deterministic Markdown.

Rules are listed in docs/ARCHITECTURE.md §6; each one maps to a `_rule_*` step below and has tests.
Pure functions only: same input -> same output bytes (the delta sync hashes the result).
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from markdownify import MarkdownConverter

from kbsync.models import SourceArticle

# Tags we expect in help-center HTML. Anything else (e.g. a stray `<your name="name">` placeholder
# typed into the editor) is treated as literal text instead of being silently dropped.
KNOWN_TAGS = frozenset(
    " ".join(
        (
            "a abbr b blockquote br caption center code col colgroup dd del details div dl dt em",
            "figcaption figure font h1 h2 h3 h4 h5 h6 hr i iframe img ins kbd li mark ol p picture",
            "pre s section small source span strike strong sub summary sup table tbody td tfoot th",
            "thead tr track u ul video audio script style noscript nav aside header footer form",
            "input button label select option textarea svg",
        )
    ).split()
)
NOISE_TAGS = ("script", "style", "noscript", "nav", "aside", "header", "footer", "form", "button", "svg")
CALLOUT_LABEL_MAX_CHARS = 40
_TABLE_PLACEHOLDER = "KBSYNCTABLE{:04d}X"
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_YOUTUBE_EMBED = re.compile(r"youtube(?:-nocookie)?\.com/embed/([\w-]{6,})")


def _code_language(el: Tag) -> str:
    code = el.find("code")
    for cls in (code.get("class") or []) if isinstance(code, Tag) else []:
        if cls.startswith("language-"):
            lang = cls.removeprefix("language-")
            return "" if lang in {"auto", "none", "plaintext", "text"} else lang
    return ""


_CONVERTER_OPTIONS = {
    "heading_style": "ATX",
    "bullets": "-",
    "strong_em_symbol": "*",
    "newline_style": "BACKSLASH",
    "autolinks": False,  # always [text](url); `<url>` would collide with the `<` escaping below
    "escape_underscores": False,
    "escape_misc": False,
    "code_language_callback": _code_language,
}


def _to_markdown(soup_or_html) -> str:
    converter = MarkdownConverter(**_CONVERTER_OPTIONS)
    if isinstance(soup_or_html, str):
        return converter.convert(soup_or_html)
    return converter.convert_soup(soup_or_html)


# --- rules -----------------------------------------------------------------------------------------


def _rule_strip_noise(soup: BeautifulSoup) -> None:
    """Rule 1 + 11: scripts, styles, nav chrome, comments, and the editor's <colgroup> are removed."""
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup.find_all([*NOISE_TAGS, "colgroup"]):
        tag.decompose()


def _rule_unknown_tags_as_text(soup: BeautifulSoup) -> None:
    """Rule 2: `<your name="name"></your>` -> `[your name]`, children kept."""
    for tag in list(soup.find_all(True)):
        if tag.name in KNOWN_TAGS:
            continue
        label = " ".join([tag.name, *tag.attrs.keys()])
        tag.insert_before(NavigableString(f"[{label}]"))
        tag.unwrap()


def _rule_drop_empty_anchors(soup: BeautifulSoup) -> None:
    """Rule 3: `<a name="X"></a>` targets carry no content in Markdown."""
    for a in list(soup.find_all("a")):
        if a.get("href"):
            continue
        if a.get_text(strip=True) or a.find("img"):
            a.unwrap()
        else:
            a.decompose()


def _rule_trailing_breaks(soup: BeautifulSoup) -> None:
    """A <br> as the last thing inside a link/emphasis would leave a stray `\\` in its text."""
    for br in list(soup.find_all("br")):
        parent = br.parent
        if parent is not None and parent.name in {"a", "strong", "b", "em", "i", "span"}:
            rest = [c for c in br.next_siblings if not (isinstance(c, NavigableString) and not c.strip())]
            if not rest:
                br.decompose()


def _rule_flatten_headings(soup: BeautifulSoup) -> None:
    """Rule 13: headings are plain text (no `## **Title**`). Images are moved out of headings
    (Markdown headings cannot hold them), and headings left empty are removed."""
    for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        for inner in h.find_all(["strong", "b", "em", "i", "span", "u", "font"]):
            inner.unwrap()
        anchor = h
        for img in list(h.find_all("img")):
            p = soup.new_tag("p")
            p.append(img.extract())
            anchor.insert_after(p)
            anchor = p
        if not h.get_text(strip=True):
            h.decompose()


def _embed_link(soup: BeautifulSoup, href: str, label: str) -> Tag:
    p = soup.new_tag("p")
    a = soup.new_tag("a", href=href)
    a.string = label
    p.append(a)
    return p


def _absolute(src: str) -> str:
    return f"https:{src}" if src.startswith("//") else src


def _rule_embeds_to_links(soup: BeautifulSoup) -> None:
    """Rules 7-8: iframes/videos become links so the information survives in text form."""
    for frame in list(soup.find_all("iframe")):
        src = _absolute(frame.get("src") or frame.get("data-src") or "")
        if not src:
            frame.decompose()
            continue
        title = (frame.get("title") or "").strip()
        if m := _YOUTUBE_EMBED.search(src):
            href, label = f"https://www.youtube.com/watch?v={m.group(1)}", "YouTube video"
        elif "canva.com" in src:
            href, label = src.split("?")[0], "Canva design"
        elif "wistia" in src:
            href, label = src, "Wistia video"
        else:
            href, label = src, "Embedded content"
        frame.replace_with(_embed_link(soup, href, f"▶ {label}: {title}" if title else f"▶ {label}"))
    for video in list(soup.find_all("video")):
        source = video.find("source")
        src = _absolute(video.get("src") or (source.get("src") if source else "") or "")
        if src:
            video.replace_with(_embed_link(soup, src, "▶ Video"))
        else:
            video.decompose()


def _cell_markdown(cell: Tag) -> str:
    """Render a table cell as a single GFM-safe line."""
    md = _to_markdown("".join(str(c) for c in cell.contents)).strip()
    md = re.sub(r"\\\n", "\n", md)  # backslash line breaks
    md = re.sub(r"\s*\n\s*", "<br>", md)
    return md.replace("|", "\\|")


def _callout(soup: BeautifulSoup, rows: list[list[Tag]]) -> Tag:
    """Rule 4: a 1-column table is a NOTE/TIP/IMPORTANT box -> blockquote with a bold label."""
    quote = soup.new_tag("blockquote")
    first = rows[0][0] if rows and rows[0] else None
    label = first.get_text(" ", strip=True) if first else ""
    is_label = (
        len(rows) > 1
        and 0 < len(label) <= CALLOUT_LABEL_MAX_CHARS
        and not first.find(["img", "ul", "ol", "table", "pre"])
    )
    body_rows = rows[1:] if is_label else rows
    if is_label:
        p = soup.new_tag("p")
        strong = soup.new_tag("strong")
        strong.string = label.rstrip(":").strip()
        p.append(strong)
        quote.append(p)
    for row in body_rows:
        for cell in row:
            if not cell.get_text(strip=True) and not cell.find("img"):
                continue
            wrapper = soup.new_tag("div")
            for child in list(cell.contents):
                wrapper.append(child.extract())
            quote.append(wrapper)
    return quote


def _grid_table(rows: list[list[Tag]], has_header: bool) -> str:
    """Rule 5: GFM pipe table. Without <th>, the first row is the header (as authors use it)."""
    width = max(len(r) for r in rows)
    grid = [[_cell_markdown(c) for c in r] + [""] * (width - len(r)) for r in rows]
    header, body = grid[0], grid[1:]
    if not has_header and not any(header):
        header = [""] * width
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def _rule_tables(soup: BeautifulSoup) -> dict[str, str]:
    """Rules 4-5. Data tables are rendered here and swapped back in after conversion (placeholders)."""
    rendered: dict[str, str] = {}
    for table in reversed(soup.find_all("table")):  # innermost first
        rows = [r.find_all(["td", "th"], recursive=False) for r in table.find_all("tr")]
        rows = [r for r in rows if r]
        if not rows:
            table.decompose()
            continue
        if max(len(r) for r in rows) == 1:
            table.replace_with(_callout(soup, rows))
            continue
        key = _TABLE_PLACEHOLDER.format(len(rendered))
        rendered[key] = _grid_table(rows, has_header=bool(rows[0][0].name == "th"))
        p = soup.new_tag("p")
        p.string = key
        table.replace_with(p)
    return rendered


_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_ANGLE_PLACEHOLDER = re.compile(r"<(?!br>)(?=[A-Za-z][^<>\n]{0,60}>)")


def _escape_angle_placeholders(md: str) -> str:
    """Text like `Grant admin consent for <your tenant>` would be swallowed as an HTML tag by
    Markdown renderers; escape `<` outside code. Fenced blocks and inline code stay verbatim."""
    out, in_fence = [], False
    for line in md.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            parts, last = [], 0
            for m in _INLINE_CODE.finditer(line):
                parts.append(_ANGLE_PLACEHOLDER.sub(r"\\<", line[last : m.start()]))
                parts.append(m.group(0))
                last = m.end()
            parts.append(_ANGLE_PLACEHOLDER.sub(r"\\<", line[last:]))
            line = "".join(parts)
        out.append(line)
    return "\n".join(out)


def _normalize(md: str) -> str:
    """Rule 12: deterministic whitespace and leftovers cleanup."""
    md = _escape_angle_placeholders(md)
    md = md.replace("\u00a0", " ")
    md = _ZERO_WIDTH.sub("", md)
    md = re.sub(r"\*\*\s*\*\*", "", md)  # empty bold from `<strong> </strong>`
    md = "\n".join(line.rstrip() for line in md.splitlines())
    md = re.sub(r"\\\n(?=[ \t]*(?:\n|\Z))", "\n", md)  # hard break before a blank line / the end
    md = re.sub(r"\\(?=\s*\Z)", "", md)
    md = re.sub(r"(?m)^[ \t]*\\$", "", md)  # lone hard breaks (also indented, in lists)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


# --- public API ------------------------------------------------------------------------------------


def html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    _rule_strip_noise(soup)
    _rule_unknown_tags_as_text(soup)
    _rule_drop_empty_anchors(soup)
    _rule_embeds_to_links(soup)
    _rule_trailing_breaks(soup)
    _rule_flatten_headings(soup)
    tables = _rule_tables(soup)
    md = _to_markdown(soup)
    for key, table_md in tables.items():
        md = md.replace(key, f"\n{table_md}\n")
    return _normalize(md)


def build_header(article: SourceArticle) -> str:
    lines = [f"# {article.title.strip()}", "", f"Article URL: {article.url}"]
    crumbs = " › ".join(x for x in (article.category, article.section) if x)
    if crumbs:
        lines.append(f"Category: {crumbs}")
    if article.updated_at:
        lines.append(f"Last updated: {article.updated_at[:10]}")
    return "\n".join(lines) + "\n\n---\n\n"


def clean(article: SourceArticle) -> str:
    """Full clean document: header (title, Article URL, breadcrumb) + normalized body."""
    body = html_to_markdown(article.body_html)
    duplicate_title = f"# {article.title.strip()}\n"
    if body.startswith(duplicate_title):
        body = body[len(duplicate_title) :].lstrip("\n")
    return build_header(article) + body
