"""Google につながずに確かめられる部分の試験。python -m pytest tests"""
import json
import re
import os
import tempfile
from pathlib import Path

os.environ["CLASSROOM_CLI_HOME"] = tempfile.mkdtemp()
os.environ["CLASSROOM_CLI_DOWNLOADS"] = tempfile.mkdtemp()

from classroom_cli import query, rpc, store, sync  # noqa: E402
from classroom_cli.courses import _COLLECT_JS, list_courses  # noqa: E402

CID_A, CID_B = "500000000001", "600000000001"


def _slug(cid):
    import base64
    return base64.b64encode(cid.encode()).decode().rstrip("=")


def _stream_item(pid, cid, created, updated, author, text, title=None, nested=False):
    fields = [None] * 28
    fields[0] = [pid, [cid]]
    fields[1] = created
    fields[2] = updated
    fields[4] = [author]
    fields[5] = title
    fields[27] = ["edu.rt", text, None, None, [None, f"<div><b>{text}</b></div>"]]
    return [1, [fields]] if nested else [1, None, [fields]]


class FakeRpc:
    """ClassroomRpc の代わり。呼ばれた回数も数える。"""
    def __init__(self, streams, comments=None, materials=None, users=None):
        self.streams, self.comments, self.materials = streams, comments or {}, materials or {}
        self.user_table = users or {}
        self.calls = {"comments": 0, "materials": 0}

    def stream_page(self, course_id, limit=100, token=None):
        return self.streams.get(course_id, []), None

    def comments_many(self, keys):
        self.calls["comments"] += len(keys)
        return {p: self.comments.get(p, []) for p, _ in keys}

    def materials_many(self, keys):
        self.calls["materials"] += len(keys)
        return {p: self.materials.get(p, []) for p, _ in keys}

    def users(self, ids):
        return {i: self.user_table[i] for i in ids if i in self.user_table}


def _ms(days_ago):
    import time
    return int((time.time() - days_ago * 86400) * 1000)


def test_item_to_post_both_nestings_and_html():
    a = rpc.item_to_post(_stream_item("1", CID_A, _ms(1), _ms(1), "9", "連絡"), CID_A)
    b = rpc.item_to_post(_stream_item("2", CID_A, _ms(1), _ms(1), "9", "課題本文", "第3回", nested=True), CID_A)
    assert a["text"] == "**連絡**" and a["title"] == ""
    assert b["title"] == "第3回" and b["course_id"] == CID_A


def test_slug_roundtrip():
    assert rpc.course_id_from_slug(_slug(CID_A)) == CID_A
    assert rpc.slug_from_url(f"https://classroom.google.com/u/0/c/{_slug(CID_A)}/a/x") == _slug(CID_A)


def _run_sync(fake, courses, data, full):
    import classroom_cli.sync as s
    orig = s.ClassroomRpc, s.list_courses
    s.ClassroomRpc = lambda page, n: fake
    s.list_courses = lambda page: courses
    try:
        return s._sync(None, data, full)
    finally:
        s.ClassroomRpc, s.list_courses = orig


def test_sync_full_then_incremental():
    courses = [{"id": CID_A, "name": "数学Ⅱ", "slug": _slug(CID_A), "url": "u"},
               {"id": CID_B, "name": "物理基礎", "slug": _slug(CID_B), "url": "u"}]
    old = _ms(60)
    fake = FakeRpc(
        streams={CID_A: [_stream_item("10", CID_A, old, old, "7", "古いお知らせ"),
                         _stream_item("11", CID_A, _ms(2), _ms(2), "7", "小テストの範囲", "小テスト")],
                 CID_B: [_stream_item("20", CID_B, _ms(0), _ms(0), "8", "実験プリントを配ります")]},
        comments={"11": [{"id": "c", "date": "2026-12-01T10:00:00+09:00", "sender": "8", "text": "了解です"}]},
        materials={"20": [{"kind": "drive", "name": "実験3.pdf", "url": "https://d/x",
                           "mime": "application/pdf", "file_id": "F1"}]},
        users={"7": "先生A", "8": "先生B"})
    data = json.loads(json.dumps(store.EMPTY))
    r = _run_sync(fake, courses, data, full=True)
    assert r["posts"] == 3 and r["new"] == 3
    assert fake.calls == {"comments": 3, "materials": 3}
    assert data["users"] == {"7": "先生A", "8": "先生B"}

    # 差分: 何も変わっていなければ、最近の投稿のコメントだけ見直し、添付は取り直さない
    fake.calls = {"comments": 0, "materials": 0}
    r = _run_sync(fake, courses, data, full=False)
    assert r["changed"] == 0
    assert fake.calls == {"comments": 2, "materials": 0}
    assert data["posts"]["11"]["comments"][0]["text"] == "了解です"
    assert data["posts"]["20"]["materials"][0]["file_id"] == "F1"

    # 全件取得でクラスが消えていたら、そのクラスの投稿は落とす
    _run_sync(fake, courses[:1], data, full=True)
    assert set(data["posts"]) == {"10", "11"}
    store.save(data)


