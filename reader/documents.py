"""PDF, Word, HTML, Markdown and CSV, through Docling, as blocks in reading order.

Docling finds the structure: headings, paragraphs, lists, tables, code and pictures. This
module walks what it found and keeps each kind whole: a table becomes a Markdown table,
code stays code, and text is grouped by the heading it sits under.
"""

import io
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache

from PIL import Image

from reader.contract import Block
from reader.embedded import (
    PLACE_FOUND,
    EmbeddedPicture,
    WordChart,
    take_markdown_pictures,
    word_charts,
)
from reader.pages import needs_ocr, page_runs, title_of
from reader.pictures import ocr_text, png_base64, top_class, worth_describing
from reader.text_files import decode

MODEL_DIR = "/models/docling"  # Where the Dockerfile put Docling's models.

# Pictures are cut out at twice the page's size, so small print in a chart stays readable.
PICTURE_SCALE = 2.0

TEXT_LABELS = {"text", "paragraph", "list_item", "caption", "footnote", "reference", "formula"}


@cache
def converter(with_pictures: bool, ocr: bool):
    """One Docling converter per setting, made once: making one loads its models."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        ConvertPipelineOptions,
        PdfPipelineOptions,
        RapidOcrOptions,
    )
    from docling.document_converter import (
        DocumentConverter,
        HTMLFormatOption,
        PdfFormatOption,
        WordFormatOption,
    )

    pdf = PdfPipelineOptions(artifacts_path=MODEL_DIR, do_ocr=ocr)
    if ocr:
        pdf.ocr_options = RapidOcrOptions(force_full_page_ocr=False)
    pdf.generate_picture_images = with_pictures
    pdf.images_scale = PICTURE_SCALE
    pdf.do_picture_classification = with_pictures
    simple = ConvertPipelineOptions(
        artifacts_path=MODEL_DIR, do_picture_classification=with_pictures
    )
    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pdf),
            InputFormat.DOCX: WordFormatOption(pipeline_options=simple),
            InputFormat.HTML: HTMLFormatOption(pipeline_options=simple),
        }
    )


def convert(
    file_name: str,
    data: bytes,
    with_pictures: bool,
    ocr: bool = False,
    pages: tuple[int, int] | None = None,
):
    from docling.datamodel.base_models import DocumentStream

    stream = DocumentStream(name=file_name, stream=io.BytesIO(data))
    only = {"page_range": pages} if pages else {}
    return converter(with_pictures, ocr).convert(stream, **only).document


def pdf_pages(data: bytes) -> tuple[list[bool], dict[int, str]]:
    """Whether each page needs OCR, and the typed titles of those that do, by page number."""
    import pypdfium2
    from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE

    wanted: list[bool] = []
    titles: dict[int, str] = {}
    with pypdfium2.PdfDocument(data) as pdf:
        for number, page in enumerate(pdf, 1):
            typed = page.get_textpage()
            words = len(typed.get_text_range().split())
            width, height = page.get_size()
            biggest = 0.0
            for item in page.get_objects(filter=[FPDF_PAGEOBJ_IMAGE], max_depth=3):
                left, bottom, right, top = item.get_bounds()
                across = max(0.0, min(right, width) - max(left, 0.0))
                up = max(0.0, min(top, height) - max(bottom, 0.0))
                biggest = max(biggest, across * up / (width * height))
            wanted.append(needs_ocr(words, biggest))
            if wanted[-1]:
                boxes = [typed.get_rect(n) for n in range(typed.count_rects())]
                lines = [
                    ((box[3] - box[1]) / min(width, height), typed.get_text_bounded(*box))
                    for box in boxes
                ]
                if title := title_of(lines):
                    titles[number] = title
    return wanted, titles


def read_document(
    file_name: str, data: bytes, with_pictures: bool
) -> tuple[list[Block], list[str]]:
    notes: list[str] = []
    ending = file_name.lower().rpartition(".")[2]
    extra = Extra()
    if ending == "pdf":
        wanted, extra.titles = pdf_pages(data)
        if any(wanted):
            notes.append(
                f"{sum(wanted)} of {len(wanted)} pages had little or no text: read with OCR."
            )
        documents = (
            convert(file_name, data, with_pictures, ocr, (first, last))
            for first, last, ocr in page_runs(wanted, extra.titles)
        )
    else:
        if ending == "md":
            text, extra.pictures, linked = take_markdown_pictures(decode(data))
            data = text.encode("utf-8")
            if linked:
                notes.append(f"{linked} pictures not read: they are links, not in the file.")
        elif ending == "docx":
            extra.charts = word_charts(data)
        documents = iter([convert(file_name, data, with_pictures)])
    blocks = walk(documents, with_pictures, notes, extra)
    return blocks, notes


@dataclass
class Extra:
    """What was taken from the file itself, because Docling drops or misreads it."""

    pictures: list[EmbeddedPicture] = field(default_factory=list)  # Markdown
    charts: list[WordChart | None] = field(default_factory=list)  # Word
    titles: dict[int, str] = field(default_factory=dict)  # PDF pages read with OCR.


def label_of(item) -> str:
    """The item's label as plain text, such as "list_item" ("" for no item)."""
    label = getattr(item, "label", "")
    return str(getattr(label, "value", label))


