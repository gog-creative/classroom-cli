import email.message
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import browser, store
from .config import settings

# Google ドキュメント類はそのままでは落とせないので PDF に書き出す
_EXPORT = {
    "application/vnd.google-apps.kix": "https://docs.google.com/document/d/{}/export?format=pdf",
    "application/vnd.google-apps.document": "https://docs.google.com/document/d/{}/export?format=pdf",
    "application/vnd.google-apps.ritz": "https://docs.google.com/spreadsheets/d/{}/export?format=pdf",
    "application/vnd.google-apps.spreadsheet": "https://docs.google.com/spreadsheets/d/{}/export?format=pdf",
    "application/vnd.google-apps.punch": "https://docs.google.com/presentation/d/{}/export/pdf",
    "application/vnd.google-apps.presentation": "https://docs.google.com/presentation/d/{}/export/pdf",
}
MAX_BYTES = 200 * 1024 * 1024


class DownloadError(RuntimeError):
    pass


def _filename(headers: dict) -> str:
    value = headers.get("content-disposition") or ""
    if not value:
        return ""
    # 日本語の名前は filename* に入り、filename の方は "___.pdf" のような代わりの名前になっていることがある
    m = re.search(r"filename\*\s*=\s*([\w-]+)'[^']*'([^;]+)", value, re.I)
    if m:
        try:
            return unquote(m.group(2).strip().strip('"'), encoding=m.group(1))
        except LookupError:
            pass
    msg = email.message.Message()
    msg["content-disposition"] = value
    name = msg.get_filename() or ""
    # UTF-8 のまま送られた名前は、1バイトずつの文字として届いて化ける
    try:
        return name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _safe(name: str) -> str:
    # Windows でファイル名に使えない文字
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or "download"


def _unique(path: Path) -> Path:
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def fetch(page, file_id: str, mime: str = ""):
    """Drive の中身を取る。(中身, 応答のヘッダ)。Google ドキュメント類は PDF に書き出す。"""
    url = (_EXPORT[mime].format(file_id) if mime in _EXPORT
           else f"https://drive.google.com/uc?export=download&id={file_id}")
    resp = page.context.request.get(url, timeout=300_000, max_redirects=10)
    host = urlparse(resp.url).hostname or ""
    if host.startswith("accounts."):
        raise browser.NeedLogin()
    if not resp.ok:
        raise DownloadError(f"Drive が HTTP {resp.status} を返しました（権限が無いか、消えたファイルです）。")
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
    if ctype == "text/html":
        raise DownloadError("ファイルの代わりに画面が返りました。大きいファイルの確認画面か、"
                            "権限の無いファイルです。ブラウザで開いてください: "
                            f"https://drive.google.com/file/d/{file_id}/view")
    body = resp.body()
    if len(body) > MAX_BYTES:
        raise DownloadError("大きすぎます。ブラウザで開いてください。")
    return body, resp.headers


def download(file_id: str, mime: str = "", name: str = "", out_dir: Path | None = None) -> Path:
    with store.sync_lock(wait_seconds=120):
        with browser.logged_in_page() as page:
            body, headers = fetch(page, file_id, mime)
    # Classroom が持っている名前（一覧に出ているもの）を優先する。Drive の応答の名前は形式によって化ける
    filename = name or _filename(headers) or file_id
    if mime in _EXPORT and not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    out_dir = out_dir or settings.downloads
    out_dir.mkdir(parents=True, exist_ok=True)
    path = _unique(out_dir / _safe(filename))
    path.write_bytes(body)
    return path
