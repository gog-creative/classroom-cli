"""ログイン済みのブラウザを開く。

ブラウザの役目はログイン状態（Cookie）と、ページが持つトークンの提供だけ。投稿を読むのは rpc.py。
パスワードはどこにも保存しない。`classroom login` で一度だけ画面を出して本人が手でログインし、
以後はプロファイルに残った Cookie で入る。
"""
import sys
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


def login(timeout_minutes: float = 10) -> None:
    """画面を出して、本人にログインしてもらう。Classroom のホームに着いたら閉じる。"""
    with sync_playwright() as pw:
        context = _launch(pw, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            log.info("開いたブラウザで、学校の Google アカウントにログインしてください。")
            log.info("Classroom のホーム画面が出たら、自動で閉じます。")
            deadline = time.monotonic() + timeout_minutes * 60
            while time.monotonic() < deadline:
                if _on_classroom(page):
                    # Cookie がディスクに書かれるのを少し待つ
                    page.wait_for_timeout(2000)
                    log.info("ログインできました。")
                    return
                page.wait_for_timeout(1000)
            raise TimeoutError(f"{timeout_minutes:.0f}分以内にログインが終わりませんでした。")
        finally:
            context.close()


@contextmanager
def logged_in_page(headless: bool = True):
    with sync_playwright() as pw:
        context = _launch(pw, headless=headless)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            for _ in range(20):
                if _on_classroom(page):
                    break
                if (urlparse(page.url).hostname or "").startswith("accounts."):
                    raise NeedLogin()
                page.wait_for_timeout(500)
            else:
                raise NeedLogin()
            yield page
        finally:
            context.close()
