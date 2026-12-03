"""Classi の校内グループの連絡を取ってきて、手元（classi.json）に貯める。

Classi には学校の Google アカウントで入るので、Classroom と同じブラウザのログイン状態をそのまま使う。

Classi には一切書き込まない。「見ました」・いいね・コメントは呼ばず、設定（通知の受け取る/受け取らない）にも
触らない ―― 「受け取らない」にすると本人のアプリ通知が切れ、お知らせが既読扱いになる。
新着一覧を読むだけでは既読が付かないことは確かめてある。個々の投稿の画面は開かない。

Classi のログインは「ブラウザを閉じると消える」Cookie で持たれている。このままだと取得のたびに Google で
入り直すことになり、Classi のログイン履歴（直近10件しか見えない）が取得で埋まって、本人が自分のログインを
確かめられなくなる。閉じる前に Cookie を書き出し、次に開いたときに戻す。
"""
import json
import os
import threading
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError

from . import browser, log
from .config import settings
from .rpc import JST
from .store import sync_lock

HOME_URL = "https://platform.classi.jp/"
NEWMESSAGES = "/api/v2/groups/newmessages"
# 新着一覧は全グループ合わせて25件しか返らない。さかのぼる方法はまだ見つけていない
NEWMESSAGES_SIZE = 25

EMPTY = {"posts": {}, "fetched_at": None, "gap": None}


class LoginFailed(RuntimeError):
    def __init__(self, detail: str = ""):
        super().__init__("Classi に自動で入れませんでした" + (f"（{detail}）" if detail else "")
                         + "。`classi login` で、開いたブラウザから一度入ってください。")


def load() -> dict:
    try:
        with open(settings.classi_file, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return json.loads(json.dumps(EMPTY))
    for key, value in EMPTY.items():
        data.setdefault(key, json.loads(json.dumps(value)))
    return data


def save(data: dict) -> None:
    settings.home.mkdir(parents=True, exist_ok=True)
    tmp = settings.classi_file.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, settings.classi_file)


# ---- ログイン ----

def _host(page) -> str:
    try:
        return urlparse(page.url).hostname or ""
    except PlaywrightError:
        return ""


def _save_cookies(context) -> None:
    try:
        cookies = [c for c in context.cookies() if c.get("domain", "").lstrip(".").endswith("classi.jp")]
    except PlaywrightError:
        return
    if not cookies:
        return
    settings.home.mkdir(parents=True, exist_ok=True)
    path = settings.classi_cookie_file
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cookies, f)
    os.replace(tmp, path)


def _restore_cookies(context) -> None:
    try:
        cookies = json.loads(settings.classi_cookie_file.read_text())
    except (OSError, ValueError):
        return
    try:
        context.add_cookies(cookies)
    except PlaywrightError as e:
        log.info(f"（Classi のログイン情報を戻せませんでした: {e}）")


def get_text(page, path: str) -> tuple[int, str]:
    return page.evaluate(
        "async p => { const r = await fetch(p, {credentials: 'include'});"
        " return [r.status, await r.text()]; }", path)


def get_json(page, path: str):
    status, body = get_text(page, path)
    if status != 200:
        raise RuntimeError(f"Classi {path}: HTTP {status}")
    return json.loads(body)


def _logged_in(page) -> bool:
    if _host(page) != "platform.classi.jp":
        return False
    try:
        return get_text(page, "/api/user/info")[0] == 200
    except PlaywrightError:
        return False


def _sso(context, page) -> None:
    """Google のアカウントで入る。ボタンを押すと Google の画面がポップアップで開く。"""
    log.info("Classi に Google のアカウントで入ります…")
    try:
        with context.expect_page(timeout=20_000) as popup_info:
            page.get_by_text("Googleのアカウント").first.click()
    except PlaywrightError as e:
        raise LoginFailed(f"ログイン画面の「Googleのアカウント」が押せない: {str(e).splitlines()[0]}")
    popup = popup_info.value
    for _ in range(40):
        if popup.is_closed():
            break
        # ログインが済むとポップアップは自分で閉じるので、どの操作の途中で閉じてもよいようにする
        try:
            host = _host(popup)
            if "accountchooser" in popup.url:
                # アカウントの欄は li の中の button（data-identifier は付いていない）
                buttons = popup.locator("li button")
                if buttons.count():
                    buttons.first.click()
            elif host.startswith("accounts.") and popup.locator("input[type=email], input[type=password]").count():
                raise browser.NeedLogin()
        except PlaywrightError:
            if popup.is_closed():
                break
            raise
        page.wait_for_timeout(1000)
    try:
        page.wait_for_url("https://platform.classi.jp/**", timeout=30_000)
        page.wait_for_load_state("networkidle", timeout=30_000)
    except PlaywrightError:
        raise LoginFailed(f"ログインのあと {_host(page) or '不明な画面'} で止まった")


def ensure_page(context):
    """ログイン済みの Classi のページを返す。"""
    _restore_cookies(context)
    page = context.new_page()
    page.goto(HOME_URL, wait_until="networkidle", timeout=60_000)
    if not _logged_in(page):
        _sso(context, page)
        if not _logged_in(page):
            raise LoginFailed(f"{_host(page) or '不明な画面'} に着いた")
    _save_cookies(context)
    return page


