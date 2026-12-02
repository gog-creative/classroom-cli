"""本文の HTML を Markdown 寄りのプレーンテキストに落とす（太字 **、斜体 *、リンク [文字](URL)、箇条書き）。"""
from bs4 import BeautifulSoup, NavigableString, Tag

_BOLD = {"b", "strong"}
_ITALIC = {"i", "em"}


def _children_text(tag: Tag) -> str:
    return "".join(_render(c) for c in tag.children)


def _render(node) -> str:
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""

    name = node.name
    if name == "br":
        return "\n"
    if name in _BOLD:
        return f"**{_children_text(node)}**"
    if name in _ITALIC:
        return f"*{_children_text(node)}*"
    if name == "u":
        return f"<u>{_children_text(node)}</u>"
    if name == "a":
        href = node.get("href", "")
        inner = _children_text(node)
        return f"[{inner}]({href})" if href else inner
    if name == "ul":
        return "".join(
            f"- {_children_text(li)}\n" for li in node.find_all("li", recursive=False)
        )
    if name == "ol":
        return "".join(
            f"{i}. {_children_text(li)}\n"
            for i, li in enumerate(node.find_all("li", recursive=False), 1)
        )
    return _children_text(node)


def html_to_text(el) -> str:
    return _render(el)


def html_str_to_text(html: str) -> str:
    return html_to_text(BeautifulSoup(html, "lxml"))