def test_rendering():
    test_sync_full_then_incremental()
    data = store.load()
    news = query.list_posts(data)
    assert "#11" in news and "[数学Ⅱ]" in news and "先生A" in news and "【小テスト】" in news
    assert "該当する投稿はありません" in query.list_posts(data, since="2099-01-01")
    assert "当たるクラスがありません" in query.list_posts(data, course="国語")
    assert "#11" in query.list_posts(data, course="数学")
    assert "#11" in query.list_posts(data, course="数学ii")  # 全角Ⅱ・大文字小文字の違いを吸収
    hit = query.search(data, "了解")
    assert "コメントが一致（先生B）" in hit
    full = query.get_post(data, "#11")
    assert "コメント 1件" in full and "小テストの範囲" in full
    assert "見つかりません" in query.get_post(data, "999")


def test_find_materials_by_post_text():
    data = json.loads(json.dumps(store.EMPTY))
    data["courses"] = {CID_B: {"id": CID_B, "name": "物理基礎", "url": "u"}}
    data["users"] = {"8": "先生B"}
    data["posts"] = {"20": {"id": "20", "course_id": CID_B, "date": "2026-12-01T09:00:00+09:00",
                            "updated": "2026-12-01T09:00:00+09:00", "sender": "8", "title": "第3回 実験",
                            "text": "プリントです", "comments": [],
                            "materials": [{"kind": "drive", "name": "scan001.pdf", "url": "https://d/x",
                                           "mime": "application/pdf", "file_id": "F1"}]}}
    out = query.find_materials(data, "第3回")
    assert "scan001.pdf" in out and "file_id=F1" in out
    assert "見つかりませんでした" in query.find_materials(data, "第3回", kind="youtube")
    assert query.find_material(data, "F1")[1]["name"] == "scan001.pdf"


def test_lock_is_exclusive():
    with store.sync_lock():
        try:
            with store.sync_lock(wait_seconds=0):
                raise AssertionError("二重に取れてしまった")
        except store.Busy:
            pass
    with store.sync_lock():
        pass


def test_course_links_from_html():
    from playwright.sync_api import sync_playwright
    a, b = _slug(CID_A), _slug(CID_B)
    html = f"""<meta charset="utf-8">
      <nav><a href="/u/0/c/{a}"><div>数</div><div>数学Ⅱ</div><div>2年3組</div></a>
           <a href="/u/0/c/{b}"><div>物</div></a></nav>
      <div><a href="/u/0/c/{a}" aria-label="数学Ⅱ"></a>
           <a href="https://classroom.google.com/u/0/c/{b}"><div>物理基礎</div><div>2年3組</div></a>
           <a href="/u/0/c/{a}/a/xyz/details">課題</a>
           <a href="/u/0/h">ホーム</a></div>"""
    with sync_playwright() as pw:
        b_ = pw.chromium.launch(channel="chrome", args=["--no-sandbox"])
        page = b_.new_page()
        page.route("https://classroom.google.com/**", lambda r: r.fulfill(body=html, content_type="text/html"))
        page.goto("https://classroom.google.com/u/0/h")
        got = {c["id"]: c["name"] for c in list_courses(page)}
        b_.close()
    assert got == {CID_A: "数学Ⅱ", CID_B: "物理基礎"}


