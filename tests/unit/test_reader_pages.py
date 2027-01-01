"""Which PDF pages get OCR, how they are grouped, and a slide's title."""

from reader.pages import needs_ocr, page_runs, title_of


def test_only_pages_without_enough_text_of_their_own_get_ocr():
    assert needs_ocr(0, 1.0)  # A scan.
    assert needs_ocr(37, 1.0)  # A certificate: some text over a full-page picture.
    assert not needs_ocr(37, 0.05)  # A short last page with a logo.
    assert not needs_ocr(300, 1.0)  # A scan that already has its text, or a page background.


def test_neighbouring_pages_are_read_together_and_scans_a_few_at_a_time():
    assert page_runs([False] * 30, {}) == [(1, 30, False)]
    assert page_runs([False, True, True, False], {}) == [(1, 1, False), (2, 3, True), (4, 4, False)]
    runs = page_runs([True] * 20, {})
    assert runs == [(1, 8, True), (9, 16, True), (17, 20, True)]
    assert page_runs([], {}) == []
    # Pages 2 and 4 have titles: each starts a new run.
    assert page_runs([True] * 4, {2: "A", 4: "B"}) == [(1, 1, True), (2, 3, True), (4, 4, True)]


def test_a_slides_title_is_its_tallest_typed_line():
    assert (
        title_of([(0.019, "Happens when"), (0.026, "Issues -  Artifacts")]) == "Issues - Artifacts"
    )
    assert title_of([(0.015, "Page 3 of 9")]) is None  # A footer.
    assert title_of([(0.043, "S"), (0.03, "Module")]) is None  # One letter of a spaced-out name.
    assert title_of([]) is None
