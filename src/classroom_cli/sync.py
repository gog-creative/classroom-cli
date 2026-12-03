from datetime import datetime, timedelta

from . import browser, log, store
from .config import settings
from .courses import list_courses
from .rpc import JST, ClassroomRpc, collect_stream

FULL_EVERY = timedelta(days=1)
BATCH = 60


def _now() -> datetime:
    return datetime.now(JST).replace(microsecond=0)


def _parse(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def sync(full: bool = False, wait_seconds: float = 0, only: set | None = None, texts: int | None = 0) -> dict:
    """only にクラス ID を渡すと、そのクラスだけ差分で取り直す（選んでいないクラスでもよい）。
    texts: 取得のあとで、資料の中身を何件まで読むか（0 は読まない、None は全部）。"""
    from . import texts as filetexts
    with store.sync_lock(wait_seconds=wait_seconds):
        data = store.load()
        if only:
            full = deep = False
        else:
            last_full = _parse(data.get("last_full"))
            # 消えた投稿を見つけるのは全件取得だけなので、1日1回は回す。
            # 全部のコメントを取り直すのは、初回と、利用者が --full を指定したときだけ
            deep = full or last_full is None
            full = deep or _now() - last_full > FULL_EVERY
        with browser.logged_in_page() as page:
            result = _sync(page, data, full, deep, only)
            store.save(data)
            try:
                result["texts"] = (filetexts.fill_classroom(page, data, texts, save=lambda: store.save(data))
                                   if texts != 0 else 0)
            finally:
                store.save(data)
        result["texts_pending"] = len(filetexts.classroom_pending(data))
        return result


def _sync(page, data: dict, full: bool, deep: bool = None, only: set | None = None) -> dict:
    deep = full if deep is None else deep
    now = _now()
    if only:
        # クラスの一覧はもう知っているので、ホーム画面のリンクを待たない
        courses = None
        active = [data["courses"][cid] for cid in sorted(only) if cid in data["courses"]]
    else:
        courses = list_courses(page)
        if not courses:
            raise RuntimeError("クラスが1つも見つかりませんでした（ホーム画面の形が変わった可能性があります）。")
        selected = data.get("selected")
        active = [c for c in courses if selected is None or c["id"] in selected]
    active_ids = {c["id"] for c in active}
    rpc = ClassroomRpc(page, settings.concurrency)
    old_posts: dict = data["posts"]
    # 今回取りに行かないクラスの投稿は、そのまま残す（選んでいないクラスも、聞かれたときに一から取らずに済む）
    posts: dict[str, dict] = {pid: p for pid, p in old_posts.items() if p.get("course_id") not in active_ids}
    if full and courses:
        alive = {c["id"] for c in courses}
        posts = {pid: p for pid, p in posts.items() if p.get("course_id") in alive}
    changed: set[str] = set()

    log.info(f"{'全件' if full else '差分'}取得: " + "、".join(c["name"] for c in active))
    for course in active:
        cid = course["id"]
        previous = {pid: p for pid, p in old_posts.items() if p.get("course_id") == cid}
        got = collect_stream(rpc, cid, previous=None if full else previous)
        if not full:
            posts.update(previous)
        for pid, post in got.items():
            old = previous.get(pid)
            if old is not None:
                post["comments"] = old.get("comments", [])
                if old.get("updated") == post["updated"] and "materials" in old:
                    post["materials"] = old["materials"]
            if old is None or old.get("updated") != post["updated"]:
                changed.add(pid)
            posts[pid] = post
        log.info(f"  {course['name']}: {len(got)}件")

    # 毎日の全件取得の目的は消えた投稿の確認（一覧を読むだけで済む）。コメントは差分と同じ範囲しか見ない
    recent = (now - timedelta(days=settings.comment_days)).isoformat()
    mine = [pid for pid, p in posts.items() if p["course_id"] in active_ids]
    comment_targets = [pid for pid in mine
                       if deep or pid in changed or posts[pid]["date"] >= recent]
    for pid, comments in _batched("コメント", rpc.comments_many, posts, comment_targets):
        posts[pid]["comments"] = comments

    material_targets = [pid for pid in mine if "materials" not in posts[pid]]
    for pid, materials in _batched("添付", rpc.materials_many, posts, material_targets):
        posts[pid]["materials"] = materials

    users: dict = data["users"]
    wanted = set()
    for p in posts.values():
        wanted.add(p.get("sender"))
        wanted.update(c.get("sender") for c in p.get("comments") or [])
    wanted = sorted(u for u in wanted if u and u.isdigit() and u not in users)
    for i in range(0, len(wanted), 100):
        users.update(rpc.users(wanted[i:i + 100]))

    added = len(set(posts) - set(old_posts))
    if courses:
        data["courses"] = {c["id"]: c for c in courses}
    data["posts"] = posts
    for cid in active_ids:
        data["synced"][cid] = now.isoformat()
    if not only:
        data["updated_at"] = now.isoformat()
        if full:
            data["last_full"] = now.isoformat()
    return {"full": full, "courses": len(active), "posts": len(posts),
            "new": added, "changed": len(changed)}


def fetch_courses() -> list[dict]:
    """クラスの一覧だけを取り直す（選ぶ画面のため。投稿は取らない）。"""
    with store.sync_lock(wait_seconds=30):
        with browser.logged_in_page() as page:
            courses = list_courses(page)
        data = store.load()
        data["courses"] = {c["id"]: c for c in courses}
        store.save(data)
    return courses


def _batched(label: str, fetch, posts: dict, targets: list):
    """投稿1件に1リクエストかかるので、進み具合を出しながら少しずつ取る。"""
    total = len(targets)
    for i in range(0, total, BATCH):
        keys = [(pid, posts[pid]["course_id"]) for pid in targets[i:i + BATCH]]
        yield from fetch(keys).items()
        log.info(f"  {label}: {min(i + BATCH, total)}/{total}件")


def _stale(value, max_minutes: float) -> bool:
    dt = _parse(value)
    return dt is None or (_now() - dt).total_seconds() / 60 >= max_minutes


def ensure_fresh(course: str | None = None, post_id: str | None = None, wait_seconds: float = 120) -> str:
    """問い合わせの前に呼ぶ。クラスが分かっていればそのクラスだけ、分からなければ選んだクラス全部を見る。"""
    from .query import match_courses
    data = store.load()
    ids = None
    if post_id:
        post = data["posts"].get(str(post_id).lstrip("#"))
        ids = {post["course_id"]} if post else None
    elif course:
        # 知らない名前なら、クラスの一覧ごと取り直す（新しいクラスかもしれない）
        ids = match_courses(data, course) or None
    return refresh_if_stale(settings.stale_minutes, wait_seconds, ids)


def refresh_if_stale(max_minutes: float, wait_seconds: float = 120, course_ids: set | None = None) -> str:
    """古ければ取り直す。course_ids を渡すと、そのうち古いクラスだけを取り直す。
    失敗しても手元のデータで答えられるよう、例外ではなく注記を返す。"""
    data = store.load()
    if course_ids:
        stale = {cid for cid in course_ids if _stale(data["synced"].get(cid), max_minutes)}
        if not stale:
            return ""
        kwargs = {"only": stale}
    else:
        if not _stale(data.get("updated_at"), max_minutes):
            return ""
        kwargs = {}
    try:
        sync(wait_seconds=wait_seconds, **kwargs)
        return ""
    except browser.NeedLogin as e:
        return f"（取り直せませんでした: {e} 手元のデータで答えます）"
    except Exception as e:
        return f"（取り直せませんでした: {type(e).__name__}: {e} 手元のデータで答えます）"
