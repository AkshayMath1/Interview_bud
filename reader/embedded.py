"""What Docling drops from inside a file: pictures written into a Markdown file, and the
charts Word draws from numbers. Plain Python, so it is tested without Docling.
"""

import base64
import binascii
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

# ElementTree loads nothing from outside, and the XML library inside Python (expat, 2.4.1 and
# later) stops entities that grow without end: the reason for the S314 exceptions below.

# ![alt](data:image/png;base64,...) or <img src="data:...">, and the same with a link.
MARKDOWN_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]*)>?[^)]*\)")
HTML_IMAGE = re.compile(r"<img\b[^>]*>", re.I)
DATA_URI = re.compile(r"data:image/[\w.+-]+;base64,(.*)", re.S | re.I)
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
# Stands where a picture was, so the picture keeps its place and heading in the file.
PLACE = "READERPICTUREPLACE{}X"
PLACE_FOUND = re.compile(r"^READERPICTUREPLACE(\d+)X$")


@dataclass(frozen=True)
class EmbeddedPicture:
    data: bytes
    alt: str


def take_markdown_pictures(text: str) -> tuple[str, list[EmbeddedPicture], int]:
    """The text with each embedded picture swapped for a PLACE paragraph, the pictures, and
    how many others could not be had: links to files or websites, or broken data.

    A picture's place goes after the paragraph, list or table it is in, which would
    otherwise be cut in two. Code is left alone: a picture in it is an example."""
    pictures: list[EmbeddedPicture] = []
    missing = 0
    waiting: list[str] = []

    def take(alt: str, source: str) -> str:
        nonlocal missing
        embedded = DATA_URI.match(source)
        try:
            data = base64.b64decode(embedded[1], validate=True) if embedded else b""
        except binascii.Error:
            data = b""
        if not data:
            missing += 1
            return alt
        waiting.append(PLACE.format(len(pictures)))
        pictures.append(EmbeddedPicture(data, alt.strip()))
        return alt

    def from_html(tag: re.Match) -> str:
        source = re.search(r"""\bsrc\s*=\s*["']([^"']*)""", tag[0], re.I)
        alt = re.search(r"""\balt\s*=\s*["']([^"']*)""", tag[0], re.I)
        return take(alt[1] if alt else "", source[1] if source else "")

    lines: list[str] = []
    fence = ""
    for line in text.split("\n"):
        mark = FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            if not line.strip() and waiting:
                lines += [x for place in waiting for x in ("", place)]
                waiting = []
            # Code inside a line (`![a](b)`) is split off, and only the rest is searched.
            line = "".join(
                bit
                if bit.startswith("`")
                else HTML_IMAGE.sub(from_html, MARKDOWN_IMAGE.sub(lambda m: take(m[1], m[2]), bit))
                for bit in re.split(r"(`[^`]*`)", line)
            )
        lines.append(line)
    lines += [x for place in waiting for x in ("", place)]
    return "\n".join(lines), pictures, missing


@dataclass(frozen=True)
class WordChart:
    title: str
    kind: str  # "bar chart", "line chart", "pie chart"...
    table: str  # Its numbers, as a Markdown table.


def word_charts(data: bytes) -> list[WordChart | None]:
    """The charts in a .docx, in the document's order, read from the numbers Word keeps with
    each one: exact, where a picture of the chart would have to be guessed from. None for a
    chart without them."""
    with zipfile.ZipFile(io.BytesIO(data)) as docx:
        names = set(docx.namelist())
        if "word/_rels/document.xml.rels" not in names:
            return []
        targets = {
            link.get("Id"): posixpath.normpath(posixpath.join("/word", link.get("Target", "")))[1:]
            for link in ElementTree.fromstring(docx.read("word/_rels/document.xml.rels"))  # noqa: S314
        }
        charts: list[WordChart | None] = []
        document = ElementTree.fromstring(docx.read("word/document.xml"))  # noqa: S314
        for node in document.iter():
            if not node.tag.endswith("/chart}chart"):
                continue
            target = next((targets.get(v) for k, v in node.items() if k.endswith("}id")), None)
            charts.append(_chart(docx.read(target)) if target in names else None)
    return charts


def _named(node, name: str):
    return [child for child in node.iter() if child.tag.rpartition("}")[2] == name]


def _points(node, name: str) -> dict[int, str]:
    """A series' names or values by their place: a gap in the data is simply not there."""
    return {
        int(point.get("idx", 0)): " ".join(v.text or "" for v in _named(point, "v")).strip()
        for part in _named(node, name)[:1]
        for point in _named(part, "pt")
    }


def _chart(xml: bytes) -> WordChart | None:
    root = ElementTree.fromstring(xml)  # noqa: S314
    plots = [n for n in root.iter() if re.search(r"\}\w+Chart$", n.tag)]
    columns: list[tuple[str, dict[int, str]]] = []
    labels: dict[int, str] = {}
    for series in (s for plot in plots for s in _named(plot, "ser")):
        name = " ".join(v.text or "" for tx in _named(series, "tx")[:1] for v in _named(tx, "v"))
        values = _points(series, "val") or _points(series, "yVal")
        labels = labels or _points(series, "cat") or _points(series, "xVal")
        columns.append((name.strip() or f"Series {len(columns) + 1}", values))
    rows = sorted({place for _, values in columns for place in values})
    if not rows:
        return None
    titles = [t for t in _named(root, "title")[:1]]
    title = "".join(t.text or "" for node in titles for t in _named(node, "t")).strip()
    kind = re.sub(r"3D", "", plots[0].tag.rpartition("}")[2].removesuffix("Chart"))

    def row(cells: list[str]) -> str:
        return "| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |"

    table = [row(["", *(name for name, _ in columns)]), "|---" * (len(columns) + 1) + "|"]
    table += [
        row([labels.get(at, str(at + 1)), *(values.get(at, "") for _, values in columns)])
        for at in rows
    ]
    return WordChart(title, f"{kind} chart", "\n".join(table))
