"""The reader's own .txt reader: code is kept whole, prose is text (reader/text_files.py)."""

from reader.text_files import decode, language_of, looks_like_code, read_text_file

PYTHON = """import json
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_text())


class Expense:
    pass
"""

C = """#include <stdio.h>
#include <string.h>

struct Student {
    int id;
    char name[50];
};

int main(void) {
    printf("hello\\n");
    return 0;
}
"""

CPP = """#include <iostream>
#include <queue>

int bfs(int start) {
    std::queue<int> todo;
    todo.push(start);
    return 0;
}
"""

PROSE = """Notes from the caching talk

Import costs went up last year, so the team looked at caching. A class of problems
appears when keys expire together.

Return to this after the next meeting.
"""


def test_code_in_three_languages_is_recognised_and_named():
    assert looks_like_code(PYTHON) and language_of(PYTHON) == "Python"
    assert looks_like_code(C) and language_of(C) == "C"
    assert looks_like_code(CPP) and language_of(CPP) == "C++"


def test_prose_that_mentions_code_words_is_text():
    assert not looks_like_code(PROSE)


def test_a_code_file_is_one_whole_code_block():
    blocks = read_text_file("maze_solver_cpp.txt", CPP.encode())

    assert len(blocks) == 1
    assert blocks[0].kind == "code" and blocks[0].text == CPP.strip()
    assert blocks[0].headings == ["maze_solver_cpp.txt (C++)"]


def test_windows_line_endings_and_a_byte_order_mark_are_handled():
    text = decode(b"\xef\xbb\xbfline one\r\nline two\r\n")
    assert text == "line one\nline two\n"


def test_a_file_that_isnt_utf8_still_decodes():
    assert decode("café".encode("cp1252")) == "café"


def test_an_empty_file_gives_no_blocks():
    assert read_text_file("empty.txt", b"  \n ") == []
