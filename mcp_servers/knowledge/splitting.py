"""Splits one docs page into chunks: one per section, cut at headings, small enough to embed.

A chunk keeps the path of headings above it ("asyncio > Coroutines and Tasks > Running an
asyncio Program"), and that path is part of the text that gets embedded: a section's body
often never names its subject, and the heading does.

Pages come as Markdown (FastAPI, Kubernetes, transformers) or reStructuredText (Python,
scikit-learn, Zephyr, Yosys). Markup that only steers the site builder is removed; code
blocks are kept, because questions are often about an API's exact name.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

# --- Shapes ---


@dataclass(frozen=True)
class Section:
    headings: tuple[str, ...]  # From the page title down to this section's own heading.
    body: str

    @property
    def heading(self) -> str:
        return " > ".join(self.headings)


@dataclass(frozen=True)
class Chunk:
    heading: str
    text: str  # The heading line, then the body: what is embedded and searched.
    position: int  # 0 for the page's first chunk.


# --- Markdown ---

FENCE = re.compile(r"^\s*(```|~~~)")
MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
FRONT_TITLE = re.compile(r"^title:\s*[\"']?(.+?)[\"']?\s*$", re.MULTILINE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
SHORTCODE = re.compile(r"\{\{[<%].*?[%>]\}\}", re.DOTALL)  # Hugo: {{< note >}}, {{% /tab %}}
HTML_TAG = re.compile(r"</?[A-Za-z][^>\n]*>")  # <Tip>, <hfoptions id="...">, <br/>
MD_HEADING_ANCHOR = re.compile(r"\s*\{\s*#[\w-]+\s*\}\s*$")  # "Path Parameters { #path-params }"


def markdown_sections(text: str) -> list[Section]:
    title = None
    front = FRONT_MATTER.match(text)
    if front:
        found = FRONT_TITLE.search(front.group(1))
        title = found.group(1) if found else None
        text = text[front.end() :]
    text = SHORTCODE.sub("", HTML_COMMENT.sub("", text))

    stack: list[tuple[int, str]] = [(0, title)] if title else []
    sections: list[Section] = []
    body: list[str] = []
    in_code = False

    def close() -> None:
        sections.append(Section(tuple(h for _, h in stack), "\n".join(body)))
        body.clear()

    for line in text.splitlines():
        if FENCE.match(line):
            in_code = not in_code
            body.append(line)
            continue
        heading = None if in_code else MD_HEADING.match(line)
        if heading:
            close()
            level = len(heading.group(1))
            name = MD_HEADING_ANCHOR.sub("", heading.group(2)).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, name))
            continue
        if not in_code:
            if line.lstrip().startswith(("{*", "///")):  # FastAPI: file includes, admonitions.
                continue
            line = HTML_TAG.sub("", line)
        body.append(line)
    close()
    return _non_empty(sections)


# --- reStructuredText ---

ADORNMENT = re.compile(r"^([=\-~^\"'`#*+<>_:.])\1{2,}\s*$")
DIRECTIVE = re.compile(r"^(\s*)\.\.\s+([\w:-]+)::\s*(.*)$")
TARGET_OR_COMMENT = re.compile(r"^\s*\.\.(\s+_[^:]*:.*|\s*$|\s+\|.*|\s+[^:]*$)")
ROLE = re.compile(r":[\w:+-]+:`([^`]*)`")
TARGET_TEXT = re.compile(r"^(.*?)\s*<[^>]+>$")  # :ref:`Running <asyncio-run>` -> Running
# Directives whose own line is only markup. Others (function, class, method...) name an API,
# so their arguments stay as text: "create_task(coro, *, name=None)".
MARKUP_ONLY = {
    "toctree",
    "index",
    "currentmodule",
    "module",
    "highlight",
    "contents",
    "only",
    "include",
    "literalinclude",
    "image",
    "figure",
    "raw",
    "rubric",
    "seealso",
    "testsetup",
    "testcleanup",
    "doxygengroup",
    "doxygenfunction",
    "doxygenstruct",
    "doxygentypedef",
    "doxygenenum",
    "plot",
    "minigallery",
    "autosummary",
    "dropdown",
    "tab-set",
    "tab-item",
}
OPTION = re.compile(r"^\s+:[\w-]+:(\s.*)?$")  # A directive's ":maxdepth: 2" lines.


def rst_sections(text: str) -> list[Section]:
    lines = text.splitlines()
    levels: list[str] = []  # The adornment of each heading level, in the order first seen.
    stack: list[tuple[int, str]] = []
    sections: list[Section] = []
    body: list[str] = []

    def close() -> None:
        sections.append(Section(tuple(h for _, h in stack), "\n".join(body)))
        body.clear()

    i = 0
    while i < len(lines):
        found = _rst_heading(lines, i)
        if found:
            title, style, used = found
            close()
            if style not in levels:
                levels.append(style)
            level = levels.index(style)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, _rst_inline(title.strip())))
            i += used
            continue
        line = _rst_line(lines[i])
        if line is not None:
            body.append(line)
        i += 1
    close()
    return _non_empty(sections)


def _rst_heading(lines: list[str], i: int) -> tuple[str, str, int] | None:
    """(title, adornment style, lines used) if a heading starts at line i."""
    line = lines[i]
    nxt = lines[i + 1] if i + 1 < len(lines) else ""
    after = lines[i + 2] if i + 2 < len(lines) else ""
    over = ADORNMENT.match(line)
    if over and nxt.strip() and ADORNMENT.match(after) and after.strip()[0] == line.strip()[0]:
        return nxt, "over" + line.strip()[0], 3  # Overline, title, underline.
    under = ADORNMENT.match(nxt)
    if (
        line.strip()
        and not line.startswith((" ", "\t"))
        and not ADORNMENT.match(line)
        and under
        and len(nxt.rstrip()) >= len(line.rstrip())
    ):
        return line, nxt.strip()[0], 2
    return None


def _rst_line(line: str) -> str | None:
    """The line as plain text, or None if it is only markup."""
    directive = DIRECTIVE.match(line)
    if directive:
        indent, name, argument = directive.groups()
        name = name.split(":")[-1]  # "py:function" -> "function"
        if name in MARKUP_ONLY:
            return None
        if name in {"note", "warning", "important", "tip", "caution", "attention"}:
            return f"{indent}{name.capitalize()}: {_rst_inline(argument)}".rstrip()
        if name in {"code-block", "code", "sourcecode"}:
            return ""
        return f"{indent}{_rst_inline(argument)}".rstrip()
    if TARGET_OR_COMMENT.match(line) or OPTION.match(line):
        return None
    return _rst_inline(line)


def _rst_inline(text: str) -> str:
    def role(match: re.Match) -> str:
        inner = match.group(1).lstrip("~!")
        target = TARGET_TEXT.match(inner)
        return target.group(1) if target else inner

    text = ROLE.sub(role, text)
    return text.replace("``", "").replace("**", "")


# --- Shared ---


def _non_empty(sections: list[Section]) -> list[Section]:
    """Sections with some text; a heading followed straight by another heading has none."""
    return [
        Section(s.headings, s.body.strip("\n")) for s in sections if s.body.strip() and s.headings
    ]


def sections_of(path: str, text: str) -> list[Section]:
    """The page's sections, by its file type."""
    text = text.replace("\r\n", "\n")
    if path.endswith(".md"):
        return markdown_sections(text)
    if path.endswith(".rst"):
        return rst_sections(text)
    raise ValueError(f"no splitter for {path}")


