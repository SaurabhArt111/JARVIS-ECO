# -*- coding: utf-8 -*-
"""A small, safe Markdown -> Qt rich text converter for chat answers (main chat and the island).

Supported: **bold**, *italic* / _italic_, `code`, ``` code blocks ```, # / ## / ### headings, "- " / "* " / "• " bullets, "1." numbered lists,
> quotes, [links](https://...) and bare https:// links. Everything else is shown as text (all input is HTML-escaped first, so an answer can
never inject markup).
"""
import html
import re


def _inline(t: str, pal: dict) -> str:
    acc = pal.get("accent", "#0A84FF")
    code_bg = pal.get("bg2", pal.get("panel2", "#202024"))
    t = re.sub(r"`([^`\n]+)`", lambda m: f'<span style="font-family:Consolas,monospace;background:{code_bg};">&nbsp;{m.group(1)}&nbsp;</span>', t)
    t = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", rf'<a style="color:{acc}" href="\2">\1</a>', t)
    t = re.sub(r'(?<!href=")(?<!">)(https?://[^\s<)"]+)', rf'<a style="color:{acc}" href="\1">\1</a>', t)
    t = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"__(?=\S)(.+?)(?<=\S)__", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", t)
    t = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"<i>\1</i>", t)
    return t


def to_html(text: str, pal: dict = None) -> str:
    """Markdown-ish text -> HTML for a QLabel with Qt.RichText."""
    pal = pal or {}
    muted = pal.get("muted", "#8E8E96")
    code_bg = pal.get("bg2", pal.get("panel2", "#202024"))
    src = html.escape(text or "")
    blocks = []

    def keep_code(m):
        blocks.append(m.group(1))
        return f"\x00{len(blocks) - 1}\x00"
    src = re.sub(r"```[\w+-]*\n?(.*?)```", keep_code, src, flags=re.S)
    out, lst = [], None                                   # lst = "ul" | "ol" | None

    def close():
        nonlocal lst
        if lst:
            out.append(f"</{lst}>")
            lst = None
    for line in src.split("\n"):
        s = line.strip()
        m_code = re.fullmatch(r"\x00(\d+)\x00", s)
        if m_code:
            close()
            out.append(f'<pre style="background:{code_bg};padding:8px;font-family:Consolas,monospace;">{blocks[int(m_code.group(1))].rstrip()}</pre>')
            continue
        h = re.match(r"^(#{1,3})\s+(.*)$", s)
        b = re.match(r"^(?:[-*•]|•)\s+(.*)$", s)
        n = re.match(r"^(\d{1,3})[.)]\s+(.*)$", s)
        q = re.match(r"^&gt;\s?(.*)$", s)
        if h:
            close()
            size = {1: "125%", 2: "115%", 3: "105%"}[len(h.group(1))]
            out.append(f'<div style="font-weight:600;font-size:{size};margin-top:4px;">{_inline(h.group(2), pal)}</div>')
        elif b:
            if lst != "ul":
                close(); out.append('<ul style="margin-top:2px;margin-bottom:2px;-qt-list-indent:1;">'); lst = "ul"
            out.append(f"<li>{_inline(b.group(1), pal)}</li>")
        elif n:
            if lst != "ol":
                close(); out.append(f'<ol start="{int(n.group(1))}" style="margin-top:2px;margin-bottom:2px;-qt-list-indent:1;">'); lst = "ol"
            out.append(f"<li>{_inline(n.group(2), pal)}</li>")
        elif q:
            close()
            out.append(f'<div style="color:{muted};margin-left:10px;">{_inline(q.group(1), pal)}</div>')
        elif not s:
            close()
            out.append("<div style='margin-top:4px;'></div>")
        else:
            close()
            out.append(f"<div>{_inline(line, pal)}</div>")
    close()
    while out and out[-1] == "<div style='margin-top:4px;'></div>":
        out.pop()
    return "".join(out)


def plain(text: str) -> str:
    """Markdown symbols removed (for places that can only show plain text)."""
    t = re.sub(r"```[\w+-]*\n?(.*?)```", r"\1", text or "", flags=re.S)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", t)
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), t)
    t = re.sub(r"(?m)^#{1,3}\s+", "", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    return t
