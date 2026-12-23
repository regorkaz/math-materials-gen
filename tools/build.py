#!/usr/bin/env python3
"""Сборка материалов занятия из Markdown.

    python3 tools/build.py путь/к/lesson.md          # собрать и скопировать JSON в буфер обмена
    python3 tools/build.py путь/к/lesson.md --no-copy
    python3 tools/build.py путь/к/build/lesson-board.json   # только скопировать готовый JSON

Результат кладётся в папку build/ рядом с исходным файлом:
    <имя>-board.json   — вставка на доску (Cmd+V или Ctrl+V)
    <имя>-teacher.pdf  — лист преподавателя (только с флагом --pdf)
    <имя>-cards/       — PNG-картинки карточек (для предпросмотра)

Формат исходника описан в docs/format.md.
"""

import argparse
import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import random
import re
import shutil
import string
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from chrome import Chrome, ChromeError  # noqa: E402

TOOLS = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(TOOLS, "assets")
VENDOR = os.path.join(TOOLS, "vendor")

KINDS = {
    "теория": "theory",
    "пример": "example",
    "задача": "task",
    "задание": "task",
}
TEACHER_KEYS = ["Ответ", "Ответы", "Идея", "Решение", "Чертёж", "Чертеж", "Комментарий", "Критерии"]
# «Ответ: ...» или «**Ответ:** ...» в начале строки
TEACHER_RE = re.compile(r"^(?:\*\*)?(" + "|".join(TEACHER_KEYS) + r"):(?:\*\*)?\s?(.*)$")
DEFAULTS = {"width": 640, "gap": 40, "scale": 2}


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- разбор Markdown


def parse_frontmatter(text):
    meta = {}
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            for line in text[4:end].splitlines():
                if ":" in line and not line.lstrip().startswith("#"):
                    k, v = line.split(":", 1)
                    meta[k.strip()] = parse_meta_value(v)
            text = text[end + 4 :].lstrip("\n")
    return meta, text


def parse_meta_value(value):
    """Однострочное значение шапки; # внутри кавычек остаётся частью строки."""
    value = value.strip()
    if value.startswith(('"', "'")):
        quote = value[0]
        for i in range(1, len(value)):
            if value[i] == quote and (quote == "'" or value[i - 1] != "\\"):
                tail = value[i + 1:].strip()
                if tail and not tail.startswith("#"):
                    raise BuildError("После значения в кавычках допустим только комментарий.")
                return value[1:i]
        raise BuildError("Незакрытая кавычка в шапке материала.")
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def parse_attrs(s):
    """'{width=800 lock}' -> {'width': '800', 'lock': True}"""
    attrs = {}
    for part in s.strip("{} ").split():
        if "=" in part:
            k, v = part.split("=", 1)
            attrs[k] = v
        else:
            attrs[part] = True
    return attrs


def split_cards(body):
    title = None
    cards = []
    current = None
    in_fence = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and line.startswith("# ") and title is None and current is None:
            title = line[2:].strip()
            continue
        if not in_fence and line.startswith("## "):
            current = {"heading": line[3:].strip(), "lines": []}
            cards.append(current)
            continue
        if current is not None:
            current["lines"].append(line)
    return title, cards


def build_card(raw, index, defaults):
    heading = raw["heading"]
    attrs = {}
    m = re.search(r"\s*(\{[^{}]*\})\s*$", heading)
    if m:
        attrs = parse_attrs(m.group(1))
        heading = heading[: m.start()].strip()

    if ":" in heading:
        label, title = heading.split(":", 1)
        label, title = label.strip(), title.strip()
    else:
        label, title = heading, ""
    first_word = re.split(r"[\s\d.№]+", label.lower(), maxsplit=1)[0]
    kind = KINDS.get(first_word, "other")

    board_lines, teacher, field = [], [], None
    for line in raw["lines"]:
        tm = TEACHER_RE.match(line)
        if tm:
            name = "Чертёж" if tm.group(1) == "Чертеж" else tm.group(1)
            field = {"name": name, "lines": [tm.group(2)]}
            teacher.append(field)
        elif field is not None:
            field["lines"].append(line)
        else:
            board_lines.append(line)

    board_md = "\n".join(board_lines).strip()
    if not board_md and kind != "theory" and not title:
        raise BuildError(f"Карточка «{heading}» пустая: нет условия до строки «Ответ:»/«Решение:».")

    width = int(attrs.get("width", defaults["width_theory"] if kind == "theory" else defaults["width"]))
    return {
        "index": index,
        "kind": kind,
        "label": label,
        "title": title,
        "fullLabel": heading + ("." if not heading.endswith((".", "?", "!")) else ""),
        "md": board_md,
        "teacher": [
            {"name": f["name"], "md": "\n".join(f["lines"]).strip()}
            for f in teacher
            if "\n".join(f["lines"]).strip()
        ],
        "width": width,
    }


