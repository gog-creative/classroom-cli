"""Classroom の画面が自分で叩いている内部 RPC（batchexecute）を、ログイン済みのページの中から呼ぶ。

非公式な経路なので、Google のビルド更新で rpcid やマスクが変わると壊れる。
そのときは件数が黙って減るのではなく RpcError になるようにしてある（握りつぶさないこと）。

rpcid（2026-09 に実測）:
    pONvgf  ストリーム（本文つき・ページング可）
    sLc6hf  投稿1件ぶんのコメント
    UG41I   利用者 ID → 表示名
    t51ITc  投稿1件ぶんの添付
"""
import base64
import json
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .text import html_str_to_text

JST = timezone(timedelta(hours=9))

RPC_STREAM = "pONvgf"
RPC_COMMENTS = "sLc6hf"
RPC_USERS = "UG41I"
RPC_MATERIALS = "t51ITc"

# 応答に含めるフィールドのマスク。画面が送っているものの写し。削ると必要な項目が欠ける。
_STREAM_MASK = json.loads(
    "[[[1,1,1,1,1,null,null,[1,1,1,null,1,1,1],1,1,1,1,1,1,null,null,null,null,1,null,"
    "null,null,1,[1],1,[null,null,1,1,1,null,1]],[1,1,1,1,1,1,[1],1,null,[1,1],1,1,null,"
    "1,[[1,1,[],[null,1]],1,1],null,null,null,1],[null,1],null,[1,1]],[[1,1,1,1,1,null,"
    "null,[1,1,1,null,1,1,1],1,1,1,1,1,1,null,null,null,null,1,null,null,null,1,[1],1,"
    "[null,null,1,1,1,null,1]]],[[1,1,1,1,1,null,null,[1,1,1,null,1,1,1],1,1,1,1,1,1,"
    "null,null,null,null,1,null,null,null,1,[1],1,[null,null,1,1,1,null,1]],[1,1,1,1,1,"
    "1,[1],1,null,[1,1],1,1,null,1,[[1,1,[],[null,1]],1,1],null,null,null,1],[1]],null,"
    "null,[[1,1,1,1,1,null,null,[1,1,1,null,1,1,1],1,1,1,1,1,1,null,null,null,null,1,"
    "null,null,null,1,[1],1,[null,null,1,1,1,null,1]]]]"
)
_COMMENT_MASK = json.loads("[1,1,1,1,null,null,[1],1,null,3,[1,null,1]]")
# 画面は UG41I を2種類のマスクで呼ぶ。長い方は ID しか返さないので、名前が取れるこちらを使う
_USER_MASK = json.loads("[1,1,null,1,null,1,null,null,1,1,1,1,null,null,1]")
_MATERIAL_MASK = json.loads(
    "[null,1,1,1,1,1,null,1,1,1,1,1,1,null,[[1,1,1,1,1],1,1,1,1,1,1],"
    "[[1,1,1,1,1],1,1,1,[1,1]],1,null,1,[[1,1,1,1,1],1,1],1,[[1,1,1,1,1],1]]"
)

# ストリーム項目のフィールド位置
F_IDENT = 0      # ["<投稿ID>", ["<コースID>"]]
F_CREATED = 1    # ms epoch
F_UPDATED = 2
F_AUTHOR = 4     # ["<利用者ID>"]
F_TITLE = 5      # 課題・資料のタイトル。お知らせでは null
F_TEXT = 27

FU_IDENT = 0
FU_NAME = 1
FU_STATE = 10    # 1=生きているアカウント 2=消えたアカウント

FC_IDENT = 0
FC_CREATED = 1
FC_AUTHOR = 4

FM_NAME = 0
FM_IDENT = 2     # Drive のファイル ID など。素のリンクではここが URL
FM_KIND = 3
FM_MIME = 4
FM_URL = 6

MATERIAL_KINDS = {2: "drive", 3: "youtube", 4: "link", 7: "form"}


class RpcError(RuntimeError):
    pass


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, JST).replace(microsecond=0).isoformat()


# Cookie もトークンもページが持っているものを使うので、こちらで組み立て直さない。
_FETCH_JS = """
async (jobs) => {
    const w = window.WIZ_global_data;
    const one = async ([rpcid, argsJson]) => {
        const url = location.origin + '/_/ClassroomUi/data/batchexecute'
            + '?rpcids=' + rpcid
            + '&source-path=' + encodeURIComponent(location.pathname)
            + '&f.sid=' + encodeURIComponent(w.FdrFJe)
            + '&bl=' + encodeURIComponent(w.cfb2h)
            + '&hl=ja&_reqid=' + Math.floor(Math.random() * 900000 + 100000)
            + '&rt=c';
        const freq = JSON.stringify([[[rpcid, argsJson, null, 'generic']]]);
        const res = await fetch(url, {
            method: 'POST',
            credentials: 'include',
            headers: { 'content-type': 'application/x-www-form-urlencoded;charset=UTF-8' },
            body: 'f.req=' + encodeURIComponent(freq) + '&at=' + encodeURIComponent(w.SNlM0e) + '&',
        });
        if (!res.ok) { throw new Error('http ' + res.status); }
        return await res.text();
    };
    return await Promise.all(jobs.map(one));
}
"""


