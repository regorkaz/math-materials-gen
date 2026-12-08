import argparse
import contextlib
import io
import json
import ntpath
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build
import material_html
from chrome import Chrome, browser_candidates


class BuildTests(unittest.TestCase):
    def test_output_path_on_another_windows_drive(self):
        with patch.object(build.os, "path", ntpath):
            path = r"C:\Temp\Урок\build\lesson-board.json"
            self.assertEqual(build.display_path(path, r"D:\project"), path)

    def test_output_path_on_same_windows_drive_stays_relative(self):
        with patch.object(build.os, "path", ntpath):
            self.assertEqual(
                build.display_path(r"D:\project\build\lesson-board.json", r"D:\project"),
                r"build\lesson-board.json",
            )

    def test_documented_frontmatter_and_quoted_hash(self):
        meta, body = build.parse_frontmatter('---\nwidth: 620 # px\ntopic: "Задача #1" # пояснение\nlock: true # да\n---\n## Задача 1\n')
        self.assertEqual(int(meta["width"]), 620)
        self.assertEqual(meta["topic"], "Задача #1")
        self.assertEqual(meta["lock"], "true")
        self.assertTrue(body.startswith("## Задача"))
        with self.assertRaises(build.BuildError):
            build.parse_meta_value('"незакрытая строка')

    def test_teacher_fields_stay_off_board(self):
        _, raw = build.split_cards('## Задача 1\nНайдите $x$.\n**Решение:** $x=42$\n**Ответ:** $42$\n')
        card = build.build_card(raw[0], 0, {"width": 640, "width_theory": 760})
        self.assertEqual(card["md"], "Найдите $x$.")
        self.assertEqual([f["name"] for f in card["teacher"]], ["Решение", "Ответ"])

    def test_clipboard_failure_is_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.json"
            path.write_text(json.dumps({"type": "excalidraw/clipboard"}), encoding="utf-8")
            with patch.object(sys, "argv", ["build.py", str(path)]), patch.object(build, "copy_to_clipboard", return_value=False), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    build.main()
            self.assertEqual(error.exception.code, 1)

    def test_invalid_json_never_reaches_clipboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"type":"other"}', encoding="utf-8")
            with patch.object(build, "copy_to_clipboard") as copy:
                with self.assertRaises(build.BuildError):
                    build.copy_board_file(path)
                copy.assert_not_called()

    def test_windows_clipboard_unicode_is_stdin_not_code(self):
        text = 'Русский текст; $x="пример"; `команда`'
        with patch.object(sys, "platform", "win32"), patch.object(shutil, "which", return_value="powershell.exe"), patch.object(subprocess, "run") as run:
            self.assertTrue(build.copy_to_clipboard(text))
        self.assertEqual(run.call_args.kwargs["input"], text.encode("utf-8"))
        self.assertNotIn(text, run.call_args.args[0])
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_windows_browser_locations(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": "local-root", "CHROME_PATH": "custom-browser"}):
            candidates = browser_candidates()
        self.assertEqual(candidates[0], "custom-browser")
        self.assertIn(str(Path("local-root") / "Microsoft/Edge/Application/msedge.exe"), candidates)

    def test_file_uri_encodes_spaces_and_cyrillic(self):
        chrome = Chrome.__new__(Chrome)
        with patch.object(chrome, "send") as send, patch.object(chrome, "eval", return_value="complete"):
            chrome.goto(ROOT / "пример урока.html")
        url = send.call_args.args[1]["url"]
        self.assertEqual(url, (ROOT / "пример урока.html").as_uri())
        self.assertNotIn(" ", url)


@unittest.skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "1", "RUN_BROWSER_TESTS=1 включает настоящий браузер")
class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="math-tests-")
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "Урок с пробелами"
        self.folder.mkdir()
        self.args = argparse.Namespace(lock=False, scale=None, pdf=False, force=False, no_copy=True)

    def test_demo_build_without_pdf_or_clipboard(self):
        shutil.copytree(ROOT / "examples/demo-lesson", self.folder, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("build"))
        with patch.object(build, "copy_to_clipboard") as copy, contextlib.redirect_stdout(io.StringIO()):
            build.build(str(self.folder / "lesson.md"), self.args)
            copy.assert_not_called()
        out = self.folder / "build"
        data = json.loads((out / "lesson-board.json").read_text(encoding="utf-8"))
        self.assertEqual(data["type"], "excalidraw/clipboard")
        self.assertEqual(len(data["elements"]), 7)
        self.assertEqual(len(list((out / "lesson-cards").glob("*.png"))), 7)
        self.assertFalse(list(out.glob("*.pdf")))

    def test_html_handout_keeps_rendered_math_and_teacher_fields(self):
        source = self.folder / "homework.md"
        source.write_text(
            "# Домашнее задание\n\n## Задача 1\nВычислите $2^3$.\n\n"
            "**Решение:** $2 \\cdot 2 \\cdot 2 = 8$.\n\n**Ответ:** $8$.\n",
            encoding="utf-8",
        )
        with contextlib.redirect_stdout(io.StringIO()):
            material_html.export(source)
        html = (self.folder / "homework-view.html").read_text(encoding="utf-8")
        self.assertIn("<h1>Домашнее задание</h1>", html)
        self.assertEqual(html.count('class="katex"'), 3)
        self.assertLess(html.index("Вычислите"), html.index("Решение:"))
        self.assertLess(html.index("Решение:"), html.index("Ответ:"))

    def test_invalid_formula_in_hidden_answer_blocks_build(self):
        lesson = self.folder / "lesson.md"
        lesson.write_text('## Задача 1\nНайдите $1+1$.\n**Решение:** $1+1=2$.\n**Ответ:** $\\unknowncommand{2}$\n', encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(build.BuildError):
                build.build(str(lesson), self.args)
        self.assertFalse((self.folder / "build/lesson-board.json").exists())


if __name__ == "__main__":
    unittest.main()