# ---------------------------------------------------------------- картинки внутри карточек


def data_uri(path):
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if path.endswith(".svg"):
        mime = "image/svg+xml"
    with open(path, "rb") as f:
        return f"data:{mime};base64," + base64.b64encode(f.read()).decode()


def inline_images(md, base_dir, where):
    def resolve(src):
        if re.match(r"^(data:|https?:)", src):
            return src
        path = os.path.normpath(os.path.join(base_dir, src))
        if not os.path.exists(path):
            raise BuildError(f"{where}: не найден файл картинки {src}")
        return data_uri(path)

    def md_img(m):
        alt, src, attrs = m.group(1), m.group(2).strip(), parse_attrs(m.group(3) or "")
        style = ""
        if "width" in attrs:
            style += f"width:{attrs['width']}px;"
        if "height" in attrs:
            style += f"height:{attrs['height']}px;"
        return f'<img src="{resolve(src)}" alt="{alt}" style="{style}">'

    md = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)(\{[^{}]*\})?", md_img, md)
    md = re.sub(r'(<img[^>]*\ssrc=")([^"]+)(")', lambda m: m.group(1) + resolve(m.group(2)) + m.group(3), md)
    return md


# ---------------------------------------------------------------- HTML-страница для рендера


def page_html():
    css = Path(VENDOR, "katex", "katex.min.css").read_text(encoding="utf-8")
    fonts_dir = os.path.join(VENDOR, "katex", "fonts")

    def font_url(m):
        name = m.group(1)
        path = os.path.join(fonts_dir, name)
        if name.endswith(".woff2") and os.path.exists(path):
            return f"url({data_uri(path).replace('application/octet-stream', 'font/woff2')})"
        return "url(about:blank)"

    css = re.sub(r"url\(fonts/([^)]+)\)", font_url, css)
    # убираем запасные woff/ttf, оставляем только встроенный woff2
    css = re.sub(r",\s*url\(about:blank\) format\(\"(woff|truetype)\"\)", "", css)
    own_css = Path(ASSETS, "page.css").read_text(encoding="utf-8")
    js = "\n;\n".join(
        Path(p).read_text(encoding="utf-8")
        for p in [
            os.path.join(VENDOR, "katex", "katex.min.js"),
            os.path.join(VENDOR, "marked", "marked.umd.js"),
            os.path.join(ASSETS, "render.js"),
        ]
    )
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        f"<style>{css}</style><style>{own_css}</style>"
        f'</head><body><div id="root"></div><script>{js}</script></body></html>'
    )


# ---------------------------------------------------------------- данные для доски


def rand_id(n=20):
    alphabet = string.ascii_letters + string.digits + "_-"
    return "".join(random.choice(alphabet) for _ in range(n))


def fractional_index(i):
    digits = string.digits + string.ascii_uppercase + string.ascii_lowercase
    # формат fractional-indexing: "a0".."az", затем "b00".."bzz"
    if i < 62:
        return "a" + digits[i]
    hi, lo = divmod(i - 62, 62)
    return "b" + digits[hi] + digits[lo]


