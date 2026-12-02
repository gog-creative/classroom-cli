from datetime import datetime, timedelta

from . import browser, log, store
from .config import settings
from .courses import list_courses
from .rpc import JST, ClassroomRpc, collect_stream

FULL_EVERY = timedelta(days=1)


def _now() -> datetime:
    return datetime.now(JST).replace(microsecond=0)


def _parse(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def age_minutes(data: dict):
    updated = _parse(data.get("updated_at"))
    return None if updated is None else (_now() - updated).total_seconds() / 60


def sync(full: bool = False, wait_seconds: float = 0) -> dict:
    with store.sync_lock(wait_seconds=wait_seconds):
        data = store.load()
        last_full = _parse(data.get("last_full"))
        # 消えた投稿と、古い投稿に付いたコメントは全件取得でしか分からないので、1日1回は回す
        full = full or last_full is None or _now() - last_full > FULL_EVERY
        with browser.logged_in_page() as page:
            result = _sync(page, data, full)
        store.save(data)
        return result


def _sync(page, data: dict, full: bool) -> dict:
    now = _now()
    courses = list_courses(page)
    if not courses:
        raise RuntimeError("クラスが1つも見つかりませんでした（ホーム画面の形が変わった可能性があります）。")
    rpc = ClassroomRpc(page, settings.concurrency)
    old_posts: dict = data["posts"]
    posts: dict[str, dict] = {}
    changed: set[str] = set()

    log.info(f"{'全件' if full else '差分'}取得: {len(courses)}クラス")
    for course in courses:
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

    # 全件取得で Classroom から消えていたクラスの投稿は、そのクラスごと落とす
    if full:
        alive = {c["id"] for c in courses}
        posts = {pid: p for pid, p in posts.items() if p["course_id"] in alive}

    recent = (now - timedelta(days=settings.comment_days)).isoformat()
    comment_targets = [pid for pid, p in posts.items()
                       if full or pid in changed or p["date"] >= recent]
    if comment_targets:
        log.info(f"コメント: {len(comment_targets)}件の投稿を確認")
        keys = [(pid, posts[pid]["course_id"]) for pid in comment_targets]
        for pid, comments in rpc.comments_many(keys).items():
            posts[pid]["comments"] = comments

    material_targets = [pid for pid, p in posts.items() if "materials" not in p]
    if material_targets:
        log.info(f"添付: {len(material_targets)}件の投稿を確認")
        keys = [(pid, posts[pid]["course_id"]) for pid in material_targets]
        for pid, materials in rpc.materials_many(keys).items():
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
    data["courses"] = {c["id"]: c for c in courses}
    data["posts"] = posts
    data["updated_at"] = now.isoformat()
    if full:
        data["last_full"] = now.isoformat()
    return {"full": full, "courses": len(courses), "posts": len(posts),
            "new": added, "changed": len(changed)}


def refresh_if_stale(max_minutes: float, wait_seconds: float = 120) -> str:
    """古ければ取り直す。失敗しても手元のデータで答えられるよう、例外ではなく注記を返す。"""
    data = store.load()
    age = age_minutes(data)
    if age is not None and age < max_minutes:
        return ""
    try:
        sync(wait_seconds=wait_seconds)
        return ""
    except browser.NeedLogin as e:
        return f"（取り直せませんでした: {e} 手元のデータで答えます）"
    except Exception as e:
        return f"（取り直せませんでした: {type(e).__name__}: {e} 手元のデータで答えます）"
