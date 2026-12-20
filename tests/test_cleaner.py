"""Cleaner rules (docs/ARCHITECTURE.md §6). HTML snippets mirror patterns seen in the live help center."""

from kbsync.cleaner import clean, html_to_markdown
from kbsync.models import SourceArticle


def md(html: str) -> str:
    return html_to_markdown(html)


# rule 1 / 11 ---------------------------------------------------------------------------------------
def test_removes_scripts_styles_comments_and_nav():
    out = md("<nav>Menu</nav><script>x()</script><style>p{}</style><!-- c --><p>Body</p>")
    assert out == "Body\n"


# rule 2 --------------------------------------------------------------------------------------------
def test_unknown_placeholder_tag_kept_as_text():
    out = md('<p>Authorized with Microsoft as <your name="name"></your>.</p>')
    assert out == "Authorized with Microsoft as [your name].\n"


# rule 3 / 10 ---------------------------------------------------------------------------------------
def test_empty_anchor_targets_removed_but_links_preserved():
    html = (
        '<p><a name="Setup"></a></p><h2 id="h_01">Setup</h2>'
        '<p>See <a href="#Setup">setup</a>, <a href="/hc/en-us/articles/1">this</a>, '
        '<a href="https://example.com/x">that</a> and <a href="mailto:a@b.c">mail</a>.</p>'
    )
    out = md(html)
    assert out.startswith("## Setup\n")
    assert "[setup](#Setup)" in out
    assert "[this](/hc/en-us/articles/1)" in out  # relative link preserved verbatim
    assert "[that](https://example.com/x)" in out
    assert "[mail](mailto:a@b.c)" in out


def test_relative_image_preserved():
    assert md('<p><img src="/attachments/token/abc" alt=""></p>') == "![](/attachments/token/abc)\n"


# rule 4 --------------------------------------------------------------------------------------------
def test_one_column_note_table_becomes_labelled_blockquote():
    html = (
        "<table><tbody><tr><td><p><strong>NOTE</strong></p></td></tr>"
        "<tr><td>Files in Trash still count toward storage.</td></tr></tbody></table>"
    )
    assert md(html) == "> **NOTE**\n>\n> Files in Trash still count toward storage.\n"


def test_one_column_table_with_long_first_cell_has_no_label():
    long_text = "Note: OptiSync is only available on the Pro Plus plan and above for all users."
    out = md(f"<table><tr><td>{long_text}</td></tr></table>")
    assert out == f"> {long_text}\n"


def test_callout_keeps_lists_inside_quote():
    html = "<table><tr><td>TIP</td></tr><tr><td><ul><li>One</li><li>Two</li></ul></td></tr></table>"
    assert md(html) == "> **TIP**\n>\n> - One\n> - Two\n"


# rule 5 --------------------------------------------------------------------------------------------
def test_data_table_without_th_uses_first_row_as_header():
    html = (
        "<table><tbody><tr><td>Your Grafana</td><td>Token needed</td></tr>"
        "<tr><td>Grafana Cloud</td><td>Yes</td></tr></tbody></table>"
    )
    assert md(html) == "| Your Grafana | Token needed |\n|---|---|\n| Grafana Cloud | Yes |\n"


def test_table_cells_are_single_line_and_pipe_safe():
    html = (
        "<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody>"
        "<tr><td><p>x | y</p><p>second</p></td><td><a href='https://s.io'>link</a></td></tr>"
        "<tr><td>short</td></tr></tbody></table>"
    )
    out = md(html)
    assert "| x \\| y<br>second | [link](https://s.io) |" in out
    assert "| short |  |" in out  # ragged rows are padded


def test_images_in_table_cells_survive():
    html = (
        '<table><tr><th>EN</th><th>JP</th></tr><tr><td><img src="https://i/1" alt="en"></td>'
        '<td><img src="https://i/2" alt="jp"></td></tr></table>'
    )
    assert "| ![en](https://i/1) | ![jp](https://i/2) |" in md(html)


# rule 6 --------------------------------------------------------------------------------------------
def test_figure_image_keeps_alt_text():
    html = '<figure><img src="https://s/att/1" alt="Move to Trash dialog" width="624" height="389"></figure>'
    assert md(html) == "![Move to Trash dialog](https://s/att/1)\n"


# rules 7-8 -----------------------------------------------------------------------------------------
def test_youtube_nocookie_iframe_becomes_watch_link():
    out = md('<iframe src="//www.youtube-nocookie.com/embed/GyWZd10ure0?rel=0" width="560"></iframe>')
    assert out == "[▶ YouTube video](https://www.youtube.com/watch?v=GyWZd10ure0)\n"


def test_canva_and_video_embeds_become_links():
    out = md(
        '<iframe src="https://www.canva.com/design/DAG/view?embed" title="Remote"></iframe>'
        '<video><source src="https://cdn/x.mp4"></video>'
    )
    assert "[▶ Canva design: Remote](https://www.canva.com/design/DAG/view)" in out
    assert "[▶ Video](https://cdn/x.mp4)" in out


# rule 9 --------------------------------------------------------------------------------------------
def test_code_blocks_fenced_with_language_unless_auto():
    out = md(
        '<pre class="wysiwyg-code-block"><code class="language-auto">codex mcp login x\n</code></pre>'
        '<pre><code class="language-json">{"a": 1}</code></pre>'
    )
    assert "```\ncodex mcp login x\n```" in out
    assert '```json\n{"a": 1}\n```' in out


def test_angle_placeholders_escaped_in_text_but_not_in_code():
    out = md(
        "<p>Grant admin consent for &lt;your tenant&gt;</p><pre><code>key=&lt;your key&gt;</code></pre>"
        "<p>Use <code>&lt;id&gt;</code></p>"
    )
    assert "Grant admin consent for \\<your tenant>" in out
    assert "key=<your key>" in out
    assert "Use `<id>`" in out


# rule 12 / 13 --------------------------------------------------------------------------------------
def test_headings_are_plain_atx_and_images_moved_out():
    out = md(
        '<h2><strong><span style="color:#434343">Step 1</span></strong></h2>'
        '<h4><strong><img src="https://i/x"></strong></h4><p>Next</p>'
    )
    assert out == "## Step 1\n\n![](https://i/x)\n\nNext\n"


def test_whitespace_normalized_and_deterministic():
    html = "<p>A&nbsp;B\u200b</p><p><strong> </strong></p><p></p><p></p><p>C<br></p>"
    assert md(html) == "A B\n\nC\n"
    assert md(html) == md(html)


def test_br_at_end_of_link_leaves_no_backslash():
    assert md('<p><a href="https://x.io">https://x.io<br></a></p>') == "[https://x.io](https://x.io)\n"


# document ------------------------------------------------------------------------------------------
def _article(**kw) -> SourceArticle:
    base = dict(
        id="123",
        title="How to Add a YouTube Video",
        url="https://support.example.com/hc/a/123",
        body_html="<h1>How to Add a YouTube Video</h1><p>Body</p>",
        updated_at="2026-12-11T18:06:45Z",
        category="Apps",
        section="Media",
    )
    return SourceArticle(**{**base, **kw})


def test_clean_document_header_has_article_url_and_breadcrumb():
    out = clean(_article())
    assert out == (
        "# How to Add a YouTube Video\n\n"
        "Article URL: https://support.example.com/hc/a/123\n"
        "Category: Apps › Media\n"
        "Last updated: 2026-12-11\n\n---\n\n"
        "Body\n"  # duplicate H1 from the body is dropped
    )


def test_clean_document_without_breadcrumb():
    out = clean(_article(category=None, section=None))
    assert "Category:" not in out
