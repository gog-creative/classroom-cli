"""Google につながずに確かめられる部分の試験。python -m pytest tests"""
import json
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


def _classi_item(mid, created, group="2026年度 高校全員", text="連絡", attach=None):
    return {"group": {"id": 1, "name": group},
            "message": {"id": mid, "created_at": created, "user": {"name": "先生C"}, "type": 1,
                        "body": {"text": text, "attach": attach or []}, "edited": False,
                        "comment_count": 0, "is_read": False, "read_count": 99}}


def test_classi_merge_and_render():
    from datetime import datetime
    from classroom_cli import classi, classi_query
    data = classi.load()
    items = [_classi_item(1, "2026-12-01 16:16:12", text="時間割変更のお知らせ",
                          attach=[{"entry_cd": "E1", "file_name": "時間割.pdf",
                                   "download_url": "/api/cbank/E1/download"}]),
             _classi_item(2, "2026-12-02 08:00:00", group="2026年度 2年3組", text="明日は体操服")]
    now = datetime(2026, 12, 2, 9, 0, tzinfo=rpc.JST)
    r = classi.merge(data, items, now)
    assert r == {"fetched": 2, "new": 2, "posts": 2}
    post = data["posts"]["1"]
    # タイムゾーン無しの日本時間に +09:00 を付ける。既読の情報は持たない
    assert post["created_at"] == "2026-12-01T16:16:12+09:00"
    assert "is_read" not in json.dumps(post) and "read_count" not in json.dumps(post)
    assert data["gap"] is None

    text = classi_query.list_posts(data)
    assert text.index("明日は体操服") < text.index("時間割変更")
    assert "[2年3組]" in text and "2026年度" not in text
    assert "体操服" not in classi_query.list_posts(data, group="高校")
    assert "時間割.pdf" in classi_query.search(data, "時間割 変更")
    assert "entry_cd=E1" in classi_query.get_post(data, "#1")
    assert classi.find_attachment(data, "E1")[1]["download_url"] == "/api/cbank/E1/download"


def test_classi_gap_warning():
    from datetime import datetime
    from classroom_cli import classi, classi_query
    data = json.loads(json.dumps(classi.EMPTY))
    now = datetime(2026, 12, 10, 9, 0, tzinfo=rpc.JST)
    classi.merge(data, [_classi_item(1, "2026-12-01 10:00:00")], now)
    # 初回は前が無いので注意を出さない。2回目に25件すべてが知らない連絡なら、その前を取りこぼしたかもしれない
    full = [_classi_item(100 + i, f"2026-12-0{5 + i // 10} {10 + i % 10}:00:00") for i in range(25)]
    classi.merge(data, full, now)
    assert data["gap"]["before"] == "2026-12-05T10:00:00+09:00"
    assert "取りこぼし" in classi_query.list_posts(data)
    # 一部でも知っている連絡が入っていれば、つながっている
    data2 = json.loads(json.dumps(classi.EMPTY))
    classi.merge(data2, full[:1], now)
    classi.merge(data2, full, now)
    assert data2["gap"] is None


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
        elif url.endswith(classi.NEWMESSAGES):
            route.fulfill(status=200 if signed_in else 401, content_type="application/json",
                          body=json.dumps([_classi_item(7, "2026-12-03 07:30:00", text="本日の連絡", attach=[
                              {"entry_cd": "E7", "file_name": "時間割/変更.pdf",
                               "download_url": "https://platform.classi.jp/api/cbank/E7/download"}])]))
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
