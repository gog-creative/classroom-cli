"""添付の中身から検索用の文字を取り出し、保存データに書き足す（ファイルそのものは残さない）。

Classroom は資料（materials）の1件ごとに、Classi は添付（attachments）の1件ごとに "text" を持つ。
無ければまだ読んでいない、None は読めない種類（画像・動画・リンクなど）か取れなかったもの、
"" は文字が無い（スキャンした PDF など）。
"""
from . import filetext, log
from .download import _EXPORT, fetch
from .browser import NeedLogin

PER_SYNC = 20
SAVE_EVERY = 10


def _classroom_readable(m: dict) -> bool:
    return (m.get("kind") == "drive" and bool(m.get("file_id"))
            and (m.get("mime") in _EXPORT or filetext.kind(m.get("name") or "", m.get("mime") or "") is not None))


def classroom_pending(data: dict) -> list[dict]:
    posts = sorted(data["posts"].values(), key=lambda p: p.get("date") or "", reverse=True)
    return [m for p in posts for m in p.get("materials") or [] if "text" not in m]


def classi_pending(data: dict) -> list[dict]:
    posts = sorted(data["posts"].values(), key=lambda p: p.get("created_at") or "", reverse=True)
    return [a for p in posts for a in p.get("attachments") or [] if "text" not in a]


def fill_classroom(page, data: dict, limit=None, save=None) -> int:
    def read(m):
        if not _classroom_readable(m):
            return None
        body, _ = fetch(page, m["file_id"], m.get("mime") or "")
        return filetext.extract(body, m.get("name") or "", "application/pdf" if m.get("mime") in _EXPORT else m.get("mime") or "")
    return _fill(classroom_pending(data), read, limit, save)


def fill_classi(page, data: dict, limit=None, save=None) -> int:
    from .classi import fetch_attachment

    def read(a):
        if filetext.kind(a["name"]) is None:
            return None
        return filetext.extract(fetch_attachment(page, a), a["name"])
    return _fill(classi_pending(data), read, limit, save)


def _fill(items: list[dict], read, limit, save) -> int:
    """新しい投稿の添付から順に読む。読めなかった添付は None にして、次から読みに行かない。"""
    todo = items if limit is None else items[:limit]
    for i, item in enumerate(todo, 1):
        try:
            text = read(item)
        except NeedLogin:
            raise
        except Exception as e:
            log.info(f"  読めませんでした: {item.get('name')}（{e}）")
            text = None
        item["text"] = text
        if save and i % SAVE_EVERY == 0:
            save()
            log.info(f"  添付の文字: {i}/{len(todo)}件")
    return len(todo)
