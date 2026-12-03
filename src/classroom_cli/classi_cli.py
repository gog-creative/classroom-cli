import argparse
import sys

from . import __version__, browser, classi, log
from . import classi_query as q
from .store import Busy


def _data(args) -> dict:
    if not args.offline:
        note = classi.refresh_if_stale(wait_seconds=30)
        if note:
            log.info(note)
    return classi.load()


def cmd_login(args):
    classi.login()
    cmd_sync(args)


def cmd_sync(args):
    r = classi.sync(wait_seconds=30)
    print(f"取得しました: 新着{r['fetched']}件のうち新しい連絡{r['new']}件 / 保存{r['posts']}件")


def cmd_news(args):
    print(q.list_posts(_data(args), group=args.group, since=args.since, limit=args.limit, offset=args.offset))


def cmd_show(args):
    print(q.get_post(_data(args), args.post_id))


def cmd_search(args):
    print(q.search(_data(args), " ".join(args.words), group=args.group, limit=args.limit))


def cmd_download(args):
    from .download import DownloadError
    try:
        path = classi.download(args.entry_cd)
    except DownloadError as e:
        log.info(str(e))
        sys.exit(1)
    print(f"保存しました: {path}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except AttributeError:
            pass

    p = argparse.ArgumentParser(prog="classi", description="Classi の校内グループの連絡を手元で読む・探す")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--offline", action="store_true", help="取り直さず、手元のデータだけで答える")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="自動で入れないときに、ブラウザを開いて Classi に入る").set_defaults(func=cmd_login)
    sub.add_parser("sync", help="Classi から今すぐ取り直す").set_defaults(func=cmd_sync)

    s = sub.add_parser("news", help="連絡を新しい順に")
    s.add_argument("-g", "--group", help="グループ名の一部")
    s.add_argument("--since", help="この日以降（例 2026-12-01）")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.set_defaults(func=cmd_news)

    s = sub.add_parser("show", help="連絡1件の全文と添付")
    s.add_argument("post_id")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("search", help="本文・題名・添付名を検索（空白区切りは AND）")
    s.add_argument("words", nargs="+")
    s.add_argument("-g", "--group")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("download", help="添付をダウンロードする")
    s.add_argument("entry_cd", help="show に出る entry_cd")
    s.set_defaults(func=cmd_download)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except (browser.NeedLogin, classi.LoginFailed, Busy) as e:
        log.info(str(e))
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
