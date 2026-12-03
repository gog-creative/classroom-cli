"""MCP サーバー（stdio）。Claude Desktop などから起動される。

取得にはブラウザを使うので、読む前に「古ければ取り直す」を挟む。取り直せなくても手元のデータで答え、
その旨を先頭に書く。
"""
from asyncio import to_thread
from typing import Optional

from mcp.server.fastmcp import FastMCP

from . import query, store
from . import sync as syncer

mcp = FastMCP("classroom")


async def _data(course: Optional[str] = None, post_id: Optional[str] = None) -> tuple[dict, str]:
    note = await to_thread(syncer.ensure_fresh, course, post_id)
    return store.load(), note


def _with(note: str, text: str) -> str:
    return f"{note}\n{text}" if note else text


@mcp.tool()
async def list_courses() -> str:
    """参加している Classroom のクラス一覧（投稿数と最新の投稿日時つき）。
    ほかの道具の course に渡すクラス名を確かめるのに使う。投稿は取り直さない。"""
    data, note = store.load(), ""
    if not data["courses"]:
        data, note = await _data()
    return _with(note, query.courses(data))


@mcp.tool()
async def list_posts(course: Optional[str] = None, since: Optional[str] = None,
                     limit: int = 20, offset: int = 0) -> str:
    """Classroom のお知らせ・課題・資料の投稿を新しい順に返す。
    course はクラス名の一部（例「数学」）。**特定の教科の話なら必ず指定する** ―― そのクラスだけを取り直すので速い。
    since は日付（例 '2026-12-01'）でその日以降。1件ごとに日時・クラス・投稿者・コメント数・添付・本文の冒頭。全文は get_post。"""
    data, note = await _data(course=course)
    return _with(note, query.list_posts(data, course=course, since=since, limit=limit, offset=offset))


@mcp.tool()
async def search_posts(query_text: str, course: Optional[str] = None, limit: int = 20) -> str:
    """投稿の本文・タイトル・コメント・添付のファイル名を部分一致で検索する（空白区切りは AND）。
    一致した箇所の抜き書きも返す。教科が分かっていれば course（クラス名の一部）を指定すると速い。全文は get_post。"""
    data, note = await _data(course=course)
    return _with(note, query.search(data, query_text, course=course, limit=limit))


@mcp.tool()
async def get_post(post_id: str) -> str:
    """投稿1件の全文・添付（名前・URL・file_id）・コメントを返す。"""
    data, note = await _data(post_id=post_id)
    return _with(note, query.get_post(data, post_id))


@mcp.tool()
async def find_materials(query_text: Optional[str] = None, course: Optional[str] = None,
                         kind: Optional[str] = None, limit: int = 30) -> str:
    """授業の資料（添付ファイル・リンク・動画・フォーム）を全クラス横断で探す。
    ファイル名と、その投稿の本文の両方で当てる。kind は drive / youtube / link / form。
    教科が分かっていれば course（クラス名の一部）を指定すると速い。中身が要るときは download_material に file_id を渡す。"""
    data, note = await _data(course=course)
    return _with(note, query.find_materials(data, query_text, course=course, kind=kind, limit=limit))


@mcp.tool()
async def download_material(file_id: str) -> str:
    """Drive の資料を利用者の PC のダウンロードフォルダに保存し、保存先のパスを返す。
    Google ドキュメント・スライド・スプレッドシートは PDF にして保存する。"""
    from .download import DownloadError, download
    found = query.find_material(store.load(), file_id)
    mime, name = (found[1].get("mime", ""), found[1].get("name", "")) if found else ("", "")
    try:
        path = await to_thread(download, file_id, mime, name)
    except DownloadError as e:
        return str(e)
    return f"保存しました: {path}"


@mcp.tool()
async def refresh(full: bool = False) -> str:
    """Classroom から今すぐ取り直す。ふだんは自動で取り直すので、呼ぶ必要はあまりない。"""
    try:
        r = await to_thread(syncer.sync, full, 120)
    except Exception as e:
        return f"取り直せませんでした: {e}"
    return f"取得しました: {r['courses']}クラス / 投稿{r['posts']}件（新しい投稿{r['new']}件）"


async def _classi() -> tuple[dict, str]:
    from . import classi
    note = await to_thread(classi.refresh_if_stale)
    return classi.load(), note


@mcp.tool()
async def classi_list_posts(group: Optional[str] = None, since: Optional[str] = None,
                            limit: int = 20, offset: int = 0) -> str:
    """Classi の校内グループの連絡（学校・学年・クラスからのお知らせ）を新しい順に返す。
    group はグループ名の一部、since は日付（例 '2026-12-01'）でその日以降。全文と添付は classi_get_post。
    見えるのは取り込みを始めてからの連絡だけ。先頭の「範囲」「注意」を読んで、無いと言い切らないこと。"""
    from . import classi_query
    data, note = await _classi()
    return _with(note, classi_query.list_posts(data, group=group, since=since, limit=limit, offset=offset))


@mcp.tool()
async def classi_search(query_text: str, group: Optional[str] = None, limit: int = 20) -> str:
    """Classi の連絡の本文・題名・添付のファイル名を部分一致で検索する（空白区切りは AND）。"""
    from . import classi_query
    data, note = await _classi()
    return _with(note, classi_query.search(data, query_text, group=group, limit=limit))


@mcp.tool()
async def classi_get_post(post_id: str) -> str:
    """Classi の連絡1件の全文と添付（名前と entry_cd）を返す。"""
    from . import classi_query
    data, note = await _classi()
    return _with(note, classi_query.get_post(data, post_id))


@mcp.tool()
async def classi_download(entry_cd: str) -> str:
    """Classi の連絡の添付（PDF など）を利用者の PC のダウンロードフォルダに保存し、保存先のパスを返す。"""
    from . import classi
    from .download import DownloadError
    try:
        path = await to_thread(classi.download, entry_cd)
    except DownloadError as e:
        return str(e)
    except Exception as e:
        return f"保存できませんでした: {e}"
    return f"保存しました: {path}"


def main():
    mcp.run()


if __name__ == "__main__":
    main()
