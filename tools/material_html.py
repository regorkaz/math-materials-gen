"""Сохранить рядом с материалом HTML для преподавателя с локальными шрифтами и рисунками."""
import argparse
from html import escape
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import build


def export(source):
    meta, body = build.parse_frontmatter(source.read_text(encoding="utf-8"))
    title, _ = build.split_cards(body)
    name = title or meta.get("topic") or source.stem
    body = re.sub(r"^(## .+?)\s*\{[^{}\n]*\}\s*$", r"\1", body, flags=re.M)
    body = build.inline_images(body, str(source.parent), source.name)
    page = build.page_html()
    card = dict(kind="other", label="", title="", width=840, md=body)
    with TemporaryDirectory() as tmp, build.Chrome() as browser:
        renderer = Path(tmp) / "render.html"
        renderer.write_text(page, encoding="utf-8")
        browser.open_page(scale=1)
        browser.goto(renderer)
        data = json.dumps(dict(cards=[card], margin=12))
        result = browser.eval(f"renderBoard({data})", await_promise=True)
        build.report_errors(result["errors"], False)
        content = browser.eval("document.querySelector('.card-body').innerHTML")
    styles = "".join(re.findall(r"<style>.*?</style>", page, re.S))
    reading_style = """<style>
    body{background:#fff;color:#222;font-size:18px;line-height:1.6}
    main{max-width:840px;margin:auto;padding:20px clamp(16px,4vw,46px) 60px}
    main h2{margin-top:1.7em} main p{margin:.7em 0}
    .katex-display{overflow-x:auto;overflow-y:hidden;padding:.15em 0}
    </style>"""
    out = source.with_name(source.stem + "-view.html")
    out.write_text(f'<!doctype html><html lang="ru"><head><meta charset="utf-8">'
                   f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                   f'<title>{escape(str(name))}</title>{styles}{reading_style}</head>'
                   f'<body><main>{content}</main></body></html>', encoding="utf-8")
    print(out.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    export(parser.parse_args().source)