def _unwrap(body: str, rpcid: str) -> Any:
    # 正規表現で切り出さない。ペイロードは二重にエスケープされた JSON で、本文の "]" で途中で切れる
    if body.startswith(")]}'"):
        body = body.split("\n", 1)[1]
    decoder = json.JSONDecoder()
    i = 0
    while i < len(body):
        while i < len(body) and body[i] != "[":
            i += 1
        if i >= len(body):
            break
        try:
            chunk, i = decoder.raw_decode(body, i)
        except ValueError:
            break
        for entry in chunk:
            if (isinstance(entry, list) and len(entry) > 2 and entry[0] == "wrb.fr"
                    and entry[1] == rpcid and entry[2]):
                return json.loads(entry[2])
    raise RpcError(f"{rpcid}: 応答に wrb.fr が無い（{len(body)}バイト）")


def _find_rt(node: Any) -> Optional[list]:
    if isinstance(node, list):
        if len(node) >= 2 and node[0] == "edu.rt" and isinstance(node[1], str):
            return node
        for child in node:
            found = _find_rt(child)
            if found:
                return found
    return None


def _find_html(node: Any) -> str:
    if isinstance(node, str):
        return node if node.lstrip().startswith("<") else ""
    if isinstance(node, list):
        for child in node:
            found = _find_html(child)
            if found:
                return found
    return ""


def _rich_text(node: Any) -> str:
    # プレーン側だけだと太字・リンク・箇条書きが消えるので、HTML 版があればそちらを起こす
    rt = _find_rt(node)
    if rt is None:
        return ""
    html = _find_html(rt[2:])
    return html_str_to_text(html) if html else rt[1]