def test_daily_full_skips_old_comments():
    import classroom_cli.sync as s
    courses = [{"id": CID_A, "name": "数学Ⅱ", "slug": _slug(CID_A), "url": "u"}]
    fake = FakeRpc(streams={CID_A: [_stream_item("30", CID_A, _ms(30), _ms(30), "7", "昔の連絡"),
                                    _stream_item("31", CID_A, _ms(3), _ms(3), "7", "最近の連絡")]},
                   comments={"30": [{"id": "c", "date": "2026-01-01T00:00:00+09:00", "sender": "7", "text": "古いコメント"}]},
                   users={"7": "先生A"})
    data = json.loads(json.dumps(store.EMPTY))
    _run_sync(fake, courses, data, full=True)  # 初回は全部見る
    assert fake.calls["comments"] == 2
    fake.calls = {"comments": 0, "materials": 0}
    orig = s.ClassroomRpc, s.list_courses
    s.ClassroomRpc, s.list_courses = (lambda page, n: fake), (lambda page: courses)
    try:
        s._sync(None, data, full=True, deep=False)  # 毎日の自動の全件取得
    finally:
        s.ClassroomRpc, s.list_courses = orig
    assert fake.calls == {"comments": 1, "materials": 0}
    assert data["posts"]["30"]["comments"][0]["text"] == "古いコメント"  # 見直さなくても消えない


def test_only_selected_courses_are_synced():
    courses = [{"id": CID_A, "name": "数学Ⅱ", "slug": _slug(CID_A), "url": "u"},
               {"id": CID_B, "name": "体育", "slug": _slug(CID_B), "url": "u"}]
    fake = FakeRpc(streams={CID_A: [_stream_item("40", CID_A, _ms(1), _ms(1), "7", "数学の連絡")],
                            CID_B: [_stream_item("41", CID_B, _ms(1), _ms(1), "7", "体育の連絡")]},
                   users={"7": "先生A"})
    asked = []
    orig = fake.stream_page
    fake.stream_page = lambda cid, **kw: (asked.append(cid), orig(cid, **kw))[1]
    data = json.loads(json.dumps(store.EMPTY))
    _run_sync(fake, courses, data, full=True)
    assert set(data["posts"]) == {"40", "41"}

    data["selected"] = [CID_A]
    data["synced"][CID_B] = "2020-01-01T00:00:00+09:00"
    asked.clear()
    r = _run_sync(fake, courses, data, full=False)
    assert asked == [CID_A] and r["courses"] == 1
    assert data["posts"]["41"]["text"] == "**体育の連絡**"  # 外したクラスの投稿は更新しないが残す
    assert set(data["courses"]) == {CID_A, CID_B}  # 一覧には残る（選び直せるように）
    assert data["synced"][CID_B] == "2020-01-01T00:00:00+09:00"  # 取りに行っていないクラスの鮮度は動かさない
    out = query.courses(data)
    assert "数学Ⅱ" in out and "同期していないクラス 1件: 体育" in out


