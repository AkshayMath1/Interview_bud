"""The diagrams in an HTML page: drawn by a real browser, then cut out one by one.

Docling reads an HTML page's text, tables and code, but drops its <svg> diagrams and
ignores <canvas> charts. Drawing an SVG on its own (cairosvg was tried) loses the page's
CSS, and boxes styled by CSS came out solid black. A headless browser (Chromium, run by
Playwright, with no window) draws the page as a person would see it, CSS included, so each
diagram is photographed as it really looks.

The page is the candidate's own file, but it may load things from the internet; every
such request is blocked, so reading a page sends nothing anywhere.
"""

import base64
import io

from PIL import Image

from reader.contract import Block

# Inline icons are 16 to 48 pixels; a diagram is hundreds. Smaller than this is skipped.
MIN_SIDE = 60
MIN_AREA = 120 * 120
VIEWPORT = {"width": 1280, "height": 900}
SCALE = 2  # Photographed at twice the size, so small labels stay readable.
LOAD_TIMEOUT_MS = 30_000
SETTLE_MS = 800  # Time for the page's own scripts to draw its charts.

# For each top-level <svg> and <canvas>: its size, its own words, the nearest heading above
# it and a caption, if it has one.
DESCRIBE_ELEMENTS = """
() => {
  const found = [];
  const els = Array.from(document.querySelectorAll('svg, canvas'))
    .filter(el => !(el.parentElement && el.parentElement.closest('svg')));
  els.forEach((el, i) => {
    el.setAttribute('data-reader-id', String(i));
    const box = el.getBoundingClientRect();
    const heading = document.evaluate(
      'preceding::*[self::h1 or self::h2 or self::h3 or self::h4][1]', el, null,
      XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
    const figure = el.closest('figure');
    const caption = (figure && figure.querySelector('figcaption'))
      ? figure.querySelector('figcaption').innerText
      : (el.getAttribute('aria-label') || (el.querySelector('title') || {}).textContent || '');
    const labels = el.tagName.toLowerCase() === 'svg'
      ? Array.from(el.querySelectorAll('text')).map(t => t.textContent.trim()).filter(Boolean)
      : [];
    found.push({id: String(i), tag: el.tagName.toLowerCase(), width: box.width,
                height: box.height, heading: heading ? heading.innerText.trim() : '',
                caption: (caption || '').trim(), labels});
  });
  return found;
}
"""


def blank(png: bytes) -> bool:
    """True if the picture is one colour: a canvas whose script never drew (it needed a
    library from the internet, which is blocked)."""
    image = Image.open(io.BytesIO(png)).convert("L")
    low, high = image.getextrema()
    return low == high


def html_pictures(file_name: str, html: str) -> tuple[list[Block], list[str]]:
    from playwright.sync_api import sync_playwright

    blocks: list[Block] = []
    small = hidden = empty = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport=VIEWPORT, device_scale_factor=SCALE)
            page.route("**/*", lambda route: route.abort())  # Nothing leaves the container.
            page.set_content(html, wait_until="load", timeout=LOAD_TIMEOUT_MS)
            page.wait_for_timeout(SETTLE_MS)
            title = (page.title() or file_name).strip()
            for number, found in enumerate(page.evaluate(DESCRIBE_ELEMENTS), 1):
                width, height = found["width"], found["height"]
                if width == 0 or height == 0:  # Not drawn: in a closed tab, menu or dialog.
                    hidden += 1
                    continue
                if min(width, height) < MIN_SIDE or width * height < MIN_AREA:
                    small += 1
                    continue
                element = page.locator(f'[data-reader-id="{found["id"]}"]')
                png = element.screenshot(timeout=LOAD_TIMEOUT_MS)
                if blank(png):
                    empty += 1
                    continue
                headings = [title] + ([found["heading"]] if found["heading"] != title else [])
                kind = "diagram" if found["tag"] == "svg" else "chart"
                blocks.append(
                    Block(
                        kind="picture",
                        headings=[h for h in headings if h],
                        text="",  # OCR runs on it next, in reader.server.
                        origin=f"{kind} {number}",
                        image_png_base64=base64.b64encode(png).decode("ascii"),
                        labels=found["labels"],
                        caption=found["caption"] or None,
                        picture_class=kind,
                    )
                )
        finally:
            browser.close()
    notes = []
    if small:
        notes.append(f"{small} small SVGs skipped as icons.")
    if hidden:
        notes.append(f"{hidden} diagrams not shown on the page (in a closed tab or menu): skipped.")
    if empty:
        notes.append(f"{empty} charts were blank: their script needs the internet (blocked).")
    return blocks, notes