class ClassroomRpc:
    def __init__(self, page, concurrency: int = 6):
        self.page = page
        self.concurrency = concurrency

    def _call_many(self, rpcid: str, args_list: list) -> list:
        out = []
        for i in range(0, len(args_list), self.concurrency):
            batch = args_list[i:i + self.concurrency]
            jobs = [[rpcid, json.dumps(a, separators=(",", ":"))] for a in batch]
            bodies = self.page.evaluate(_FETCH_JS, jobs)
            out.extend(_unwrap(b, rpcid) for b in bodies)
        return out

    def stream_page(self, course_id: str, limit: int = 100,
                    token: Optional[str] = None) -> tuple[list, Optional[str]]:
        # フィルタを取り違えると、エラーではなく 0 件が返る
        args = [[limit, token, 1, 0], _STREAM_MASK, [[[2, 3], [[int(course_id)]], None, [2]]]]
        payload = self._call_many(RPC_STREAM, [args])[0]
        more = payload[1] if len(payload) > 1 else None
        next_token = None
        if isinstance(more, list) and len(more) > 1 and more[0] and isinstance(more[1], list):
            next_token = more[1][0]
        items = payload[2] if len(payload) > 2 and isinstance(payload[2], list) else []
        return items, next_token

    def comments_many(self, keys: list[tuple[str, str]]) -> dict[str, list[dict]]:
        """keys は (投稿ID, コースID)。"""
        args = [[[100, None, 1, 0], _COMMENT_MASK,
                 [[None, None, [2, 3]], [[int(p), [int(c)]]], None, None, [[2]]]]
                for p, c in keys]
        out: dict[str, list[dict]] = {}
        for (pid, _), payload in zip(keys, self._call_many(RPC_COMMENTS, args)):
            raw = payload[2] if len(payload) > 2 and isinstance(payload[2], list) else []
            parsed = [c for c in (comment_to_dict(x) for x in raw) if c]
            parsed.sort(key=lambda c: c["date"])
            out[pid] = parsed
        return out

    def materials_many(self, keys: list[tuple[str, str]]) -> dict[str, list[dict]]:
        # 1リクエストに2件以上並べると拒否される（1投稿1リクエスト）
        args = [[[None, None, 1, 0], [[int(p), [int(c)]]], [_MATERIAL_MASK]] for p, c in keys]
        out: dict[str, list[dict]] = {}
        for (pid, _), payload in zip(keys, self._call_many(RPC_MATERIALS, args)):
            rows = payload[1] if len(payload) > 1 and isinstance(payload[1], list) else []
            out[pid] = [m for m in (material_to_dict(r) for r in rows) if m]
        return out

    def users(self, ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        args = [[None, None, 1, 0], _USER_MASK, [[None, [[None, [int(i)]] for i in ids]]]]
        payload = self._call_many(RPC_USERS, [args])[0]
        records = payload[2] if len(payload) > 2 and isinstance(payload[2], list) else []
        out: dict[str, str] = {}
        for rec in records:
            if not isinstance(rec, list) or len(rec) <= FU_NAME:
                continue
            ident = rec[FU_IDENT]
            name = rec[FU_NAME]
            if not (isinstance(ident, list) and ident and isinstance(name, str) and name):
                continue
            state = rec[FU_STATE] if len(rec) > FU_STATE else 1
            out[ident[0]] = name if state == 1 else ""
        return out


def comment_to_dict(comment: Any) -> Optional[dict]:
    if not isinstance(comment, list) or len(comment) <= FC_AUTHOR:
        return None
    created = comment[FC_CREATED]
    if not isinstance(created, int):
        return None
    text = _rich_text(comment)
    if not text:
        return None
    author = comment[FC_AUTHOR]
    ident = comment[FC_IDENT]
    return {
        "id": ident[0] if isinstance(ident, list) and ident and isinstance(ident[0], str) else "",
        "date": _iso(created),
        "sender": str(author[0]) if isinstance(author, list) and author else "",
        "text": text,
    }


def material_to_dict(row: Any) -> Optional[dict]:
    if not isinstance(row, list) or not row:
        return None
    mat = row[0]
    if not isinstance(mat, list) or len(mat) <= FM_KIND:
        return None

    def field(i):
        value = mat[i] if len(mat) > i else None
        return value if isinstance(value, str) else ""

    kind_num = mat[FM_KIND]
    kind = MATERIAL_KINDS.get(kind_num, f"type{kind_num}")
    url = field(FM_URL) or field(FM_IDENT)
    if not url:
        return None
    return {
        "kind": kind,
        "name": field(FM_NAME) or url,
        "url": url,
        "mime": field(FM_MIME),
        "file_id": field(FM_IDENT) if kind == "drive" else "",
    }


def _fields(item: Any) -> Optional[list]:
    # 種類によって外側の入れ子が1段違う（お知らせ item[2][0]、課題・資料 item[1][0]）ので、
    # 位置で決め打ちせず「先頭が [<投稿ID>, [<コースID>]] の配列」を探す
    if not isinstance(item, list):
        return None
    for element in item:
        if not isinstance(element, list) or not element:
            continue
        candidate = element[0]
        if not isinstance(candidate, list) or len(candidate) <= F_TEXT:
            continue
        ident = candidate[F_IDENT]
        if (isinstance(ident, list) and len(ident) == 2 and isinstance(ident[0], str)
                and isinstance(candidate[F_CREATED], int)):
            return candidate
    return None


def item_to_post(item: Any, course_id: str) -> Optional[dict]:
    fields = _fields(item)
    if fields is None:
        return None
    created = fields[F_CREATED]
    author = fields[F_AUTHOR]
    title = fields[F_TITLE] if isinstance(fields[F_TITLE], str) else ""
    updated = fields[F_UPDATED] if isinstance(fields[F_UPDATED], int) else created
    return {
        "id": str(fields[F_IDENT][0]),
        "course_id": str(course_id),
        "date": _iso(created),
        # コメントが付いてもこれは動かない
        "updated": _iso(updated),
        "sender": str(author[0]) if isinstance(author, list) and author else "",
        "title": title,
        "text": _rich_text(fields[F_TEXT]),
        "comments": [],
    }


def collect_stream(rpc: ClassroomRpc, course_id: str, *, previous: Optional[dict] = None,
                   page_size: int = 100) -> dict[str, dict]:
    """previous を渡すと、1ページまるごと前回と同じだった時点で打ち切る（差分取得）。
    ストリームは更新日時の降順なので、変わったものは前の方に来る。"""
    posts: dict[str, dict] = {}
    token = None
    while True:
        items, token = rpc.stream_page(course_id, limit=page_size, token=token)
        changed = 0
        for item in items:
            post = item_to_post(item, course_id)
            if post is None:
                continue
            posts[post["id"]] = post
            before = (previous or {}).get(post["id"])
            if before is None or before.get("updated") != post["updated"]:
                changed += 1
        if previous is not None and items and changed == 0:
            break
        if not token:
            break
    return posts


def course_id_from_slug(slug: str) -> str:
    """URL の /c/<slug> は、コース ID を base64 にしたもの。"""
    return base64.urlsafe_b64decode(slug + "=" * (-len(slug) % 4)).decode()


def slug_from_url(url: str) -> Optional[str]:
    parts = urllib.parse.urlparse(url).path.strip("/").split("/")
    if "c" in parts:
        i = parts.index("c")
        if i + 1 < len(parts):
            return parts[i + 1]
    return None
