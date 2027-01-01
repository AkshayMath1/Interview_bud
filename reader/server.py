"""The reader's web service: POST /read with one file, get its blocks back.

One file at a time: Docling's models take about 2 GB of memory while they work, and the
reader is used when files change, not during an interview. The work is done in a process of
its own (reader/worker.py), so that memory is given back.
"""

import base64
import binascii
import hmac
import io
import logging
import threading
from pathlib import PurePath

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from reader.contract import MAX_FILE_BYTES, READ_PATH, SUPPORTED, Block, ReadRequest, ReadResult
from reader.worker import Worker, WorkerDied

logger = logging.getLogger(__name__)
one_at_a_time = threading.Lock()
worker = Worker()

# Base64 makes a file a third bigger; the rest of the request is a few hundred bytes.
MAX_BODY_BYTES = MAX_FILE_BYTES * 4 // 3 + 4096

# The heavy modules (Docling, PyTorch, the browser) are imported when first needed, so this
# file and the text reader can be tested without them.


def read_file(file_name: str, data: bytes, with_pictures: bool) -> ReadResult:
    """The file's blocks, by its ending. Raises ValueError for a file it can't read."""
    ending = PurePath(file_name).suffix.lower()
    if ending not in SUPPORTED:
        raise ValueError(f"can't read {ending or 'files without an ending'} files")
    notes: list[str] = []
    if ending == ".txt":
        from reader.text_files import read_text_file

        blocks = read_text_file(file_name, data)
    elif ending in (".png", ".jpg", ".jpeg"):
        from reader.images import read_image

        blocks = read_image(file_name, data) if with_pictures else []
    else:
        from reader.documents import read_document

        blocks, notes = read_document(file_name, data, with_pictures)
        if ending in (".html", ".htm") and with_pictures:
            blocks += html_diagrams(file_name, data, notes)
    return ReadResult(file_name=file_name, blocks=blocks, notes=notes)


def html_diagrams(file_name: str, data: bytes, notes: list[str]) -> list[Block]:
    from PIL import Image

    from reader.browser import html_pictures
    from reader.pictures import ocr_text
    from reader.text_files import decode

    pictures, browser_notes = html_pictures(file_name, decode(data))
    notes.extend(browser_notes)
    for picture in pictures:
        # An SVG's own words are exact, so OCR is only for a canvas chart, which has none.
        if not picture.labels and picture.image_png_base64:
            image = Image.open(io.BytesIO(base64.b64decode(picture.image_png_base64)))
            picture.text = ocr_text(image)
    return pictures


def _read_locked(asked: ReadRequest, data: bytes) -> ReadResult:
    with one_at_a_time:
        return worker.run(read_file, asked.file_name, data, asked.with_pictures)


def build_app(key: str) -> Starlette:
    if not key:
        raise ValueError("READER_KEY is missing. Set it in .env (see .env.example).")
    expected = f"Bearer {key}".encode()

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def read(request: Request) -> JSONResponse:
        # Compared in constant time, so the answer's timing doesn't give the key away.
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected):
            return JSONResponse({"error": "wrong or missing key"}, status_code=401)
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return JSONResponse({"error": "file too big"}, status_code=413)
        try:
            asked = ReadRequest.model_validate_json(body)
            data = base64.b64decode(asked.content_base64, validate=True)
        except (ValidationError, binascii.Error):
            return JSONResponse({"error": "not a valid read request"}, status_code=422)
        if len(data) > MAX_FILE_BYTES:
            return JSONResponse({"error": "file too big"}, status_code=413)
        try:
            result = await run_in_threadpool(_read_locked, asked, data)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=415)
        except WorkerDied:
            logger.error("Reading %s killed the worker", asked.file_name)
            return JSONResponse(
                {"error": "the reader ran out of memory. Give Docker more, or split the file"},
                status_code=507,
            )
        except Exception as error:  # A file Docling can't parse: say so, and keep serving.
            logger.exception("Reading %s failed", asked.file_name)
            return JSONResponse(
                {"error": f"couldn't read {asked.file_name}: {type(error).__name__}"},
                status_code=422,
            )
        return JSONResponse(result.model_dump())

    return Starlette(routes=[Route("/health", health), Route(READ_PATH, read, methods=["POST"])])
