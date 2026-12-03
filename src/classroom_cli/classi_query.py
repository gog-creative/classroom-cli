"""Classi の保存データを、人と AI のどちらが読んでも分かる文章にする（書き方は query.py と同じ）。"""
import re
from datetime import datetime
from typing import Optional

from .query import _WEEKDAYS, _ago, _norm, _preview, _snippet, _when
from .rpc import JST

_YEAR = re.compile(r"^\d{4}年度\s*")


def _now() -> datetime:
    return datetime.now(JST)


def _group(name: str) -> str:
    return _YEAR.sub("", name or "") or "グループ不明"


def _header(data: dict, now: datetime) -> str:
    today = f"{now.year}-{now.month:02d}-{now.day:02d}({_WEEKDAYS[now.weekday()]}) {now.strftime('%H:%M')}"
    lines = [f"Classi 校内グループ（今年度に参加しているグループ） / 今日={today} / データ最終更新={_ago(data.get('fetched_at'), now)}"
             f" / 保存{len(data['posts'])}件"]
    pending = [g["name"] for g in data.get("groups", {}).values() if not g.get("complete")]
    if pending:
        lines.append("注意: 「" + "」「".join(pending) + "」は過去の連絡をまだ読み切っていません"
                     "（次の取得で続きを読みます）")
    return "\n".join(lines)


def _files(post: dict) -> str:
    files = post.get("attachments") or []
    if not files:
        return "添付0"
    return f"添付{len(files)}(" + ", ".join(a["name"] for a in files) + ")"


def _line(post: dict, now: datetime) -> str:
    return (f"#{post['id']}  {_when(post.get('created_at'), now)}  [{_group(post['group'])}]  "
            f"{post.get('sender') or '投稿者不明'}  {_files(post)}")


def _sorted(data: dict) -> list[dict]:
    return sorted(data["posts"].values(), key=lambda p: p.get("created_at") or "", reverse=True)


def _filtered(data: dict, group: Optional[str], since: Optional[str]) -> list[dict]:
    key = _norm(group) if group else None
    return [p for p in _sorted(data)
            if (key is None or key in _norm(p["group"]))
            and (not since or (p.get("created_at") or "")[:10] >= since[:10])]


def list_posts(data: dict, group: Optional[str] = None, since: Optional[str] = None,
               limit: int = 20, offset: int = 0) -> str:
    now = _now()
    posts = _filtered(data, group, since)
    lines = [_header(data, now)]
    if group or since:
        lines.append("絞り込み: " + "、".join(x for x in [f"グループ「{group}」" if group else "",
                                                     f"{since} 以降" if since else ""] if x)
                     + f" → {len(posts)}件")
    page = posts[offset:offset + limit]
    if not page:
        lines.append("（該当する連絡はありません）")
    for p in page:
        title = f"【{p['title']}】" if p.get("title") else ""
        lines += [_line(p, now), f"  {title}{_preview(p.get('text')) or '（本文なし）'}"]
    if len(posts) > offset + limit:
        lines.append(f"（続きあり: offset={offset + limit}）")
    return "\n".join(lines)


def search(data: dict, query: str, group: Optional[str] = None, limit: int = 20) -> str:
    """題名・本文・添付の名前と中身の部分一致（空白区切りは AND、全角半角・大文字小文字はそろえる）。"""
    now = _now()
    terms = [_norm(w) for w in (query or "").split() if w]
    hits = []
    for p in _filtered(data, group, None):
        fields = [("", p.get("title") or ""), ("", p.get("text") or "")]
        for a in p.get("attachments", []):
            fields.append(("添付の名前: ", a["name"]))
            if a.get("text"):
                fields.append((f"添付「{a['name']}」の中身: ", a["text"]))
        if terms and all(t in _norm("\n".join(f for _, f in fields)) for t in terms):
            snip = next((label + s for label, f in fields if (s := _snippet(f, terms))), None)
            hits.append((p, snip))
    lines = [_header(data, now), f"「{query}」の検索結果 {len(hits)}件（題名・本文・添付の名前と中身）"]
    for p, snip in hits[:limit]:
        lines += [_line(p, now), f"  一致: {snip or _preview(p.get('text'))}"]
    if not hits:
        lines.append("（一致する連絡はありません）")
    unread = sum(1 for p in data["posts"].values() for a in p.get("attachments", []) if "text" not in a)
    if unread:
        lines.append(f"（中身をまだ読んでいない添付が{unread}件あり、その中身は探せていません。classi texts で読めます）")
    return "\n".join(lines)


def get_post(data: dict, post_id: str) -> str:
    post = data["posts"].get(str(post_id).lstrip("#"))
    if post is None:
        return f"Classi の連絡 #{post_id} は手元にありません。"
    now = _now()
    lines = [_line(post, now) + ("  （編集済み）" if post.get("edited") else "")]
    if post.get("title"):
        lines.append(f"題名: {post['title']}")
    lines += ["", post.get("text") or "（本文なし）"]
    if post.get("url"):
        lines.append(f"\nリンク: {post['url']}")
    if post.get("attachments"):
        lines.append("\n添付（ダウンロードは entry_cd を指定）:")
        lines += [f"- {a['name']}（entry_cd={a['entry_cd']}）" for a in post["attachments"]]
    if post.get("comment_count"):
        lines.append(f"\nコメント{post['comment_count']}件（本文は取り込んでいない）")
    return "\n".join(lines)
