"""添付ファイルから、検索に使う文字を取り出す。

返り値: 文字（取り出せなかったら ""）。読めない種類（画像・音声など）は None。
★ 写真を撮っただけの PDF（スキャン）は文字を持たないので "" になる。文字認識はしない。
★ DIMI（classroom_get）にも同じものを置いている。直すときは両方。
"""
import io
import logging
import os
import re
import zipfile
from typing import Optional
from xml.etree import ElementTree

MAX_CHARS = 100_000
MAX_PAGES = 200

_SPACES = re.compile(r"[ \t　]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")

_KINDS = {
    ".pdf": "pdf", "application/pdf": "pdf",
    ".docx": "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    ".pptx": "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    ".xlsx": "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    ".txt": "txt", ".csv": "txt", "text/plain": "txt", "text/csv": "txt",
}


def kind(name: str = "", mime: str = "") -> Optional[str]:
    return _KINDS.get(os.path.splitext(name or "")[1].lower()) or _KINDS.get((mime or "").split(";")[0].strip())


def extract(data: bytes, name: str = "", mime: str = "") -> Optional[str]:
    k = kind(name, mime)
    if k is None and data[:5] == b"%PDF-":
        k = "pdf"
    if k is None:
        return None
    try:
        text = {"pdf": _pdf, "docx": _docx, "pptx": _pptx, "xlsx": _xlsx, "txt": _txt}[k](data)
    except Exception:
        # 壊れたファイル・鍵付きの PDF など。検索に使えないだけで、取得は止めない
        return ""
    text = text.replace("\x00", "")
    text = _BLANK_LINES.sub("\n", "\n".join(_SPACES.sub(" ", line).strip() for line in text.splitlines()))
    return text.strip()[:MAX_CHARS]


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    # 字形の対応表が欠けた PDF で、1ページごとに警告が大量に出る
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        reader.decrypt("")
    out = []
    for page in reader.pages[:MAX_PAGES]:
        out.append(page.extract_text() or "")
        if sum(map(len, out)) > MAX_CHARS:
            break
    return "\n".join(out)


def _xml_text(xml: bytes, paragraph: str) -> str:
    """名前空間を問わず、t 要素の文字を拾い、paragraph 要素の終わりで改行する。"""
    out = []
    for event, el in ElementTree.iterparse(io.BytesIO(xml), events=("end",)):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "t" and el.text:
            out.append(el.text)
        elif tag == paragraph:
            out.append("\n")
        elif tag == "tab":
            out.append(" ")
    return "".join(out)


def _members(z: zipfile.ZipFile, pattern: str) -> list[str]:
    rx = re.compile(pattern)

    def number(name):
        m = re.search(r"(\d+)\.xml$", name)
        return int(m.group(1)) if m else 0
    return sorted((n for n in z.namelist() if rx.fullmatch(n)), key=number)


def _docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = ["word/document.xml"] + _members(z, r"word/(header|footer|footnotes)\d*\.xml")
        return "\n".join(_xml_text(z.read(n), "p") for n in names if n in z.namelist())


def _pptx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return "\n".join(_xml_text(z.read(n), "p") for n in _members(z, r"ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml"))


def _xlsx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        # 文字のセルは sharedStrings にまとめて入っている。数値のセルは拾わない
        names = [n for n in ["xl/sharedStrings.xml"] if n in z.namelist()] + _members(z, r"xl/worksheets/sheet\d+\.xml")
        return "\n".join(_xml_text(z.read(n), "si") for n in names)


def _txt(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")