def chunks_of(
    sections: list[Section], count_tokens: Callable[[str], int], max_tokens: int
) -> list[Chunk]:
    """One chunk per section; a section over max_tokens is cut between paragraphs.

    count_tokens is the embedding model's own tokenizer, so "fits" means fits that model.
    Its counts add up: the tokens of "a\n\nb" are those of a plus those of b, as for any
    tokenizer that splits at spaces first (bge's WordPiece does).
    """
    chunks: list[Chunk] = []
    for section in sections:
        for piece in _pieces(section, count_tokens, max_tokens):
            chunks.append(Chunk(section.heading, piece, len(chunks)))
    return chunks


def _pieces(section: Section, count: Callable[[str], int], limit: int) -> Iterator[str]:
    head = section.heading + "\n"
    whole = head + section.body
    if count(whole) <= limit:
        yield whole
        return
    room = limit - count(head)
    current: list[str] = []
    size = 0
    for part in cut_to_fit(section.body, count, room):
        part_size = count(part)
        if current and size + part_size > room:
            yield head + "\n\n".join(current)
            current, size = [], 0
        current.append(part)
        size += part_size
    if current:
        yield head + "\n\n".join(current)


def cut_to_fit(body: str, count: Callable[[str], int], room: int) -> Iterator[str]:
    """Paragraphs; a paragraph still too long is cut by lines, then by words."""
    for paragraph in re.split(r"\n\s*\n", body):
        if not paragraph.strip():
            continue
        if count(paragraph) <= room:
            yield paragraph
            continue
        for line in paragraph.splitlines():
            if count(line) <= room:
                yield line
                continue
            words: list[str] = []
            size = 0
            for word in line.split():
                word_size = count(word)
                if words and size + word_size > room:
                    yield " ".join(words)
                    words, size = [], 0
                words.append(word)
                size += word_size
            if words:
                yield " ".join(words)
