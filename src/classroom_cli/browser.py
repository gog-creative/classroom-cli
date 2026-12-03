"""ログイン済みのブラウザを開く。

ブラウザの役目はログイン状態（Cookie）と、ページが持つトークンの提供だけ。投稿を読むのは rpc.py。
パスワードはどこにも保存しない。`classroom login` で一度だけ画面を出して本人が手でログインし、
以後はプロファイルに残った Cookie で入る。
"""
import sys
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from . import log
from .config import settings

HOME_URL = "https://classroom.google.com/u/0/h"


class NeedLogin(RuntimeError):
    def __init__(self):
        super().__init__("Classroom にログインしていません。先に `classroom login` を実行してください。")


def _channels() -> list[str]:
    if settings.browser:
        return [settings.browser]
    # Windows には Edge が必ずあるので、playwright のブラウザを別に落とさなくて済む
    return ["chrome", "msedge", "chromium"]


def _launch(pw, headless: bool):
    settings.profile_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    for channel in _channels():
        try:
            kwargs = {"user_data_dir": str(settings.profile_dir), "headless": headless,
                      "viewport": {"width": 1280, "height": 900}}
            if channel != "chromium":
                kwargs["channel"] = channel
            if sys.platform.startswith("linux"):
                kwargs["args"] = ["--no-sandbox", "--disable-dev-shm-usage"]
            return pw.chromium.launch_persistent_context(**kwargs)
        except PlaywrightError as e:
            errors.append(f"{channel}: {str(e).splitlines()[0]}")
    raise RuntimeError("ブラウザを起動できませんでした。\n  " + "\n  ".join(errors)
                       + "\nChrome か Edge を入れるか、`playwright install chromium` を実行してください。"
                       "\n（ほかの classroom コマンドが動いている間は、同じブラウザを開けません）")


def _on_classroom(page) -> bool:
    if (urlparse(page.url).hostname or "") != "classroom.google.com":
        return False
    try:
        return bool(page.evaluate("() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e)"))
    except PlaywrightError:
        return False


def _host(page) -> str:
    try:
        return urlparse(page.url).hostname or ""
    except PlaywrightError:
        return ""


def _short(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.hostname or ''}{parsed.path}"


def login(timeout_minutes: float = 15) -> None:
    """画面を出して、本人にログインしてもらう。Classroom に着いたら閉じる。

    ログインの途中で別のタブや窓が開く学校があるので、開いている全部のタブを見る。
    自動で判定できない画面の形もありうるので、Enter でも先へ進めるようにしてある。
    """
    entered = threading.Event()

    def wait_enter():
        try:
            input()
        except EOFError:
            return
        entered.set()

    with sync_playwright() as pw:
        context = _launch(pw, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            log.info("開いたブラウザで、学校の Google アカウントにログインしてください。")
            log.info("Classroom のホーム画面が出たら自動で閉じます。閉じないときは、ここで Enter を押してください。")
            threading.Thread(target=wait_enter, daemon=True).start()
            deadline = time.monotonic() + timeout_minutes * 60
            last_seen = ""
            while time.monotonic() < deadline:
                pages = [p for p in context.pages if not p.is_closed()]
                seen = " / ".join(_short(p.url) for p in pages)
                if seen != last_seen:
                    log.info(f"  いまの画面: {seen or '（タブなし）'}")
                    last_seen = seen
                if any(_on_classroom(p) for p in pages):
                    break
                if entered.is_set():
                    break
                (pages[0] if pages else page).wait_for_timeout(1000)
            else:
                raise TimeoutError(f"{timeout_minutes:.0f}分以内にログインが終わりませんでした。")

            # 本当に入れたかは、新しいタブで Classroom を開き直して確かめる
            check = context.new_page()
            check.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            for _ in range(30):
                if _on_classroom(check) or _host(check) == "classroom.google.com" and _has_courses(check):
                    break
                check.wait_for_timeout(500)
            if _host(check) != "classroom.google.com":
                raise RuntimeError(f"まだログインできていないようです（開き直すと {_short(check.url)} に飛ばされました）。"
                                   "もう一度 classroom login を試してください。")
            if not _on_classroom(check):
                log.info("  注意: Classroom には入れましたが、取得に使う画面の情報が見つかりません。"
                         "このまま取得を試します。")
            # Cookie がディスクに書かれるのを少し待つ
            check.wait_for_timeout(2000)
            log.info("ログインできました。")
        finally:
            context.close()


def _has_courses(page) -> bool:
    try:
        return bool(page.evaluate("() => !!document.querySelector('a[href*=\"/c/\"]')"))
    except PlaywrightError:
        return False


@contextmanager
def open_context(headless: bool = True):
    with sync_playwright() as pw:
        context = _launch(pw, headless=headless)
        try:
            yield context
        finally:
            context.close()


@contextmanager
def logged_in_page(headless: bool = True):
    with sync_playwright() as pw:
        context = _launch(pw, headless=headless)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            for _ in range(40):
                if _on_classroom(page):
                    break
                if _host(page).startswith("accounts.") or _host(page).startswith("login."):
                    raise NeedLogin()
                page.wait_for_timeout(500)
            else:
                if _host(page) == "classroom.google.com":
                    raise RuntimeError("Classroom には入れましたが、取得に使う画面の情報（WIZ_global_data）が"
                                       "見つかりません。Google の画面の作りが変わった可能性があります。")
                raise NeedLogin()
            yield page
        finally:
            context.close()