def excalidraw_clipboard(images, gap, lock):
    now = int(time.time() * 1000)
    elements, files = [], {}
    x = 0
    for i, img in enumerate(images):
        file_id = hashlib.sha1(img["png"]).hexdigest()
        files[file_id] = {
            "mimeType": "image/png",
            "id": file_id,
            "dataURL": "data:image/png;base64," + base64.b64encode(img["png"]).decode(),
            "created": now,
            "lastRetrieved": now,
        }
        elements.append(
            {
                "id": rand_id(),
                "type": "image",
                "x": x,
                "y": 0,
                "width": img["width"],
                "height": img["height"],
                "angle": 0,
                "strokeColor": "transparent",
                "backgroundColor": "transparent",
                "fillStyle": "solid",
                "strokeWidth": 1,
                "strokeStyle": "solid",
                "roughness": 0,
                "opacity": 100,
                "groupIds": [],
                "frameId": None,
                "index": fractional_index(i),
                "roundness": None,
                "seed": random.randint(1, 2**31 - 1),
                "version": 1,
                "versionNonce": random.randint(1, 2**31 - 1),
                "isDeleted": False,
                "boundElements": None,
                "updated": now,
                "link": None,
                "locked": lock,
                "status": "saved",
                "fileId": file_id,
                "scale": [1, 1],
                "crop": None,
            }
        )
        x += img["width"] + gap
    return {"type": "excalidraw/clipboard", "elements": elements, "files": files}


