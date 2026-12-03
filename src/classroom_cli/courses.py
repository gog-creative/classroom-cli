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
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    # メニューのリンクは頭文字アイコン（「数」）が先頭に来る: 「数\n数学Ⅱ\n2年3組」
    if len(lines) >= 2 and len(lines[0]) == 1 and lines[1].startswith(lines[0]):
        lines = lines[1:]
    return lines[0] if lines else ""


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
        old = entry["name"]
        if name and (not old or (len(name) > len(old) and name.startswith(old))):
            entry["name"] = name
    for entry in seen.values():
        entry["name"] = entry["name"] or f"クラス {entry['id']}"
    return list(seen.values())
