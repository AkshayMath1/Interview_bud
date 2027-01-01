"""Cutting a document's tables into parts: rows, headers and padding. Words stand for tokens."""

from mcp_servers.knowledge.uploads import table_pieces


def words(text: str) -> int:
    return len(text.split())


def test_a_wide_tables_dashes_do_not_crowd_out_its_rows():
    def dashes_and_words(text: str) -> int:  # As bge-small counts: every dash is a token.
        return text.count("-") + len(text.replace("-", " ").split())

    cell = "learnable " * 20
    table = f"| {'Key point':<600} |\n|{'-' * 602}|\n| {cell:<600} |"
    pieces = table_pieces("Notes", table, dashes_and_words, limit=50)
    assert pieces == [f"Notes\n| Key point |\n|---|\n| {cell}|"]


def test_a_row_longer_than_the_limit_is_cut_and_keeps_its_header():
    table = "| name |\n|---|\n| short |\n| " + "word " * 60 + "|\n| last |"
    pieces = table_pieces("Notes", table, words, limit=30)
    assert all(words(p) <= 30 for p in pieces)
    assert all(p.startswith("Notes\n| name |\n|---|\n") for p in pieces)
    assert "".join(pieces).count("word") == 60
    assert "short" in pieces[0] and "last" in pieces[-1]
