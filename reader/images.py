"""A picture file (PNG or JPEG): one picture block, the whole image."""

import io

from PIL import Image

from reader.contract import Block
from reader.pictures import ocr_text, png_base64


def read_image(file_name: str, data: bytes) -> list[Block]:
    image = Image.open(io.BytesIO(data))
    image.load()
    return [
        Block(
            kind="picture",
            headings=[file_name],
            text=ocr_text(image),
            origin="the whole image",
            image_png_base64=png_base64(image),
        )
    ]
