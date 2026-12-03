import argparse
import sys

from . import __version__, browser, log, query, store, texts
from . import sync as syncer
from .config import settings


def _data(args, course=None, post_id=None) -> dict:
    if not args.offline:
        note = syncer.ensure_fresh(course=course, post_id=post_id, wait_seconds=30)
        if note:
            log.info(note)
    return store.load()


def cmd_login(args):
    browser.login()
    log.info("クラスの一覧を読んでいます…")
    courses = syncer.fetch_courses()
    _choose(courses, store.load().get("selected"))
    log.info("続けて最初の取得をします（選んだクラスが多いと数分かかります）。")
    cmd_sync(argparse.Namespace(full=True))


def _save_selected(selected):
    with store.sync_lock(wait_seconds=30):
        data = store.load()
        data["selected"] = selected
        store.save(data)


def _choose(courses: list[dict], current) -> None:
    print("同期するクラスを選んでください（今の設定に ✓）:")
    for i, c in enumerate(courses, 1):
        mark = "✓" if current is None or c["id"] in current else " "
        print(f"  [{mark}] {i:2d}. {c['name']}")
    while True:
        answer = input("番号をスペース区切りで（例: 1 3 5）。全部なら all、今のままなら Enter: ").strip()
        if not answer:
            return
        if answer.lower() == "all":
            _save_selected(None)
            print("全部のクラスを同期します。")
            return
        try:
            nums = [int(x) for x in answer.replace(",", " ").replace("、", " ").split()]
        except ValueError:
            print("番号で入力してください。")
            continue
        if not nums or any(n < 1 or n > len(courses) for n in nums):
            print(f"1〜{len(courses)} の番号で入力してください。")
            continue
        chosen = [courses[n - 1] for n in dict.fromkeys(nums)]
        _save_selected([c["id"] for c in chosen])
        print("同期するクラス: " + "、".join(c["name"] for c in chosen))
        return


def cmd_use(args):
    if args.all:
        _save_selected(None)
        print("全部のクラスを同期します。次の取得から反映されます。")
        return
    data = store.load()
    if args.names:
        ids = set()
        for name in args.names:
            hit = query.match_courses(data, name) or set()
            if not hit:
                log.info(query._no_course(data, name))
                sys.exit(1)
            ids |= hit
        _save_selected(sorted(ids))
        print("同期するクラス: " + "、".join(data["courses"][i]["name"] for i in sorted(ids)))
        print("次の取得から反映されます。外したクラスは、そのクラスについて聞いたときだけ取りに行きます。")
        return
    log.info("クラスの一覧を読んでいます…")
    courses = syncer.fetch_courses()
    _choose(courses, data.get("selected"))
    print("次の取得から反映されます。外したクラスは、そのクラスについて聞いたときだけ取りに行きます。")


def _texts_note(r: dict) -> str:
    note = f"資料の中身を{r['texts']}件読みました" if r["texts"] else ""
    if r["texts_pending"]:
        note += ("。" if note else "") + f"まだ読んでいない資料が{r['texts_pending']}件あります（classroom texts で全部読めます）"
    return note


def cmd_sync(args):
    r = syncer.sync(full=args.full, texts=texts.PER_SYNC)
    kind = "全件" if r["full"] else "差分"
    print(f"{kind}取得しました: {r['courses']}クラス / 投稿{r['posts']}件（新しい投稿{r['new']}件）")
    if _texts_note(r):
        print(_texts_note(r))


def cmd_texts(args):
    log.info("資料の中身を読んでいます（ファイルは保存せず、検索用の文字だけ残します）…")
    r = syncer.sync(texts=None, wait_seconds=30)
    print(f"資料の中身を{r['texts']}件読みました。")


def cmd_courses(args):
    data = store.load()
    print(query.courses(data if data["courses"] else _data(args)))


def cmd_news(args):
    print(query.list_posts(_data(args, course=args.course), course=args.course, since=args.since,
                           limit=args.limit, offset=args.offset))


def cmd_show(args):
    print(query.get_post(_data(args, post_id=args.post_id), args.post_id))


def cmd_search(args):
    print(query.search(_data(args, course=args.course), " ".join(args.words), course=args.course, limit=args.limit))


def cmd_files(args):
    print(query.find_materials(_data(args, course=args.course), " ".join(args.words) or None, course=args.course,
                               kind=args.kind, limit=args.limit))


def cmd_download(args):
    from .download import download
    found = query.find_material(store.load(), args.file_id)
    mime, name = (found[1].get("mime", ""), found[1].get("name", "")) if found else ("", "")
    path = download(args.file_id, mime=mime, name=name)
    print(f"保存しました: {path}")


def cmd_where(args):
    print(f"データ: {settings.data_file}")
    print(f"Classi のデータ: {settings.classi_file}")
    print(f"ブラウザのログイン情報: {settings.profile_dir}（Classi の分は {settings.classi_cookie_file}）")
    print(f"ダウンロード先: {settings.downloads}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except AttributeError:
            pass

    p = argparse.ArgumentParser(prog="classroom", description="自分の Google Classroom を手元で読む・探す")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--offline", action="store_true", help="取り直さず、手元のデータだけで答える")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="ブラウザを開いてログインする（最初に1回）").set_defaults(func=cmd_login)

    s = sub.add_parser("sync", help="Classroom から取り直す")
    s.add_argument("--full", action="store_true", help="差分ではなく全部取り直す")
    s.set_defaults(func=cmd_sync)

    sub.add_parser("texts", help="まだ読んでいない資料の中身を全部読み、検索できるようにする"
                   ).set_defaults(func=cmd_texts)

    sub.add_parser("courses", help="同期しているクラスの一覧").set_defaults(func=cmd_courses)

    s = sub.add_parser("use", help="同期するクラスを選ぶ（引数なしなら一覧から番号で）")
    s.add_argument("names", nargs="*", help="クラス名の一部（例: 数学 物理）")
    s.add_argument("--all", action="store_true", help="全部のクラスを同期する")
    s.set_defaults(func=cmd_use)

    s = sub.add_parser("news", help="お知らせ・投稿を新しい順に")
    s.add_argument("-c", "--course", help="クラス名の一部")
    s.add_argument("--since", help="この日以降（例 2026-12-01）")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.set_defaults(func=cmd_news)

    s = sub.add_parser("show", help="投稿1件の全文・添付・コメント")
    s.add_argument("post_id")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("search", help="本文・コメント・資料の名前と中身を検索（空白区切りは AND）")
    s.add_argument("words", nargs="+")
    s.add_argument("-c", "--course")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("files", help="資料（添付）を探す")
    s.add_argument("words", nargs="*")
    s.add_argument("-c", "--course")
    s.add_argument("-k", "--kind", choices=["drive", "youtube", "link", "form"])
    s.add_argument("-n", "--limit", type=int, default=30)
    s.set_defaults(func=cmd_files)

    s = sub.add_parser("download", help="Drive の資料をダウンロードする")
    s.add_argument("file_id", help="files や show に出る file_id")
    s.set_defaults(func=cmd_download)

    sub.add_parser("where", help="データの置き場所を表示").set_defaults(func=cmd_where)

    args = p.parse_args(argv)
    if not hasattr(args, "offline"):
        args.offline = False
    try:
        args.func(args)
    except (browser.NeedLogin, store.Busy) as e:
        log.info(str(e))
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