def walk(documents: Iterable, with_pictures: bool, notes: list[str], extra: Extra) -> list[Block]:
    """The items as blocks. A PDF comes as several documents, one for each run of pages, and
    a heading goes on counting from one to the next. Text under the same
    headings (and, in a PDF, on the same page) is joined into one block; the chunker cuts it
    later to fit the embedder."""
    from docling_core.types.doc import (
        CodeItem,
        PictureItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []  # (level, text): the title is level 0.
    skipped = unread = 0
    picture_number = 0
    charts = iter(extra.charts)
    titles = sorted(extra.titles.items())

    def path() -> list[str]:
        return [text for _, text in headings]

    def page_of(item) -> int | None:
        return item.prov[0].page_no if getattr(item, "prov", None) else None

    def add_text(text: str, page: int | None, joiner: str = "\n\n") -> None:
        last = blocks[-1] if blocks else None
        if last and last.kind == "text" and last.headings == path() and last.page == page:
            last.text += joiner + text
        else:
            blocks.append(Block(kind="text", headings=path(), text=text.lstrip(), page=page))

    def add_picture(image, origin: str, picture_class, caption, page=None) -> None:
        blocks.append(
            Block(
                kind="picture",
                headings=path(),
                text=ocr_text(image),
                page=page,
                origin=origin,
                image_png_base64=png_base64(image),
                caption=caption or None,
                picture_class=picture_class,
            )
        )

    # Bold text, links and code inside a sentence come as separate pieces of one "inline"
    # group: "**Order Service Rewrite**: rebuilt..." is two pieces. They are joined back
    # into one paragraph. A list item holding such a group has no text of its own.
    for document in documents:
        last_inline: str | None = None
        bullet = False
        for item, _level in document.iterate_items():
            # A slide's typed title is its heading, even where Docling took it for part of a
            # picture. A slide with only a title has no items: its title goes to the next one.
            while titles and titles[0][0] <= (page_of(item) or 0):
                headings[:] = [(1, titles.pop(0)[1])]
            if isinstance(item, TitleItem | SectionHeaderItem):
                typed = extra.titles.get(page_of(item) or 0)
                if typed and typed in item.text:  # The same title, maybe with stray OCR words.
                    continue
                level = 0 if isinstance(item, TitleItem) else int(getattr(item, "level", 1))
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, item.text.strip()))
            elif isinstance(item, TableItem):
                table = item.export_to_markdown(doc=document).strip()
                caption = item.caption_text(document).strip()
                if table:
                    # Docling sometimes puts the caption on top of the table itself.
                    text = f"{caption}\n\n{table}" if caption and caption not in table else table
                    blocks.append(
                        Block(kind="table", headings=path(), text=text, page=page_of(item))
                    )
            elif isinstance(item, CodeItem):
                if item.text.strip():
                    blocks.append(
                        Block(kind="code", headings=path(), text=item.text, page=page_of(item))
                    )
            elif isinstance(item, PictureItem):
                picture_number += 1
                if not with_pictures:
                    continue
                image = item.get_image(document)
                if image is None:
                    # A chart Word draws itself: Docling finds its place, the file has its numbers.
                    chart = next(charts, None)
                    if chart is None:
                        unread += 1
                        continue
                    title = f"{chart.title or 'Chart'} ({chart.kind})"
                    blocks.append(
                        Block(kind="table", headings=path(), text=f"{title}\n\n{chart.table}")
                    )
                    continue
                picture_class, _ = top_class(item)
                if not worth_describing(picture_class, image):
                    skipped += 1
                    continue
                page = page_of(item)
                where = f"picture {picture_number}" + (f" on page {page}" if page else "")
                add_picture(image, where, picture_class, item.caption_text(document).strip(), page)
            elif isinstance(item, TextItem) and label_of(item) in TEXT_LABELS:
                place = PLACE_FOUND.match(item.text.strip())
                if place and int(place[1]) < len(extra.pictures):
                    picture_number += 1
                    found = extra.pictures[int(place[1])]
                    if not with_pictures:
                        continue
                    try:
                        image = Image.open(io.BytesIO(found.data))
                        image.load()
                    except (OSError, ValueError, Image.DecompressionBombError):  # SVG, or broken.
                        unread += 1
                        continue
                    if worth_describing(None, image):
                        add_picture(image, f"picture {picture_number}", None, found.alt)
                    else:
                        skipped += 1
                    continue
                parent = item.parent.resolve(document) if item.parent else None
                inline = item.parent.cref if label_of(parent) == "inline" else None
                if label_of(item) == "list_item" and not item.text.strip():
                    bullet, last_inline = True, None  # Its text follows, in an inline group.
                    continue
                text = item.text if inline else item.text.strip()
                if not text.strip():
                    continue
                if inline and inline == last_inline:  # The next piece of the same sentence.
                    glue = "" if text[0].isspace() or text[0] in ",.;:!?)" else " "
                    add_text(text.rstrip(), page_of(item), glue)
                    continue
                last_inline = inline
                if label_of(item) == "list_item" or bullet:
                    text = f"- {text.strip()}"
                    bullet = False
                add_text(text.strip(), page_of(item))
    for chart in filter(None, charts if with_pictures else []):  # No place found: at the end.
        title = f"{chart.title or 'Chart'} ({chart.kind})"
        blocks.append(Block(kind="table", headings=path()[:1], text=f"{title}\n\n{chart.table}"))
    if skipped:
        notes.append(f"{skipped} pictures skipped as logos, icons or photos.")
    if unread:
        notes.append(
            f"{unread} pictures or charts NOT read: no picture could be had from the file."
        )
    return blocks
