"""ホーム画面のリンクから、参加しているクラスの一覧を取る。

クラス一覧の RPC はまだ調べていないので、画面に並んでいるリンク（/c/<slug>）を拾っている。
アーカイブ済みのクラスはホームに出ないので対象外になる。
"""
import re

from .rpc import course_id_from_slug

_COLLECT_JS = r"""
() => {
    const out = [];
    for (const a of document.querySelectorAll('a[href]')) {
        const m = new URL(a.href, location.href).pathname.match(/^\/(?:u\/\d+\/)?c\/([A-Za-z0-9_-]+)\/?$/);
        if (!m) continue;
        const text = (a.innerText || a.getAttribute('aria-label') || '').trim();
        out.push([m[1], text]);
    }
    return out;
}
"""


def _clean(text: str) -> str:
    first = text.splitlines()[0] if text else ""
    return re.sub(r"\s+", " ", first).strip()


def list_courses(page) -> list[dict]:
    try:
        page.wait_for_function(f"() => ({_COLLECT_JS})().length > 0", timeout=20_000)
    except Exception:
        pass
    seen: dict[str, dict] = {}
    for slug, text in page.evaluate(_COLLECT_JS):
        try:
            cid = course_id_from_slug(slug)
        except Exception:
            continue
        if not cid.isdigit():
            continue
        name = _clean(text)
        entry = seen.setdefault(cid, {"id": cid, "slug": slug, "name": "",
                                      "url": f"https://classroom.google.com/c/{slug}"})
        if name and not entry["name"]:
            entry["name"] = name
    for entry in seen.values():
        entry["name"] = entry["name"] or f"クラス {entry['id']}"
    return list(seen.values())