def copy_to_clipboard(text):
    if sys.platform == "darwin":
        commands = [["pbcopy"]]
    elif sys.platform == "win32":
        commands = [[
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "$ErrorActionPreference='Stop'; "
            "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new(); "
            "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
        ]]
    else:
        commands = []
        if os.environ.get("WAYLAND_DISPLAY"):
            commands.append(["wl-copy"])
        if os.environ.get("DISPLAY"):
            commands.extend([["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]])
    for command in commands:
        if not shutil.which(command[0]):
            continue
        try:
            subprocess.run(command, input=text.encode("utf-8"), check=True, timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def copy_board_file(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise BuildError("Файл не содержит корректный JSON.") from exc
    if not isinstance(data, dict) or data.get("type") != "excalidraw/clipboard":
        raise BuildError("Ожидался JSON для вставки на доску.")
    if not copy_to_clipboard(text):
        raise BuildError("Не удалось скопировать JSON в буфер обмена. Готовый файл сохранён.")


# ---------------------------------------------------------------- сборка


def slug(s):
    s = re.sub(r"[^\w]+", "-", s.lower()).strip("-")
    return s[:40] or "card"


def display_path(path, start=None):
    """На Windows путь к другому диску можно показать только как абсолютный."""
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return os.path.abspath(path)


def build(md_path, args):
    md_path = os.path.abspath(md_path)
    base_dir = os.path.dirname(md_path)
    stem = os.path.splitext(os.path.basename(md_path))[0]
    out_dir = os.path.join(base_dir, "build")
    os.makedirs(out_dir, exist_ok=True)

    meta, body = parse_frontmatter(Path(md_path).read_text(encoding="utf-8"))
    defaults = {
        "width": int(meta.get("width", DEFAULTS["width"])),
        "width_theory": int(meta.get("theory_width", meta.get("width", DEFAULTS["width"]))),
    }
    gap = int(meta.get("gap", DEFAULTS["gap"]))
    lock = args.lock or str(meta.get("lock", "")).lower() in ("true", "yes", "да")
    scale = float(args.scale or meta.get("scale", DEFAULTS["scale"]))

    title, raw_cards = split_cards(body)
    if not raw_cards:
        raise BuildError("В файле нет ни одной карточки (заголовков второго уровня «## ...»).")
    cards = [build_card(c, i, defaults) for i, c in enumerate(raw_cards)]
    for c in cards:
        c["md"] = inline_images(c["md"], base_dir, c["label"])
        for t in c["teacher"]:
            t["md"] = inline_images(t["md"], base_dir, c["label"])

    page_path = os.path.join(out_dir, f".{stem}-render.html")
    with open(page_path, "w", encoding="utf-8") as f:
        f.write(page_html())

    try:
        with Chrome() as chrome:
            chrome.open_page(scale=scale)
            chrome.goto(page_path)

            checked = chrome.eval(f"validateMaterials({json.dumps({'cards': cards, 'title': title or meta.get('topic') or stem})})")
            report_errors(checked["errors"], args.force)
            result = chrome.eval(f"renderBoard({json.dumps({'cards': cards, 'margin': 20})})", await_promise=True)
            report_errors(result["errors"], args.force)

            cards_dir = os.path.join(out_dir, f"{stem}-cards")
            os.makedirs(cards_dir, exist_ok=True)
            for old in os.listdir(cards_dir):
                if old.endswith(".png"):
                    os.remove(os.path.join(cards_dir, old))
            images = []
            for c, r in zip(cards, result["rects"]):
                png = chrome.screenshot(r["x"], r["y"], r["width"], r["height"])
                name = f"{c['index'] + 1:02d}-{slug(c['label'])}.png"
                with open(os.path.join(cards_dir, name), "wb") as f:
                    f.write(png)
                images.append({"png": png, "width": r["width"], "height": r["height"]})

            pdf_path = None
            if args.pdf:
                teacher_data = {"title": title or meta.get("topic") or stem, "meta": teacher_meta(meta), "cards": cards}
                res = chrome.eval(f"renderTeacher({json.dumps(teacher_data)})", await_promise=True)
                report_errors(res["errors"], args.force)
                pdf_path = os.path.join(out_dir, f"{stem}-teacher.pdf")
                with open(pdf_path, "wb") as f:
                    f.write(chrome.pdf())
    finally:
        if os.path.exists(page_path):
            os.remove(page_path)

    clip = json.dumps(excalidraw_clipboard(images, gap, lock), ensure_ascii=False)
    json_path = os.path.join(out_dir, f"{stem}-board.json")
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(clip)

    counts = {k: sum(1 for c in cards if c["kind"] == k) for k in ("theory", "example", "task", "other")}
    print(
        f"Готово. Карточек: {len(cards)} "
        f"(теория {counts['theory']}, примеры {counts['example']}, задачи {counts['task']}"
        + (f", прочее {counts['other']}" if counts["other"] else "")
        + ")"
    )
    print(f"  JSON для доски:      {display_path(json_path)}  ({len(clip) / 1024 / 1024:.1f} МБ)")
    if pdf_path:
        print(f"  Лист преподавателя:  {display_path(pdf_path)}")
    print(f"  Картинки карточек:   {display_path(cards_dir)}/")
    if not args.no_copy:
        if copy_to_clipboard(clip):
            print("JSON скопирован в буфер обмена — вставьте на доску: Cmd+V (macOS) / Ctrl+V (Windows/Linux).")
        else:
            raise BuildError("Материалы собраны, но не удалось скопировать JSON в буфер обмена.")


def teacher_meta(meta):
    parts = []
    if meta.get("student"):
        parts.append(f"Ученик: {meta['student']}")
    if meta.get("date"):
        parts.append(f"Дата: {meta['date']}")
    kind = {"lesson": "занятие", "homework": "домашнее задание"}.get(meta.get("type", ""), meta.get("type", ""))
    if kind:
        parts.append(kind.capitalize())
    return " · ".join(parts)


def report_errors(errors, force):
    if not errors:
        return
    print("Ошибки в формулах:", file=sys.stderr)
    for e in errors:
        print(f"  [{e['where']}] ${e['tex']}$\n      {e['message']}", file=sys.stderr)
    if not force:
        raise BuildError("Исправьте формулы (или запустите с --force, чтобы собрать с ошибками).")


def main():
    ap = argparse.ArgumentParser(description="Markdown → карточки для доски + лист преподавателя")
    ap.add_argument("file", help="lesson.md / homework.md или готовый *-board.json")
    ap.add_argument("--no-copy", action="store_true", help="не копировать JSON в буфер обмена")
    ap.add_argument("--pdf", action="store_true", help="сделать лист преподавателя (PDF)")
    ap.add_argument("--lock", action="store_true", help="закрепить картинки на доске (нельзя случайно сдвинуть)")
    ap.add_argument("--scale", type=float, help="чёткость картинок (по умолчанию 2)")
    ap.add_argument("--force", action="store_true", help="собрать, даже если есть ошибки в формулах")
    args = ap.parse_args()

    try:
        if args.file.endswith(".json"):
            copy_board_file(args.file)
            print("Скопировано в буфер обмена.")
            return
        build(args.file, args)
    except (BuildError, ChromeError, OSError, ValueError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
