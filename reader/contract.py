"""What the reader and the app agree on: the request, and the blocks that come back.

Only pydantic here, so the app can import it without Docling.
"""

from typing import Literal

from pydantic import BaseModel, Field

READ_PATH = "/read"

# The biggest file the reader takes. The largest test file, a 30-page brochure, is 4 MB.
MAX_FILE_BYTES = 25 * 1024 * 1024

# What the reader can read, by file ending. Docling reads more (PowerPoint, Excel...), but
# these are the ones tried on real files (see the step 6b guide).
SUPPORTED = (".pdf", ".docx", ".html", ".htm", ".md", ".csv", ".txt", ".png", ".jpg", ".jpeg")

BlockKind = Literal["text", "table", "code", "picture"]


class ReadRequest(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str
    # Pictures are slow (a description takes about 10 seconds each) and a résumé or job
    # description needs only its text, so they are asked for only for documents.
    with_pictures: bool = True


class Block(BaseModel):
    """One piece of a file, in reading order: text under one heading, a table, code, or a
    picture worth describing."""

    kind: BlockKind
    headings: list[str] = Field(description="From the file's title down to this block's heading.")
    text: str = Field(description="For a picture: the words OCR read in it, if any.")
    page: int | None = None  # PDFs only.
    # Pictures only, for the describer: the picture, where it came from, and its context.
    origin: str | None = None  # "picture 3 on page 7", "diagram 4", "the whole image"
    image_png_base64: str | None = None
    labels: list[str] = Field(default_factory=list)  # A diagram's own text, exactly as written.
    caption: str | None = None
    picture_class: str | None = None  # Docling's guess, such as pie_chart or flow_chart.


class ReadResult(BaseModel):
    file_name: str
    blocks: list[Block]
    notes: list[str] = Field(
        default_factory=list,
        description="What the reader did that the candidate should know, such as pictures skipped.",
    )
