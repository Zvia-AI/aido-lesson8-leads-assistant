"""The Hebrew, right-to-left UI (spec.md, section 7, test 18) and the sanitizing of replies.

These are static checks on static/: pytest has no browser. The look in a real
browser, on a computer and at phone width, is checked by eye.
"""
import json
import re
from html.parser import HTMLParser

import pytest
from sqlalchemy.orm import Session

from app.config import ROOT
from app.db import init_db, make_engine
from app.tools import registry

INDEX = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
LATIN = re.compile(r"[A-Za-z]")
HEBREW = re.compile(r"[֐-׿]")
PALETTE = {"page": "#F7F3F8", "line": "#E9DFEC", "card": "#FFFFFF", "text": "#5E5266",
           "heading": "#6B4A7E", "button": "#7C5A92", "gold": "#C9A355"}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.texts, self._skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._skip += tag in ("script", "style")
        for name in ("placeholder", "aria-label", "title", "alt"):
            if dict(attrs).get(name):
                self.texts.append(dict(attrs)[name])

    def handle_endtag(self, tag):
        self._skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.texts.append(data.strip())


PAGE = _Page()
PAGE.feed(INDEX)


def _tag(tag_name, **attrs):
    return [a for t, a in PAGE.tags if t == tag_name and all(a.get(k) == v for k, v in attrs.items())]


def test_page_is_hebrew_and_right_to_left():
    [html] = _tag("html")
    assert html == {"lang": "he", "dir": "rtl"}
    assert _tag("textarea")[0]["dir"] == "rtl"


def test_every_visible_text_on_the_page_is_hebrew():
    english = [t for t in PAGE.texts if LATIN.search(t)]
    assert english == []
    assert all(HEBREW.search(t) or not t.strip("+ ") for t in PAGE.texts)


def test_no_english_ui_strings_left_in_the_script():
    for old in ("Sign in", "New chat", ">Send", "**Error", "thinking", "using ", "signed in as", "Ask about",
                '"You"', '"Leads Assistant"', "Please sign in", "Something went wrong", "BOT"):
        assert old not in JS, old
    for literal in re.findall(r'textContent\s*=\s*"([^"]*)"', JS):
        assert not literal or HEBREW.search(literal), literal


def test_no_template_names_left():
    for text in (INDEX, JS, CSS):
        assert "Dana" not in text


def test_font_is_heebo():
    assert any("family=Heebo" in a.get("href", "") for a in _tag("link", rel="stylesheet"))
    assert re.search(r'--font:\s*"Heebo"', CSS)


def test_works_at_phone_width():
    assert _tag("meta", name="viewport")[0]["content"] == "width=device-width, initial-scale=1"
    assert "@media (max-width: 760px)" in CSS


@pytest.mark.parametrize("lib, version", [("dompurify", "3.5.2"), ("marked", "12.0.2")])
def test_libraries_are_pinned_with_an_integrity_hash(lib, version):
    [script] = [a for t, a in PAGE.tags if t == "script" and f"/{lib}/" in a.get("src", "")]
    assert f"/{lib}/{version}/" in script["src"]
    assert re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", script["integrity"])
    assert script["crossorigin"] == "anonymous"


def test_every_rendered_reply_goes_through_dompurify():
    assignments = re.findall(r"innerHTML\s*=\s*([^;]+);", JS)
    assert assignments and set(assignments) <= {'""', "toHtml(md)"}
    assert "DOMPurify.sanitize(marked.parse(" in JS
    # Without the sanitizer the reply is shown as plain text, never as HTML.
    assert "el.textContent = md" in JS


def test_html_inside_markdown_is_escaped_to_text():
    assert re.search(r"renderer\.html\s*=\s*\(html\)\s*=>\s*escapeHtml\(", JS)
    assert "marked.parse(md, { breaks: true, gfm: true, renderer })" in JS


def test_user_text_and_names_are_set_as_text():
    assert "body.textContent = text" in JS
    assert "author.textContent" in JS and "b.textContent = c.title" in JS


def test_html_in_a_lead_name_is_kept_as_text_by_the_tools(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'xss.db'}")
    init_db(engine)
    name = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
    with Session(engine) as db:
        added = json.loads(registry.execute("add_lead", {"name": name, "phone": "054-765-4321",
                                                         "service_type": "יום קניות מרוכז",
                                                         "property_type": "שיפוץ כולל"}, db))
        assert added["lead"]["name"] == name  # stored as written; the browser escapes it
        listed = json.loads(registry.execute("query_leads", {"metric": "list", "stage": "פנייה חדשה"}, db))
    engine.dispose()
    assert name in [lead["name"] for lead in listed["leads"]]


# ---------- the look ----------

