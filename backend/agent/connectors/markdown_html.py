"""
Markdown to HTML for a post. A small converter for what a draft holds: headings, paragraphs, lists, code, bold, italic and links.
Every piece of text is escaped, and a raw HTML tag in the draft is shown as text, so a draft can not put a script in a post.
Only http, https and site relative addresses are kept in links.
"""

import html
import re

_SAFE_LINK = re.compile(r"^(https?://|/)", re.I)


def _inline(text: str) -> str:
    out, index = [], 0
    while index < len(text):
        rest = text[index:]
        if (m := re.match(r"\*\*([^*]+)\*\*", rest)) or (m := re.match(r"__([^_]+)__", rest)):
            out.append(f"<strong>{html.escape(m.group(1))}</strong>")
        elif m := re.match(r"`([^`]+)`", rest):
            out.append(f"<code>{html.escape(m.group(1))}</code>")
        elif m := re.match(r"\*([^*\s][^*]*)\*", rest):
            out.append(f"<em>{html.escape(m.group(1))}</em>")
        elif m := re.match(r"\[([^\]]+)\]\(([^)\s]+)\)", rest):
            label = html.escape(m.group(1))
            out.append(f'<a href="{html.escape(m.group(2), quote=True)}">{label}</a>' if _SAFE_LINK.match(m.group(2)) else label)
        else:
            out.append(html.escape(text[index]))
            index += 1
            continue
        index += len(m.group(0))
    return "".join(out)


def to_html(markdown: str) -> str:
    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    html_parts: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []
    list_tag = ""
    code: list[str] | None = None

    def end_paragraph():
        if paragraph:
            html_parts.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def end_list():
        nonlocal list_tag
        if items:
            html_parts.append(f"<{list_tag}>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + f"</{list_tag}>")
            items.clear()
        list_tag = ""

    for line in lines:
        if code is not None:
            if line.startswith("```"):
                html_parts.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
                code = None
            else:
                code.append(line)
            continue
        if line.startswith("```"):
            end_paragraph(); end_list()
            code = []
        elif m := re.match(r"^(#{1,6})\s+(.*)$", line):
            end_paragraph(); end_list()
            level = len(m.group(1))
            html_parts.append(f"<h{level}>{_inline(m.group(2).strip())}</h{level}>")
        elif re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            end_paragraph(); end_list()
            html_parts.append("<hr />")
        elif m := re.match(r"^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$", line):
            end_paragraph()
            tag = "ol" if m.group(1) else "ul"
            if list_tag and list_tag != tag:
                end_list()
            list_tag = tag
            items.append(m.group(2).strip())
        elif not line.strip():
            end_paragraph(); end_list()
        else:
            end_list()
            paragraph.append(line.strip())
    if code is not None:
        html_parts.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
    end_paragraph(); end_list()
    return "\n".join(html_parts)
