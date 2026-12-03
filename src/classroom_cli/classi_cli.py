import argparse
import sys

from . import __version__, browser, classi, log, texts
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
    r = classi.sync(wait_seconds=30, texts=texts.PER_SYNC)
    print(f"取得しました: {r['groups']}グループ / 新しい連絡{r['new']}件 / 保存{r['posts']}件")
    note = f"添付の中身を{r['texts']}件読みました" if r["texts"] else ""
    if r["texts_pending"]:
        note += ("。" if note else "") + f"まだ読んでいない添付が{r['texts_pending']}件あります（classi texts で全部読めます）"
    if note:
        print(note)


def cmd_texts(args):
    log.info("添付の中身を読んでいます（ファイルは保存せず、検索用の文字だけ残します）…")
    r = classi.sync(wait_seconds=30, texts=None)
    print(f"添付の中身を{r['texts']}件読みました。")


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

    sub.add_parser("texts", help="まだ読んでいない添付の中身を全部読み、検索できるようにする"
                   ).set_defaults(func=cmd_texts)

    s = sub.add_parser("news", help="連絡を新しい順に")
    s.add_argument("-g", "--group", help="グループ名の一部")
    s.add_argument("--since", help="この日以降（例 2026-12-01）")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.set_defaults(func=cmd_news)

    s = sub.add_parser("show", help="連絡1件の全文と添付")
    s.add_argument("post_id")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("search", help="題名・本文・添付の名前と中身を検索（空白区切りは AND）")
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