def _var(name: str) -> str:
    return re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", CSS).group(1).upper()


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_palette_is_the_dashboard_palette():
    assert {name: _var(name) for name in PALETTE} == PALETTE


@pytest.mark.parametrize("fg, bg", [
    ("text", "page"), ("text", "card"), ("text", "line"),
    ("heading", "page"), ("heading", "card"), ("heading", "line"),
    ("error", "page"), ("error", "card"), ("error", "line"),
    ("button", "page"), ("button", "card"),
])
def test_text_contrast_is_at_least_4_5(fg, bg):
    assert _contrast(_var(fg), _var(bg)) >= 4.5


def test_white_on_buttons_is_at_least_4_5():
    assert _contrast("#FFFFFF", _var("button")) >= 4.5


def test_gold_is_an_accent_never_text():
    assert not re.search(r"(?<![-\w])color:\s*var\(--gold\)", CSS)


def test_calm_look_no_gradients_or_neon():
    assert "gradient" not in CSS.lower()
    for neon in ("#FF2E88", "#00E5FF", "#B6FF00", "#A855F7", "#FF8A00"):
        assert neon.lower() not in CSS.lower()
    colors = {c.upper() for c in re.findall(r"#[0-9A-Fa-f]{6}\b", CSS)}
    assert colors <= set(PALETTE.values()) | {_var("error")}


def test_layout_uses_logical_sides_for_right_to_left():
    assert not re.search(r"(margin|padding|border)-(left|right)|text-align:\s*(left|right)|\b(left|right):", CSS)


def test_server_errors_are_hebrew(client):
    client.cookies.clear()
    r = client.post("/api/login", json={"name": "tester", "password": "wrong"})
    assert r.status_code == 401 and HEBREW.search(r.json()["detail"])
    r = client.get("/api/conversations")
    assert r.status_code == 401 and HEBREW.search(r.json()["detail"])
    r = client.post("/api/login", json={"name": "<b>", "password": "test-pass"})
    assert r.status_code == 400 and HEBREW.search(r.json()["detail"])


# ---------- scrolling, the column and dates (issue 19) ----------

def _node(script: str) -> str:
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    return subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _js_const(name: str) -> str:
    return re.search(rf"const {name} = (/.+/g?);", JS).group(1)


def test_streamed_text_and_chips_keep_the_newest_text_in_view():
    for event_code in ("follow(() => renderInto(body, full))", "follow(() => toolChip(meta, ev))",
                       "follow(() => usageChip(meta, ev))", "follow(() => showError(ev.message))"):
        assert event_code in JS
    # The stream itself never jumps to the bottom without asking first.
    stream = JS.split("const reader = res.body.getReader()", 1)[1].split("loadConversationsQuiet", 1)[0]
    assert "scrollDown()" not in stream


def test_a_reader_who_scrolled_up_is_not_pulled_back():
    assert "function follow(change) { const pinned = nearBottom(); change(); if (pinned) scrollDown(); }" in JS
    assert "m.scrollHeight - m.scrollTop - m.clientHeight <= FOLLOW_SLACK" in JS
    assert 0 < int(re.search(r"const FOLLOW_SLACK = (\d+);", JS).group(1)) <= 80


def test_conversation_and_composer_share_one_centered_column():
    assert re.search(r"--column:\s*820px", CSS)
    centered = "max(24px, calc((100% - var(--column)) / 2))"
    assert f".messages {{ flex: 1; overflow-y: auto; padding: 20px {centered} 8px;" in CSS
    assert f".composer {{ display: flex; gap: 10px; align-items: flex-end; padding: 12px {centered} 20px; }}" in CSS


def test_phone_width_uses_the_full_width():
    phone = CSS.split("@media (max-width: 760px)", 1)[1]
    assert ".messages { padding: 14px 12px 6px; }" in phone
    assert ".composer { padding: 10px 12px 14px; }" in phone


def test_iso_dates_in_replies_are_shown_as_dd_mm_yyyy():
    assert "md = displayDates(md);" in JS
    out = _node(f"const R = {_js_const('ISO_DATE')}; "
                "process.stdout.write(['בין 2026-11-01 ל-2026-11-30', 'טלפון 050-123-4567', '2026-13-01', 'v2026-11-01x']"
                ".map(t => t.replace(R, '$3/$2/$1')).join('|'))")
    assert out == "בין 01/11/2026 ל-30/11/2026|טלפון 050-123-4567|2026-13-01|v2026-11-01x"


def test_a_shown_date_keeps_its_order_inside_hebrew():
    out = _node(f"const R = {_js_const('LTR_RUN')}; process.stdout.write(String('נכנס ב-27/12/2026 היום'.match(R)[0]))")
    assert out == "27/12/2026"
