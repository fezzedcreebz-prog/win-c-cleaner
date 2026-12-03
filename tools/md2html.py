"""
md2html.py — 把仓库里的 Markdown 文档合成一个可读的 HTML

为什么需要：有人没装 Markdown 编辑器，双击 md 只会看到一堆符号。
跑一下这个脚本，生成 docs/preview.html，双击就能用浏览器看。

用法：
    python tools/md2html.py
    python tools/md2html.py --out docs/preview.html

只支持本仓库用到的 Markdown 子集：标题、列表、表格、代码块、引用、粗体、行内代码、链接。
不引第三方库。
"""

from __future__ import annotations

import argparse
import html
import os
import re

# 控制台编码兜底（同 common.py）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DOCS = [
    ("README.md", "给用户看"),
    ("SKILL.md", "给 AI 助手看"),
    ("SAFETY-RULES.md", "安全规则"),
    ("ENGINEERING.md", "工程纪律"),
    ("GUIDE-FOR-AI.md", "AI 操作细则"),
    ("docs/case-study.md", "案例复盘"),
    ("docs/limits.md", "有效范围"),
    ("docs/red-team-report.md", "红队测试报告"),
    ("CHANGELOG.md", "变更记录"),
]

STYLE = """
:root { color-scheme: light dark; }
body {
  max-width: 900px; margin: 0 auto; padding: 32px 20px 80px;
  font: 16px/1.75 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
  color: #1b1b1f; background: #fdfdfd;
}
nav { position: sticky; top: 0; background: #fdfdfdf2; backdrop-filter: blur(6px);
      border-bottom: 1px solid #e6e6e6; padding: 10px 0; margin-bottom: 24px; }
nav a { margin-right: 14px; font-size: 14px; color: #2563eb; text-decoration: none; }
h1 { font-size: 26px; border-bottom: 2px solid #eee; padding-bottom: 8px; margin-top: 48px; }
h2 { font-size: 20px; margin-top: 32px; }
h3 { font-size: 17px; margin-top: 24px; color: #333; }
code { background: #f2f3f5; padding: 1px 5px; border-radius: 4px; font-size: 13px; }
pre { background: #f6f8fa; padding: 14px; border-radius: 8px; overflow-x: auto; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 14px 0; font-size: 14px; }
th, td { border: 1px solid #e2e2e2; padding: 7px 10px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
blockquote { margin: 14px 0; padding: 8px 14px; border-left: 4px solid #cbd5e1;
             background: #f8fafc; color: #475569; }
hr { border: none; border-top: 1px solid #e6e6e6; margin: 28px 0; }
.meta { color: #888; font-size: 13px; }
@media (prefers-color-scheme: dark) {
  body { background: #16171a; color: #e6e6e6; }
  nav { background: #16171af2; border-color: #2a2c31; }
  code, pre, th { background: #22242a; }
  td, th, hr, h1 { border-color: #2a2c31; }
  blockquote { background: #1d1f24; border-color: #3b4252; color: #aab; }
}
"""


def inline(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    return text


def convert(md: str) -> str:
    out: list[str] = []
    lines = md.splitlines()
    i = 0
    in_code = False
    in_list = False
    table_buf: list[str] = []

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    def flush_table() -> None:
        nonlocal table_buf
        if not table_buf:
            return
        rows = [r for r in table_buf if not re.match(r"^\|?[\s:|-]+\|?$", r.strip())]
        out.append("<table>")
        for idx, row in enumerate(rows):
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            tag = "th" if idx == 0 else "td"
            out.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in cells) + "</tr>")
        out.append("</table>")
        table_buf = []

    while i < len(lines):
        line = lines[i]

        if line.startswith("```"):
            close_list()
            flush_table()
            if in_code:
                out.append("</code></pre>")
                in_code = False
            else:
                out.append("<pre><code>")
                in_code = True
            i += 1
            continue

        if in_code:
            out.append(html.escape(line))
            i += 1
            continue

        if line.strip().startswith("|"):
            close_list()
            table_buf.append(line)
            i += 1
            continue
        flush_table()

        stripped = line.strip()
        if not stripped:
            close_list()
            i += 1
            continue

        if re.match(r"^#{1,4}\s", stripped):
            close_list()
            level = len(stripped) - len(stripped.lstrip("#"))
            out.append(f"<h{level}>{inline(stripped[level:].strip())}</h{level}>")
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            close_list()
            out.append("<hr>")
            i += 1
            continue

        if stripped.startswith(">"):
            close_list()
            out.append(f"<blockquote>{inline(stripped.lstrip('> ').strip())}</blockquote>")
            i += 1
            continue

        if re.match(r"^[-*]\s", stripped):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(stripped[2:].strip())}</li>")
            i += 1
            continue

        if re.match(r"^\d+\.\s", stripped):
            if not in_list:
                out.append("<ul>")
                in_list = True
            # 注意：反斜杠不能直接写在 f-string 的表达式里（Python 3.12 才允许）
            item_text = re.sub(r"^\d+\.\s", "", stripped)
            out.append(f"<li>{inline(item_text)}</li>")
            i += 1
            continue

        close_list()
        out.append(f"<p>{inline(stripped)}</p>")
        i += 1

    close_list()
    flush_table()
    if in_code:
        out.append("</code></pre>")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="把 Markdown 文档合成 HTML")
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    root = args.root
    out_path = args.out or os.path.join(root, "docs", "preview.html")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    nav = []
    body = []
    for rel, label in DOCS:
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            continue
        anchor = rel.replace("/", "-").replace(".", "-")
        nav.append(f'<a href="#{anchor}">{html.escape(label)}</a>')
        with open(path, "r", encoding="utf-8") as f:
            md = f.read()
        body.append(f'<section id="{anchor}">')
        body.append(convert(md))
        body.append("</section>")

    doc = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>win-cleanup 文档</title>"
        f"<style>{STYLE}</style></head><body>"
        f"<nav>{' '.join(nav)}</nav>"
        f"<h1 style='margin-top:8px'>win-cleanup 文档</h1>"
        "<p class='meta'>本页由 tools/md2html.py 生成，双击即可用浏览器阅读。</p>"
        + "\n".join(body)
        + "</body></html>"
    )

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"已生成：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
