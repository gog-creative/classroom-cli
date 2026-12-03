"""保存したデータを読んで、人と AI のどちらが読んでも分かる文章にする。

日時には「今日」「3日前」を添え、先頭に基準日とデータの鮮度を書く。
読む側に日付の逆算をさせないためと、取得が止まっていても古いと気づけるようにするため。
"""
import unicodedata
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from .rpc import JST

_WEEKDAYS = "月火水木金土日"
PREVIEW = 120
CONTEXT = 60


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").casefold()


def _parse(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _when(value: Optional[str], now: datetime) -> str:
    dt = _parse(value)
    if dt is None:
        return value or "日時不明"
    dt = dt.astimezone(JST)
    days = (now.date() - dt.date()).days
    clock = dt.strftime("%H:%M")
    if days == 0:
        return f"今日 {clock}"
    if days == 1:
        return f"昨日 {clock}"
    stamp = f"{dt.month}/{dt.day}({_WEEKDAYS[dt.weekday()]}) {clock}"
    if dt.year != now.year:
        stamp = f"{dt.year}/" + stamp
    return f"{stamp}・{days}日前" if 2 <= days <= 6 else stamp


def _ago(value, now) -> str:
    dt = _parse(value)
    if dt is None:
        return "未取得"
    minutes = int((now - dt).total_seconds() // 60)
    if minutes < 1:
        return "たった今"
    if minutes < 60:
        return f"{minutes}分前"
    if minutes < 60 * 24:
        return f"約{minutes // 60}時間前"
    return f"{minutes // (60 * 24)}日前"


def _header(data: dict, now: datetime, ids: Optional[set] = None) -> str:
    today = f"{now.year}-{now.month:02d}-{now.day:02d}({_WEEKDAYS[now.weekday()]}) {now.strftime('%H:%M')}"
    if ids:
        # 絞り込んだクラスのうち、いちばん古い取得日時
        times = [data.get("synced", {}).get(cid) for cid in ids]
        updated = None if not all(times) else min(times)
    else:
        updated = data.get("updated_at")
    return f"今日={today} / データ最終更新={_ago(updated, now)}"


def _sender(data: dict, sender_id: str) -> str:
    name = data["users"].get(sender_id)
    if name:
        return name
    return "（退会したアカウント）" if name == "" else "投稿者不明"


def _course_name(data: dict, cid: str) -> str:
    c = data["courses"].get(cid)
    return c["name"] if c else f"クラス {cid}"


def _preview(text: str, limit: int = PREVIEW) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _counts(post: dict) -> str:
    bits = [f"コメント{len(post.get('comments') or [])}"]
    materials = post.get("materials")
    if materials is None:
        bits.append("添付未確認")
    elif materials:
        kinds = sorted({m["kind"] for m in materials})
        bits.append(f"添付{len(materials)}({', '.join(kinds)})")
    else:
        bits.append("添付0")
    return " ".join(bits)


def match_courses(data: dict, course: Optional[str]) -> Optional[set]:
    if not course:
        return None
    key = _norm(course)
    return {cid for cid, c in data["courses"].items() if key in _norm(c["name"]) or key == cid}


def _filtered(data: dict, course: Optional[str], since: Optional[str]) -> list[dict]:
    ids = match_courses(data, course)
    posts = [p for p in data["posts"].values()
             if (ids is None or p["course_id"] in ids)
             and (not since or p["date"][:10] >= since[:10])]
    posts.sort(key=lambda p: p["date"], reverse=True)
    return posts


def _no_course(data: dict, course: str) -> str:
    names = "、".join(c["name"] for c in data["courses"].values()) or "（まだ取得していません）"
    return f"「{course}」に当たるクラスがありません。クラス: {names}"


def _line(data: dict, post: dict, now: datetime) -> list[str]:
    head = (f"#{post['id']}  {_when(post['date'], now)}  [{_course_name(data, post['course_id'])}]  "
            f"{_sender(data, post['sender'])}  {_counts(post)}")
    title = f"【{post['title']}】" if post.get("title") else ""
    lines = [head, f"  {title}{_preview(post.get('text')) or '（本文なし）'}"]
    names = _material_names(post.get("materials") or [])
    if names:
        lines.append(f"  添付: {names}")
    return lines


_KIND_LABEL = {"youtube": "動画", "form": "フォーム", "link": "リンク"}
LIST_MATERIALS = 3
NAME_CHARS = 30


def _material_names(materials: list[dict]) -> str:
    parts = []
    for m in materials[:LIST_MATERIALS]:
        name = m.get("name") or ""
        if name == m.get("url") or not name:
            # 名前の無いリンクは URL そのものが入っている。長いのでサイト名だけにする
            name = urlparse(m.get("url") or "").hostname or "（名前なし）"
        if len(name) > NAME_CHARS:
            name = name[:NAME_CHARS] + "…"
        label = _KIND_LABEL.get(m.get("kind"))
        parts.append(f"{name}（{label}）" if label else name)
    rest = len(materials) - LIST_MATERIALS
    if rest > 0:
        parts.append(f"ほか{rest}件")
    return " / ".join(parts)


def courses(data: dict) -> str:
    now = datetime.now(JST)
    lines = ["同期しているクラス", _header(data, now), ""]
    counts: dict[str, int] = {}
    latest: dict[str, str] = {}
    for p in data["posts"].values():
        counts[p["course_id"]] = counts.get(p["course_id"], 0) + 1
        latest[p["course_id"]] = max(latest.get(p["course_id"], ""), p["date"])
    selected = data.get("selected")
    skipped = []
    for cid, c in sorted(data["courses"].items(), key=lambda kv: latest.get(kv[0], ""), reverse=True):
        if selected is not None and cid not in selected:
            skipped.append(c["name"])
            continue
        last = _when(latest[cid], now) if cid in latest else "投稿なし"
        lines.append(f"- {c['name']}  投稿{counts.get(cid, 0)}件  最新 {last}")
    if skipped:
        lines += ["", f"同期していないクラス {len(skipped)}件: " + "、".join(skipped)]
    return "\n".join(lines)


def list_posts(data: dict, course: Optional[str] = None, since: Optional[str] = None,
               limit: int = 20, offset: int = 0) -> str:
    now = datetime.now(JST)
    if course and not match_courses(data, course):
        return _no_course(data, course)
    posts = _filtered(data, course, since)
    head = "投稿（新しい順）"
    if course:
        head += f" / クラス「{course}」"
    if since:
        head += f" / {since} 以降"
    lines = [head, _header(data, now, match_courses(data, course)) + f" / 該当{len(posts)}件", ""]
    page = posts[offset:offset + limit]
    if not page:
        lines.append("該当する投稿はありません。")
    for p in page:
        lines += _line(data, p, now)
    if offset + limit < len(posts):
        lines += ["", f"続きは offset={offset + limit}"]
    return "\n".join(lines)


def _snippet(text: str, terms: list[str]) -> Optional[str]:
    flat = " ".join((text or "").split())
    low = _norm(flat)
    for t in terms:
        i = low.find(t)
        if i >= 0:
            start = max(0, i - CONTEXT)
            end = min(len(flat), i + len(t) + CONTEXT)
            return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")
    return None


def search(data: dict, query: str, course: Optional[str] = None, limit: int = 20) -> str:
    """空白区切りは AND。本文・タイトル・コメント・資料の名前と中身を見る。全角半角・大文字小文字はそろえる。"""
    now = datetime.now(JST)
    if course and not match_courses(data, course):
        return _no_course(data, course)
    terms = [_norm(t) for t in query.split() if t.strip()]
    hits = []
    for p in _filtered(data, course, None):
        comments = p.get("comments") or []
        names = [m["name"] for m in p.get("materials") or []]
        contents = [m.get("text") or "" for m in p.get("materials") or []]
        haystack = _norm(" ".join([p.get("title", ""), p.get("text", "")]
                                  + [c["text"] for c in comments] + names + contents))
        if all(t in haystack for t in terms):
            hits.append(p)
    lines = [f"「{query}」の検索結果 {len(hits)}件（新しい順）", _header(data, now, match_courses(data, course)), ""]
    if not hits:
        lines.append("見つかりませんでした。言い換え（略称・漢字とかな）や、クラスの絞り込みを外して試してください。")
    for p in hits[:limit]:
        lines += _line(data, p, now)
        body = f"{p.get('title', '')} {p.get('text', '')}"
        if _snippet(body, terms) is None:
            for c in p.get("comments") or []:
                snip = _snippet(c["text"], terms)
                if snip:
                    lines.append(f"  コメントが一致（{_sender(data, c['sender'])}）: 「{snip}」")
                    break
            else:
                for m in p.get("materials") or []:
                    if any(t in _norm(m["name"]) for t in terms):
                        lines.append(f"  添付の名前が一致: {m['name']}")
                        break
                    snip = _snippet(m.get("text") or "", terms)
                    if snip:
                        lines.append(f"  添付「{m['name']}」の中身が一致: 「{snip}」")
                        break
        elif not any(t in _norm(_preview(body)) for t in terms):
            lines.append(f"  本文の続きが一致: 「{_snippet(body, terms)}」")
    if len(hits) > limit:
        lines += ["", f"ほか {len(hits) - limit}件"]
    unread = sum(1 for p in data["posts"].values() for m in p.get("materials") or [] if "text" not in m)
    if unread:
        lines += ["", f"（中身をまだ読んでいない資料が{unread}件あり、その中身は探せていません。classroom texts で読めます）"]
    return "\n".join(lines)


def get_post(data: dict, post_id: str) -> str:
    post = data["posts"].get(str(post_id).lstrip("#"))
    if post is None:
        return f"投稿 {post_id} は見つかりません。"
    now = datetime.now(JST)
    course = data["courses"].get(post["course_id"])
    lines = [f"#{post['id']}  {_when(post['date'], now)}  [{_course_name(data, post['course_id'])}]  "
             f"{_sender(data, post['sender'])}"]
    if post.get("updated") and post["updated"][:16] != post["date"][:16]:
        lines.append(f"（{_when(post['updated'], now)} に編集）")
    if course:
        lines.append(f"クラスのページ: {course['url']}")
    lines.append("")
    if post.get("title"):
        lines += [f"【{post['title']}】", ""]
    lines += [post.get("text") or "（本文なし）", ""]
    materials = post.get("materials")
    if materials is None:
        lines.append("添付: 未確認")
    elif not materials:
        lines.append("添付: なし")
    else:
        lines.append(f"添付 {len(materials)}件:")
        for m in materials:
            lines += _material_lines(m)
    comments = post.get("comments") or []
    if comments:
        lines.append(f"コメント {len(comments)}件（古い順）:")
        for c in comments:
            lines.append(f"  - {_when(c['date'], now)} {_sender(data, c['sender'])}: {c['text']}")
    else:
        lines.append("コメント: なし")
    return "\n".join(lines)


def _material_lines(m: dict) -> list[str]:
    mime = f" {m['mime']}" if m.get("mime") else ""
    out = [f"  - [{m['kind']}]{mime} {m['name']}", f"    {m['url']}"]
    if m.get("file_id"):
        out.append(f"    file_id={m['file_id']}")
    return out


def find_materials(data: dict, query: Optional[str] = None, course: Optional[str] = None,
                   kind: Optional[str] = None, limit: int = 30) -> str:
    """添付を投稿をまたいで探す。ファイル名と、その投稿の本文・タイトルの両方で当てる
    （「第3回のプリント」のように、ファイル名ではなく投稿の文に書いてあることが多いため）。"""
    now = datetime.now(JST)
    if course and not match_courses(data, course):
        return _no_course(data, course)
    terms = [_norm(t) for t in (query or "").split() if t.strip()]
    rows = []
    for p in _filtered(data, course, None):
        context = _norm(f"{p.get('title', '')} {p.get('text', '')}")
        for m in p.get("materials") or []:
            if kind and m["kind"] != kind:
                continue
            name = _norm(m["name"])
            if all(t in name or t in context for t in terms):
                rows.append((p, m))
    head = "資料" + (f"「{query}」" if query else "") + f" {len(rows)}件（新しい順）"
    lines = [head, _header(data, now, match_courses(data, course)), ""]
    if not rows:
        lines.append("見つかりませんでした。")
        pending = sum(1 for p in data["posts"].values() if "materials" not in p)
        if pending:
            lines.append(f"（添付をまだ確認していない投稿が {pending}件あります）")
    for p, m in rows[:limit]:
        title = f"【{p['title']}】" if p.get("title") else _preview(p.get("text"), 40)
        lines.append(f"{_when(p['date'], now)}  [{_course_name(data, p['course_id'])}]  "
                     f"#{p['id']} {title}")
        lines += _material_lines(m)
    if len(rows) > limit:
        lines += ["", f"ほか {len(rows) - limit}件。言葉かクラスで絞ってください。"]
    return "\n".join(lines)


def find_material(data: dict, file_id: str) -> Optional[tuple[dict, dict]]:
    for p in data["posts"].values():
        for m in p.get("materials") or []:
            if m.get("file_id") == file_id:
                return p, m
    return None
