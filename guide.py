"""Render the project's player guide from its Markdown source."""

import re
from functools import lru_cache
from pathlib import Path

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / "documents" / "Спецификация и руководство" / "Руководство по обезвреживанию.md"
if not SOURCE.is_file():
    SOURCE = ROOT / "guide.md"
TEMPLATE = ROOT / "templates" / "guide.html"


def render_guide() -> str:
    return _render(SOURCE.stat().st_mtime_ns, TEMPLATE.stat().st_mtime_ns)


@lru_cache(maxsize=1)
def _render(_source_mtime: int, _template_mtime: int) -> str:
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")
    source = SOURCE.read_text(encoding="utf-8-sig")
    # The page supplies its own title and navigation.
    source = re.sub(r"\A# [^\n]+\n+", "", source, count=1)
    source = re.sub(r"^## Содержание\n.*?(?=^## )", "", source, count=1, flags=re.M | re.S)
    tokens = parser.parse(source)
    used_ids = set()
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            base = re.sub(r"[^\w]+", "-", tokens[i + 1].content.lower()).strip("-")
            slug, suffix = base, 2
            while slug in used_ids:
                slug = f"{base}-{suffix}"
                suffix += 1
            used_ids.add(slug)
            token.attrSet("id", slug)
        for child in token.children or ():
            if child.type == "image":
                child.attrSet("loading", "lazy")
                child.attrSet("decoding", "async")

    template = TEMPLATE.read_text(encoding="utf-8")
    return template.replace("<!-- GUIDE_CONTENT -->", parser.renderer.render(tokens, parser.options, {}), 1)