def login(timeout_minutes: float = 15) -> None:
    """画面を出して、本人に Classi へ入ってもらう。自動で入れないときのためのもの。"""
    entered = threading.Event()

    def wait_enter():
        try:
            input()
        except EOFError:
            return
        entered.set()

    with sync_lock(wait_seconds=30):
        with browser.open_context(headless=False) as context:
            _restore_cookies(context)
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
            log.info("開いたブラウザで、Classi に「Googleのアカウント」で入ってください。")
            log.info("Classi のホーム画面が出たら自動で閉じます。閉じないときは、ここで Enter を押してください。")
            threading.Thread(target=wait_enter, daemon=True).start()
            deadline = time.monotonic() + timeout_minutes * 60
            while time.monotonic() < deadline and not entered.is_set():
                pages = [p for p in context.pages if not p.is_closed()]
                if any(_logged_in(p) for p in pages if _host(p) == "platform.classi.jp"):
                    break
                (pages[0] if pages else page).wait_for_timeout(1000)
            else:
                if not entered.is_set():
                    raise TimeoutError(f"{timeout_minutes:.0f}分以内にログインが終わりませんでした。")
            _save_cookies(context)
            check = context.new_page()
            check.goto(HOME_URL, wait_until="networkidle", timeout=60_000)
            if not _logged_in(check):
                raise RuntimeError("まだ Classi に入れていないようです。もう一度 classi login を試してください。")
    log.info("Classi に入れました。")


# ---- 取り込み ----

def _jst(value: Optional[str]) -> Optional[str]:
    # Classi は「2026-10-29 16:16:12」とタイムゾーン無しの日本時間で返す
    if not value:
        return value
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.isoformat()


def to_post(item: dict) -> dict:
    """新着一覧の1件を、保存する形にする。既読・既読数は本人の操作の記録なので持たない。"""
    m = item["message"]
    body = m.get("body") or {}
    group = item.get("group") or {}
    post = {
        "id": str(m["id"]),
        "group": group.get("name") or "",
        "created_at": _jst(m.get("created_at")),
        "sender": (m.get("user") or {}).get("name") or "",
        "type": m.get("type"),
        "text": body.get("text") or "",
        "edited": bool(m.get("edited")),
        "comment_count": m.get("comment_count") or 0,
        "attachments": [{"entry_cd": a["entry_cd"], "name": a.get("file_name") or a["entry_cd"],
                         "download_url": a.get("download_url") or ""}
                        for a in body.get("attach") or [] if a.get("entry_cd")],
    }
    # type 3 はアンケートの告知。回答画面へのリンクだけ持つ
    if body.get("title"):
        post["title"] = body["title"]
    if body.get("url"):
        post["url"] = body["url"]
    return post


def merge(data: dict, items: list[dict], now: datetime) -> dict:
    """新着一覧を手元のデータに足す。新着から外れた投稿も消さずに残す。"""
    posts = data["posts"]
    had_posts = bool(posts)
    got = [to_post(item) for item in items]
    new = [p for p in got if p["id"] not in posts]
    for p in got:
        posts[p["id"]] = p
    # 一覧がいっぱいで、しかも全部が知らない投稿なら、その前にも知らない投稿があったかもしれない
    if had_posts and len(got) >= NEWMESSAGES_SIZE and len(new) == len(got):
        data["gap"] = {"found_at": now.isoformat(),
                       "before": min((p["created_at"] or "") for p in got)}
    data["fetched_at"] = now.isoformat()
    return {"fetched": len(got), "new": len(new), "posts": len(posts)}


def sync(wait_seconds: float = 0) -> dict:
    with sync_lock(wait_seconds=wait_seconds):
        data = load()
        with browser.open_context() as context:
            try:
                page = ensure_page(context)
                items = get_json(page, NEWMESSAGES)
            finally:
                _save_cookies(context)
        result = merge(data, items, datetime.now(JST).replace(microsecond=0))
        save(data)
        return result


def refresh_if_stale(max_minutes: Optional[float] = None, wait_seconds: float = 120) -> str:
    """古ければ取り直す。失敗しても手元のデータで答えられるよう、例外ではなく注記を返す。"""
    max_minutes = settings.stale_minutes if max_minutes is None else max_minutes
    fetched = load().get("fetched_at")
    try:
        age = (datetime.now(JST) - datetime.fromisoformat(fetched)).total_seconds() / 60 if fetched else None
    except ValueError:
        age = None
    if age is not None and 0 <= age < max_minutes:
        return ""
    try:
        sync(wait_seconds=wait_seconds)
        return ""
    except Exception as e:
        return f"（Classi から取り直せませんでした: {e} 手元のデータで答えます）"


def find_attachment(data: dict, entry_cd: str) -> Optional[tuple[dict, dict]]:
    for post in data["posts"].values():
        for a in post.get("attachments", []):
            if a["entry_cd"] == entry_cd:
                return post, a
    return None


def download(entry_cd: str):
    """添付を利用者のダウンロードフォルダに保存し、そのパスを返す。"""
    from .download import DownloadError, MAX_BYTES, _safe, _unique
    found = find_attachment(load(), entry_cd)
    if not found:
        raise DownloadError(f"添付 {entry_cd} が見つかりません。classi show で投稿の添付を確かめてください。")
    _, att = found
    url = att["download_url"]
    if not url:
        raise DownloadError("この添付にはダウンロードの URL がありません。")
    with sync_lock(wait_seconds=120):
        with browser.open_context() as context:
            try:
                page = ensure_page(context)
                full = url if url.startswith("http") else "https://platform.classi.jp" + url
                if not (urlparse(full).hostname or "").endswith("classi.jp"):
                    raise DownloadError(f"Classi の外の URL です: {full}")
                resp = page.request.get(full, timeout=300_000)
                if not resp.ok:
                    raise DownloadError(f"Classi が HTTP {resp.status} を返しました。")
                body = resp.body()
            finally:
                _save_cookies(context)
    if len(body) > MAX_BYTES:
        raise DownloadError("大きすぎます。Classi の画面から開いてください。")
    out_dir = settings.downloads / "classi"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = _unique(out_dir / _safe(att["name"]))
    path.write_bytes(body)
    return path
