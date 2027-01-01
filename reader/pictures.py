"""Which pictures are worth describing, and the words OCR reads in them.

Docling's picture classifier names each picture's kind (icon, logo, photograph, pie_chart,
flow_chart...). On the test brochure's 81 pictures, skipping by that name kept exactly the
3 that carry content (a certificate, a pie chart and a career chart) and dropped the 78
logos, icons and photos: the same split as labelling them by hand (see the step 6b guide).
"""

import io

from PIL import Image

# Kinds with nothing to ask an interview question about. The first three are the ones the
# brochure had; the rest are named by the classifier too and carry no content either, but
# no test file had them.
SKIP_CLASSES = frozenset(
    {"icon", "logo", "photograph", "natural_image", "signature", "stamp", "qr_code", "bar_code"}
)

# A picture without a class (from a format the classifier didn't run on) is kept if it is
# at least this big. Icons are 16 to 64 pixels across; a chart or diagram is hundreds.
MIN_UNCLASSED_SIDE = 150


def top_class(picture) -> tuple[str | None, float | None]:
    """The classifier's best guess and its confidence, if it ran. Docling has kept this in
    two places across versions, so both are read."""
    meta = getattr(picture, "meta", None)
    classification = getattr(meta, "classification", None) if meta else None
    predictions = list(getattr(classification, "predictions", None) or [])
    for annotation in getattr(picture, "annotations", None) or []:
        predictions += list(getattr(annotation, "predicted_classes", None) or [])
    if not predictions:
        return None, None
    best = max(predictions, key=lambda p: p.confidence)
    return best.class_name, float(best.confidence)


def worth_describing(picture_class: str | None, image: Image.Image) -> bool:
    if picture_class is not None:
        return picture_class not in SKIP_CLASSES
    return min(image.size) >= MIN_UNCLASSED_SIDE


_ocr = None


def ocr_text(image: Image.Image) -> str:
    """The words in a picture, line by line, from RapidOCR.

    RapidOCR keeps a line only if it scores it at least 0.5 (its own default, text_score).
    On the brochure's pictures it was more sure than Tesseract and read logo text Tesseract
    missed, so it is the one used.
    """
    global _ocr
    if _ocr is None:
        from rapidocr import RapidOCR

        _ocr = RapidOCR(params={"Global.log_level": "error"})
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    result = _ocr(buffer.getvalue())
    lines = [line.strip() for line in (getattr(result, "txts", None) or []) if line.strip()]
    return "\n".join(lines)


def png_base64(image: Image.Image) -> str:
    import base64

    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")
