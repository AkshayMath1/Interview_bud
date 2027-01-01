"""Which PDF pages get OCR, how they are grouped for reading, and a slide's title. Plain
Python, so it is tested without Docling.
"""

# Which pages of a PDF get OCR. A page with almost no text of its own is a scan, or a slide
# saved as a picture; one with little text and a big picture may have words in the picture
# (a certificate's title is often part of its background). Other pages don't: OCR on real
# text only added errors ("Al" for "AI", stray characters). Where OCR runs, it reads the
# page's pictures only, so the text the page does have stays exact.
SCAN_WORDS = 10
FEW_WORDS = 100
BIG_PICTURE = 0.15  # Of the page's area.
# A slide's typed title: its tallest line, at least this much of the page's shorter side
# (about 14 points on A4; page numbers and footers are smaller).
TITLE_HEIGHT = 0.024
# Pages read with OCR at a time: each holds its picture in memory until its run is done.
OCR_PAGES = 8


def needs_ocr(words: int, biggest_picture: float) -> bool:
    return words < SCAN_WORDS or (words < FEW_WORDS and biggest_picture >= BIG_PICTURE)


def title_of(lines: list[tuple[float, str]]) -> str | None:
    """A page's title from its typed lines, given as (height, text). None if the tallest is
    not a title: small, or a single letter of a spaced-out word."""
    height, text = max(lines, key=lambda line: line[0], default=(0.0, ""))
    text = " ".join(text.split())
    return text if height >= TITLE_HEIGHT and sum(c.isalpha() for c in text) >= 3 else None


def page_runs(ocr: list[bool], titles: dict[int, str]) -> list[tuple[int, int, bool]]:
    """Neighbouring pages that are read the same way, as (first page, last page, OCR). A page
    with a title starts a new run: read together, Docling can join its text to the slide
    before it."""
    runs: list[tuple[int, int, bool]] = []
    for number, wanted in enumerate(ocr, 1):
        if runs:
            first, last, same = runs[-1]
            full = wanted and number - first >= OCR_PAGES
            if same == wanted and not full and number not in titles:
                runs[-1] = (first, number, wanted)
                continue
        runs.append((number, number, wanted))
    return runs
