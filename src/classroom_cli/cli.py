import argparse
import sys

from . import __version__, browser, log, query, store
from . import sync as syncer
from .config import settings


def _data(args) -> dict:
    if not args.offline:
        note = syncer.refresh_if_stale(settings.stale_minutes, wait_seconds=30)
        if note:
            log.info(note)
    return store.load()


def cmd_login(args):
    browser.login()
    log.info("続けて最初の取得をします（クラスが多いと数分かかります）。")
    cmd_sync(argparse.Namespace(full=True))


def cmd_sync(args):
    r = syncer.sync(full=args.full)
    kind = "全件" if r["full"] else "差分"
    print(f"{kind}取得しました: {r['courses']}クラス / 投稿{r['posts']}件（新しい投稿{r['new']}件）")


def cmd_courses(args):
    print(query.courses(_data(args)))


def cmd_news(args):
    print(query.list_posts(_data(args), course=args.course, since=args.since,
                           limit=args.limit, offset=args.offset))


def cmd_show(args):
    print(query.get_post(_data(args), args.post_id))


def cmd_search(args):
    print(query.search(_data(args), " ".join(args.words), course=args.course, limit=args.limit))


def cmd_files(args):
    print(query.find_materials(_data(args), " ".join(args.words) or None, course=args.course,
                               kind=args.kind, limit=args.limit))


def cmd_download(args):
    from .download import download
    found = query.find_material(store.load(), args.file_id)
    mime, name = (found[1].get("mime", ""), found[1].get("name", "")) if found else ("", "")
    path = download(args.file_id, mime=mime, name=name)
    print(f"保存しました: {path}")


def cmd_where(args):
    print(f"データ: {settings.data_file}")
    print(f"ブラウザのログイン情報: {settings.profile_dir}")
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

    sub.add_parser("courses", help="クラスの一覧").set_defaults(func=cmd_courses)

    s = sub.add_parser("news", help="お知らせ・投稿を新しい順に")
    s.add_argument("-c", "--course", help="クラス名の一部")
    s.add_argument("--since", help="この日以降（例 2026-12-01）")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.set_defaults(func=cmd_news)

    s = sub.add_parser("show", help="投稿1件の全文・添付・コメント")
    s.add_argument("post_id")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("search", help="本文・コメント・添付名を検索（空白区切りは AND）")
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
