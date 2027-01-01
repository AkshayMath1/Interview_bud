"""The describer: looks at one picture from a document and writes what it shows, so the
picture can be searched and planned from like text.

It is a model that can see (a vision model). It gets the picture plus what code already
knows: the heading it sits under, its caption, and the exact words in it (an SVG's own
labels, or what OCR read). On the test pictures, descriptions made from the picture alone
misread a company's name and missed what a chart's arrows meant: the exact words are there
for the spelling, and the heading for what the picture is about.
"""

import base64

from strands import Agent
from strands.models import Model

from core.agents import TRIES, data_block, load_prompt, unwrap, worth_another_try
from reader.contract import Block

PROMPT_VERSION = "describer_v1"

# OCR's or the labels' words, up to this many characters: enough for a diagram's labels,
# and a page of OCR'd small print doesn't crowd out the picture.
MAX_WORDS_TEXT = 1500


class DescriberFailed(Exception):
    """No description, after every try."""


def describe_request(picture: Block) -> str:
    known = [f"Under the heading: {' > '.join(picture.headings) or 'none'}"]
    if picture.caption:
        known.append(f"Caption: {picture.caption}")
    if picture.picture_class:
        known.append(f"Kind of picture (a classifier's guess): {picture.picture_class}")
    words = "\n".join(picture.labels) if picture.labels else picture.text
    if words.strip():
        source = "The diagram's own labels" if picture.labels else "Words OCR read in it"
        known.append(f"{source}, exactly as written:\n{words[:MAX_WORDS_TEXT]}")
    return data_block("picture_context", "\n".join(known)) + "\nDescribe the picture."


def describe_picture(model: Model, picture: Block) -> str:
    png = picture.image_png_base64
    if not png:
        raise ValueError("the block has no picture")
    content = [
        {"text": describe_request(picture)},
        {"image": {"format": "png", "source": {"bytes": base64.b64decode(png)}}},
    ]
    for attempt in range(1, TRIES + 1):
        agent = Agent(
            name="describer",
            model=model,
            system_prompt=load_prompt(PROMPT_VERSION),
            callback_handler=None,
            trace_attributes={"prompt.version": PROMPT_VERSION, "attempt": attempt},
        )
        try:
            description = str(agent(content)).strip()
            if description:
                return description
            failure: Exception = DescriberFailed("an empty description")
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
    raise DescriberFailed(f"no description after {TRIES} tries: {failure}") from failure