def test_choose_by_number(monkeypatch, capsys):
    from classroom_cli import cli
    courses = [{"id": CID_A, "name": "数学Ⅱ"}, {"id": CID_B, "name": "体育"}]
    answers = iter(["9", "x", "2"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    cli._choose(courses, None)
    assert store.load()["selected"] == [CID_B]
    printed = capsys.readouterr().out
    assert "1〜2 の番号" in printed and "番号で入力" in printed and "同期するクラス: 体育" in printed
    monkeypatch.setattr("builtins.input", lambda prompt="": "all")
    cli._choose(courses, [CID_B])
    assert store.load()["selected"] is None



def test_sync_only_one_course():
    import classroom_cli.sync as s
    courses = [{"id": CID_A, "name": "数学Ⅱ", "slug": _slug(CID_A), "url": "u"},
               {"id": CID_B, "name": "音楽", "slug": _slug(CID_B), "url": "u"}]
    fake = FakeRpc(streams={CID_A: [_stream_item("50", CID_A, _ms(1), _ms(1), "7", "数学")],
                            CID_B: [_stream_item("51", CID_B, _ms(1), _ms(1), "7", "音楽の課題")]},
                   users={"7": "先生A"})
    data = json.loads(json.dumps(store.EMPTY))
    _run_sync(fake, courses, data, full=True)
    before = dict(data)
    fake.streams[CID_B].append(_stream_item("52", CID_B, _ms(0), _ms(0), "7", "リコーダーのテスト"))
    asked = []
    orig = fake.stream_page
    fake.stream_page = lambda cid, **kw: (asked.append(cid), orig(cid, **kw))[1]
    fake.calls = {"comments": 0, "materials": 0}
    orig_rpc, orig_list = s.ClassroomRpc, s.list_courses
    s.ClassroomRpc = lambda page, n: fake
    s.list_courses = lambda page: (_ for _ in ()).throw(AssertionError("一覧は読まない"))
    try:
        s._sync(None, data, full=False, deep=False, only={CID_B})
    finally:
        s.ClassroomRpc, s.list_courses = orig_rpc, orig_list
    assert asked == [CID_B]
    assert set(data["posts"]) == {"50", "51", "52"}
    assert fake.calls == {"comments": 2, "materials": 1}  # 音楽の投稿だけ
    assert data["updated_at"] == before["updated_at"]  # 全体の鮮度は動かさない


def test_ensure_fresh_picks_course(monkeypatch):
    import classroom_cli.sync as s
    data = json.loads(json.dumps(store.EMPTY))
    data["courses"] = {CID_A: {"id": CID_A, "name": "数学Ⅱ", "url": "u"},
                       CID_B: {"id": CID_B, "name": "音楽", "url": "u"}}
    now = s._now().isoformat()
    data["updated_at"] = now
    data["synced"] = {CID_A: now, CID_B: "2020-01-01T00:00:00+09:00"}
    data["posts"] = {"60": {"id": "60", "course_id": CID_A, "date": now}}
    store.save(data)
    calls = []
    monkeypatch.setattr(s, "sync", lambda **kw: calls.append(kw))
    s.ensure_fresh(course="音楽")
    s.ensure_fresh(course="数学")       # 新しいので取りに行かない
    s.ensure_fresh(post_id="60")        # 数学の投稿なので取りに行かない
    s.ensure_fresh()                    # 全体も新しい
    s.ensure_fresh(course="美術")       # 知らないクラスは一覧ごと（全体が新しければ何もしない）
    assert calls == [{"wait_seconds": 120, "only": {CID_B}}]



def test_list_shows_material_names():
    data = json.loads(json.dumps(store.EMPTY))
    data["courses"] = {CID_B: {"id": CID_B, "name": "音楽", "url": "u"}}
    mats = [{"kind": "drive", "name": "リコーダー運指表.pdf", "url": "https://d/1", "mime": "", "file_id": "A"},
            {"kind": "youtube", "name": "アルトリコーダー 模範演奏 第3楽章までの通し練習用（ゆっくり）", "url": "https://y", "mime": "", "file_id": ""},
            {"kind": "link", "name": "https://www.example.com/very/long/path?q=1", "url": "https://www.example.com/very/long/path?q=1", "mime": "", "file_id": ""},
            {"kind": "form", "name": "提出フォーム", "url": "https://f", "mime": "", "file_id": ""}]
    data["posts"] = {"70": {"id": "70", "course_id": CID_B, "date": "2026-12-01T09:00:00+09:00",
                            "updated": "2026-12-01T09:00:00+09:00", "sender": "8", "title": "",
                            "text": "テストです", "comments": [], "materials": mats},
                     "71": {"id": "71", "course_id": CID_B, "date": "2026-11-30T09:00:00+09:00",
                            "updated": "2026-11-30T09:00:00+09:00", "sender": "8", "title": "",
                            "text": "添付なし", "comments": [], "materials": []}}
    out = query.list_posts(data)
    line = [l for l in out.splitlines() if l.startswith("  添付:")]
    assert line == ["  添付: リコーダー運指表.pdf / アルトリコーダー 模範演奏 第3楽章までの通し練習用（ゆっく…（動画） / www.example.com（リンク） / ほか1件"]


def test_japanese_download_filenames():
    from classroom_cli.download import _filename, _safe
    star = "attachment; filename=\"___.pdf\"; filename*=UTF-8''%E5%AE%9F%E9%A8%93%E3%83%97%E3%83%AA%E3%83%B3%E3%83%88.pdf"
    assert _filename({"content-disposition": star}) == "実験プリント.pdf"
    raw = 'attachment; filename="' + "実験プリント.pdf".encode().decode("latin-1") + '"'
    assert _filename({"content-disposition": raw}) == "実験プリント.pdf"
    assert _filename({"content-disposition": 'attachment; filename="plain.pdf"'}) == "plain.pdf"
    assert _safe("第3回：実験/まとめ?.pdf") == "第3回：実験_まとめ_.pdf"


def _classi_item(mid, created, group="2026年度 高校全員", text="連絡", attach=None, gid=1):
    return {"group": {"id": gid, "name": group},
            "message": {"id": mid, "created_at": created, "user": {"name": "先生C"}, "type": 1,
                        "body": {"text": text, "attach": attach or []}, "edited": False,
                        "comment_count": 0, "is_read": False, "read_count": 99}}


class FakeClassi:
    """グループの一覧と、グループごとの連絡（新しい順、20件ずつ）を返す。読んだページを記録する。"""
    def __init__(self, groups):
        self.groups = groups  # {gid: (name, [item, ...] 新しい順)}
        self.pages = []
        self.fail_at = None

    def __call__(self, path):
        if path == "/api/v2/groups/":
            return {"groups": [{"id": gid, "name": name, "unread": 0} for gid, (name, _) in self.groups.items()]}
        gid, page = re.match(r"/api/v2/groups/(\d+)/messages\?page=(\d+)", path).groups()
        gid, page = int(gid), int(page)
        if self.fail_at == (gid, page):
            raise RuntimeError("通信が切れた")
        self.pages.append((gid, page))
        name, items = self.groups[gid]
        chunk = items[(page - 1) * 20:page * 20]
        if not chunk:
            return {"group": {"id": gid, "name": name}}
        return {"group": {"id": gid, "name": name}, "messages": [i["message"] for i in chunk]}


def _history(gid, name, n, newest_day=30):
    from datetime import date, timedelta
    end = date(2026, 11, newest_day)
    return (name, [_classi_item(gid * 10000 + n - i, f"{end - timedelta(days=i)} 10:00:00", group=name, gid=gid)
                   for i in range(n)])


def test_classi_sync_and_render():
    from datetime import datetime
    from classroom_cli import classi, classi_query
    data = json.loads(json.dumps(classi.EMPTY))
    fake = FakeClassi({1: ("2026年度 高校全員", [
        _classi_item(2, "2026-12-02 08:00:00", text="明日は体操服"),
        _classi_item(1, "2026-12-01 16:16:12", text="時間割変更のお知らせ",
                     attach=[{"entry_cd": "E1", "file_name": "時間割.pdf", "download_url": "/api/cbank/E1/download"}])]),
                       2: ("2026年度 2年3組", [_classi_item(5, "2026-11-20 08:00:00", group="2026年度 2年3組",
                                                           text="面談の日程", gid=2)])})
    r = classi._sync(fake, data, datetime(2026, 12, 2, 9, 0, tzinfo=rpc.JST))
    assert r == {"groups": 2, "new": 3, "posts": 3}
    post = data["posts"]["1"]
    # タイムゾーン無しの日本時間に +09:00 を付ける。既読の情報は持たない
    assert post["created_at"] == "2026-12-01T16:16:12+09:00" and post["group_id"] == "1"
    assert "is_read" not in json.dumps(post) and "read_count" not in json.dumps(post)

    text = classi_query.list_posts(data)
    assert text.index("明日は体操服") < text.index("時間割変更") < text.index("面談")
    assert "[2年3組]" in text and "2026年度" not in text and "注意" not in text
    assert "面談" not in classi_query.list_posts(data, group="高校")
    assert "時間割.pdf" in classi_query.search(data, "時間割 変更")
    assert "entry_cd=E1" in classi_query.get_post(data, "#1")
    assert classi.find_attachment(data, "E1")[1]["download_url"] == "/api/cbank/E1/download"


def test_classi_reads_history_once_then_only_new():
    from datetime import datetime
    from classroom_cli import classi, classi_query
    data = json.loads(json.dumps(classi.EMPTY))
    now = datetime(2026, 11, 30, 12, 0, tzinfo=rpc.JST)
    fake = FakeClassi({1: _history(1, "高校全員", 95)})
    # 初回は最後のページ（空）まで読む
    classi._sync(fake, data, now)
    assert fake.pages == [(1, p) for p in range(1, 7)] and len(data["posts"]) == 95
    assert data["groups"]["1"]["complete"]

    # 2回目: 新しい連絡が3件。14日より古い所まで読み直したら止まる（1ページ20件 = 20日分）
    fake.groups[1] = _history(1, "高校全員", 98, newest_day=30)
    fake.pages = []
    r = classi._sync(fake, data, now)
    assert r["new"] == 3 and fake.pages == [(1, 1)]


def test_classi_interrupted_history_resumes():
    from datetime import datetime
    from classroom_cli import classi, classi_query
    data = json.loads(json.dumps(classi.EMPTY))
    now = datetime(2026, 11, 30, 12, 0, tzinfo=rpc.JST)
    fake = FakeClassi({1: _history(1, "高校全員", 95)})
    fake.fail_at = (1, 3)
    try:
        classi._sync(fake, data, now)
    except RuntimeError:
        pass
    assert not data["groups"]["1"]["complete"] and len(data["posts"]) == 40
    assert "読み切っていません" in classi_query.list_posts(data)
    # 次は手元にある連絡で止まらず、最後まで読む
    fake.fail_at, fake.pages = None, []
    classi._sync(fake, data, now)
    assert fake.pages == [(1, p) for p in range(1, 7)] and len(data["posts"]) == 95
    assert "読み切っていません" not in classi_query.list_posts(data)


def test_classi_sso_and_cookie_reuse():
    """偽の Classi で、Google のポップアップから入る流れと、2回目に入り直さないことを確かめる。"""
    from classroom_cli import browser, classi
    logins = []

    def handle(route):
        url, cookie = route.request.url, route.request.headers.get("cookie") or ""
        signed_in = "sess=1" in cookie
        if url.startswith("https://accounts.google.com/"):
            route.fulfill(content_type="text/html", body="""<meta charset="utf-8"><ul><li>
              <button onclick="location='https://platform.classi.jp/callback'">学校のアカウント</button></li></ul>""")
        elif url.endswith("/callback"):
            logins.append(1)
            # 閉じると消える Cookie（期限なし）で持つ
            route.fulfill(content_type="text/html", headers={"set-cookie": "sess=1; Path=/; Secure"},
                          body="<script>opener.location.href='https://platform.classi.jp/'; window.close()</script>")
        elif url.endswith("/api/user/info"):
            route.fulfill(status=200 if signed_in else 401, body="{}")
        elif url.endswith(classi.GROUPS):
            route.fulfill(status=200 if signed_in else 401, content_type="application/json",
                          body=json.dumps({"groups": [{"id": 1, "name": "高校全員", "unread": 0}]}))
        elif "/messages?page=" in url:
            item = _classi_item(7, "2026-12-03 07:30:00", text="本日の連絡", attach=[
                {"entry_cd": "E7", "file_name": "時間割/変更.pdf",
                 "download_url": "https://platform.classi.jp/api/cbank/E7/download"}])
            page = {"group": item["group"]}
            if url.endswith("page=1"):
                page["messages"] = [item["message"]]
            route.fulfill(status=200 if signed_in else 401, content_type="application/json", body=json.dumps(page))
        else:
            route.fulfill(content_type="text/html", body="""<meta charset="utf-8">
              <button onclick="window.open('https://accounts.google.com/o/oauth2/accountchooser')">Googleのアカウント</button>""")

    orig = browser._launch

    def launch(pw, headless):
        context = orig(pw, headless)
        context.route("https://platform.classi.jp/**", handle)
        context.route("https://accounts.google.com/**", handle)
        return context

    browser._launch = launch
    try:
        r = classi.sync()
        assert r["new"] == 1 and logins == [1]
        assert "本日の連絡" in classi.load()["posts"]["7"]["text"]
        assert settings_cookie_saved()
        # 2回目はブラウザを開き直しても、書き出した Cookie で入れるので Google を通らない
        classi.sync()
        assert logins == [1]
        # 添付のダウンロード（page.request）は route を通らないので、ここでは試せない
        assert classi.find_attachment(classi.load(), "E7")[1]["name"] == "時間割/変更.pdf"
    finally:
        browser._launch = orig


def settings_cookie_saved():
    from classroom_cli.config import settings
    return any(c["name"] == "sess" for c in json.loads(settings.classi_cookie_file.read_text()))


def test_classi_fills_gap_before_stopping():
    from datetime import datetime
    from classroom_cli import classi
    data = json.loads(json.dumps(classi.EMPTY))
    now = datetime(2026, 11, 30, 12, 0, tzinfo=rpc.JST)
    fake = FakeClassi({1: _history(1, "高校全員", 95)})
    classi._sync(fake, data, now)
    # 14〜30日前の連絡が手元から抜けている。14日以内の連絡が手元にあるだけでは止まらない
    missing = [pid for pid, p in data["posts"].items() if "2026-10-31" <= p["created_at"][:10] <= "2026-11-16"]
    for pid in missing:
        del data["posts"][pid]
    fake.pages = []
    r = classi._sync(fake, data, now)
    assert fake.pages == [(1, 1), (1, 2)] and r["new"] == len(missing) and len(data["posts"]) == 95


# ── 添付の中身の検索 ──────────────────────────────────────────
def _pdf(text: str) -> bytes:
    """文字を1行だけ持つ PDF（Helvetica なので ASCII のみ）。"""
    import io
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
               b" /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % o for o in offsets))
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


class _FakeResponse:
    def __init__(self, url, body, status=200, ctype="application/pdf"):
        self.url, self._body, self.status = url, body, status
        self.ok = status < 400
        self.headers = {"content-type": ctype}

    def body(self):
        return self._body


class _FakePage:
    """Drive と Classi の取得先を偽物にする。取りに来た URL を記録する。"""
    def __init__(self, files):
        self.files, self.asked = files, []
        self.context = self
        self.request = self

    def get(self, url, **kwargs):
        self.asked.append(url)
        for key, body in self.files.items():
            if key in url:
                return _FakeResponse(url, body)
        return _FakeResponse(url, b"", status=403)


def test_filetext_formats():
    import io
    import zipfile
    from classroom_cli import filetext
    assert "Exam range" in filetext.extract(_pdf("Exam range"), "a.pdf")
    buf = io.BytesIO()
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>期末考査</w:t>'
                                        f'</w:r></w:p><w:p><w:r><w:t>範囲</w:t></w:r></w:p></w:body></w:document>')
    assert filetext.extract(buf.getvalue(), "a.docx") == "期末考査\n範囲"
    assert filetext.extract(b"\xff\xd8\xff", "a.jpg") is None
    assert filetext.extract(b"broken", "a.pdf") == ""


def test_classroom_material_texts_are_read_and_searched():
    from classroom_cli import texts
    data = json.loads(json.dumps(store.EMPTY))
    data["courses"] = {CID_A: {"id": CID_A, "name": "物理"}}
    data["posts"] = {"1": {"id": "1", "course_id": CID_A, "date": "2026-12-01T00:00:00+09:00", "sender": "",
                           "text": "資料です", "comments": [], "materials": [
                               {"kind": "drive", "file_id": "PDF1", "name": "範囲.pdf", "mime": "application/pdf"},
                               {"kind": "drive", "file_id": "IMG1", "name": "写真.jpg", "mime": "image/jpeg"},
                               {"kind": "drive", "file_id": "GONE", "name": "消えた.pdf", "mime": "application/pdf"},
                               {"kind": "link", "url": "https://example.com", "name": "リンク"}]},
                     "2": {"id": "2", "course_id": CID_A, "date": "2026-11-01T00:00:00+09:00", "sender": "",
                           "text": "１年生の皆さんへ", "comments": [], "materials": []}}
    assert "中身をまだ読んでいない資料が4件" in query.search(data, "1年")
    assert "検索結果 1件" in query.search(data, "1年")

    page = _FakePage({"PDF1": _pdf("Unit 3 vector")})
    assert texts.fill_classroom(page, data) == 4
    assert len(page.asked) == 2  # 画像とリンクは取りに行かない
    m = data["posts"]["1"]["materials"]
    assert ("Unit 3 vector" in m[0]["text"], m[1]["text"], m[2]["text"], m[3]["text"]) == (True, None, None, None)
    out = query.search(data, "VECTOR unit")
    assert "検索結果 1件" in out and "添付「範囲.pdf」の中身が一致" in out and "まだ読んでいない" not in out
    assert texts.classroom_pending(data) == []


def test_classi_attachment_texts_survive_resync_and_are_searched():
    from datetime import datetime
    from classroom_cli import classi, classi_query, texts
    attach = [{"entry_cd": "E1", "file_name": "１２月行事.pdf", "download_url": "/api/cbank/E1/download"}]
    fake = FakeClassi({1: ("2026年度 高校全員", [_classi_item(5, "2026-12-01 10:00:00", attach=attach)])})
    data = json.loads(json.dumps(classi.EMPTY))
    now = datetime(2026, 12, 2, 12, 0, tzinfo=rpc.JST)
    classi._sync(fake, data, now)
    page = _FakePage({"/api/cbank/E1/": _pdf("Closing ceremony 12/20")})
    assert texts.fill_classi(page, data) == 1
    classi._sync(fake, data, now)  # 読み直しても、取り出した文字は消えない
    assert texts.classi_pending(data) == []
    out = classi_query.search(data, "closing")
    assert "検索結果 1件" in out and "添付「１２月行事.pdf」の中身: " in out
    assert "検索結果 1件" in classi_query.search(data, "12月")
