"""Локальный Chrome/Edge через DevTools WebSocket на macOS, Windows и Linux."""

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


class ChromeError(RuntimeError):
    pass


def browser_candidates():
    candidates = [
        os.environ.get("CHROME_PATH", ""),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ]
    for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(root):
            for relative in (
                "Google/Chrome/Application/chrome.exe",
                "Microsoft/Edge/Application/msedge.exe",
                "Chromium/Application/chrome.exe",
            ):
                candidates.append(str(Path(os.environ[root]) / relative))
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"):
        candidates.append(shutil.which(name) or "")
    return candidates


def find_chrome():
    for path in browser_candidates():
        if path and Path(path).is_file():
            return path
    raise ChromeError("Не найден Chrome/Chromium/Edge. Установите браузер или задайте CHROME_PATH.")


class Chrome:
    def __init__(self):
        try:
            import websocket
        except ImportError as exc:
            raise ChromeError("Установите зависимости: python -m pip install -r requirements.txt") from exc
        executable = find_chrome()
        self.profile = tempfile.mkdtemp(prefix="board-chrome-")
        self.proc = None
        self.ws = None
        self._next_id = 0
        self.session = None
        try:
            self.proc = subprocess.Popen(
                [executable, "--headless", "--remote-debugging-port=0",
                 "--remote-debugging-address=127.0.0.1",
                 f"--user-data-dir={self.profile}", "--no-first-run",
                 "--no-default-browser-check", "--disable-extensions", "--disable-gpu",
                 "--hide-scrollbars", "--mute-audio", "--allow-file-access-from-files", "about:blank"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            port_file = Path(self.profile) / "DevToolsActivePort"
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise ChromeError("Браузер завершился до начала сборки.")
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                    if len(lines) >= 2:
                        port = int(lines[0])
                        if not 0 < port < 65536 or not lines[1].startswith("/devtools/browser/"):
                            raise ChromeError("Некорректный адрес DevTools браузера.")
                        self.ws = websocket.create_connection(
                            f"ws://127.0.0.1:{port}{lines[1]}", timeout=30,
                            suppress_origin=True, http_no_proxy=["127.0.0.1", "localhost"],
                        )
                        break
                except (FileNotFoundError, PermissionError):
                    pass
                time.sleep(0.05)
            if self.ws is None:
                raise ChromeError("Браузер не запустился за 30 секунд.")
        except Exception as exc:
            self.close()
            if isinstance(exc, ChromeError):
                raise
            raise ChromeError(f"Не удалось запустить браузер: {exc}") from exc

    def send(self, method, params=None, session=True):
        self._next_id += 1
        msg = {"id": self._next_id, "method": method, "params": params or {}}
        if session and self.session:
            msg["sessionId"] = self.session
        try:
            self.ws.send(json.dumps(msg))
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                self.ws.settimeout(max(0.01, deadline - time.monotonic()))
                reply = json.loads(self.ws.recv())
                if reply.get("id") == self._next_id:
                    if "error" in reply:
                        raise ChromeError(f"{method}: {reply['error'].get('message')}")
                    return reply.get("result", {})
            raise ChromeError(f"Истекло время ожидания {method}.")
        except Exception as exc:
            if isinstance(exc, ChromeError):
                raise
            raise ChromeError(f"Ошибка связи с браузером ({method}): {exc}") from exc

    def open_page(self, width=1600, height=1200, scale=2):
        target = self.send("Target.createTarget", {"url": "about:blank"}, session=False)
        att = self.send(
            "Target.attachToTarget",
            {"targetId": target["targetId"], "flatten": True},
            session=False,
        )
        self.session = att["sessionId"]
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
        )
        self.send(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": 0, "g": 0, "b": 0, "a": 0}},
        )

    def goto(self, path, timeout=30):
        url = Path(path).resolve().as_uri()
        self.send("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.eval("document.readyState") == "complete":
                return
            time.sleep(0.05)
        raise ChromeError("Страница не загрузилась")

    def eval(self, expression, await_promise=False):
        res = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": await_promise},
        )
        if "exceptionDetails" in res:
            det = res["exceptionDetails"]
            text = det.get("exception", {}).get("description") or det.get("text")
            raise ChromeError(f"Ошибка JavaScript: {text}")
        return res.get("result", {}).get("value")

    def screenshot(self, x, y, width, height):
        res = self.send(
            "Page.captureScreenshot",
            {
                "format": "png",
                "clip": {"x": x, "y": y, "width": width, "height": height, "scale": 1},
                "captureBeyondViewport": True,
            },
        )
        return base64.b64decode(res["data"])

    def pdf(self):
        res = self.send(
            "Page.printToPDF",
            {
                "printBackground": True,
                "preferCSSPageSize": True,
                "marginTop": 0,
                "marginBottom": 0,
                "marginLeft": 0,
                "marginRight": 0,
            },
        )
        return base64.b64decode(res["data"])

    def close(self):
        if self.ws is not None:
            try:
                self.ws.settimeout(1)
                self.ws.send(json.dumps({"id": self._next_id + 1, "method": "Browser.close"}))
                self.ws.close(timeout=1)
            except Exception:
                pass
        if self.proc is not None:
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        shutil.rmtree(self.profile, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
