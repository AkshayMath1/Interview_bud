"""Plain .txt files, read by our own code: Docling read code in them as lists or crashed.

A text file is either code (kept whole, as one code block) or prose (split into paragraphs
later, like any text). Telling them apart needs no model: code has lines that prose almost
never has.
"""

import re

from reader.contract import Block

# Lines that start code in common languages. A line of prose rarely starts with these.
CODE_LINE = re.compile(
    r"^\s*("
    r"#include\b|#define\b|#!/"  # C, C++, shell
    r"|import\s+[\w.]+|from\s+[\w.]+\s+import\b"  # Python
    r"|def\s+\w+\s*\(|class\s+\w+|async\s+def\b|if\s+__name__\s*=="
    r"|(int|void|char|float|double|long|bool|auto|static)\s+\**\w+\s*\("  # C-like functions
    r"|(public|private|protected)\s+[\w<>\[\]]+"  # Java, C#
    r"|function\s+\w+\s*\(|const\s+\w+\s*=|let\s+\w+\s*=|export\s+"  # JavaScript
    r"|package\s+\w+|func\s+\w+\s*\(|fn\s+\w+\s*\(|using\s+namespace\b"  # Go, Rust, C++
    r"|struct\s+\w+|typedef\b|return\b"
    r")"
)
# Or lines that end like code statements and blocks do.
CODE_END = re.compile(r"[;{}]\s*$|\)\s*:\s*$")

# Two code-start lines, or one in five lines ending like code: "int main(" plus a page of
# statements is code; an essay that mentions "import" once is not. Checked on the three
# test files (Python, C, C++) and on prose files, in tests/unit/test_reader_text.py.
MIN_CODE_LINES = 2
MIN_CODE_END_SHARE = 0.2


def decode(data: bytes) -> str:
    """UTF-8 (with or without a byte-order mark), else Windows' own encoding, which can
    decode any byte. Line endings become \n: one of the test files had Windows' \r\n."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def looks_like_code(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    starts = sum(1 for line in lines if CODE_LINE.match(line))
    ends = sum(1 for line in lines if CODE_END.search(line))
    return starts >= MIN_CODE_LINES or ends / len(lines) >= MIN_CODE_END_SHARE


def language_of(text: str) -> str:
    """A rough name for the code's language, for the heading: the search finds "C++" then."""
    if re.search(r"^\s*#include\s*<(iostream|vector|string|map|queue)>", text, re.M) or (
        "std::" in text
    ):
        return "C++"
    if re.search(r"^\s*#include\b", text, re.M):
        return "C"
    if re.search(r"^\s*(def |import |from \w+ import )", text, re.M):
        return "Python"
    if re.search(r"^\s*(function |const |let )", text, re.M):
        return "JavaScript"
    return "code"


def read_text_file(file_name: str, data: bytes) -> list[Block]:
    text = decode(data).strip()
    if not text:
        return []
    if looks_like_code(text):
        return [Block(kind="code", headings=[f"{file_name} ({language_of(text)})"], text=text)]
    return [Block(kind="text", headings=[file_name], text=text)]
