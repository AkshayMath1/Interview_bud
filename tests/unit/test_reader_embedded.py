"""Pictures inside Markdown files and charts inside Word files."""

import base64
import io
import zipfile

from reader.embedded import take_markdown_pictures, word_charts

URI = "data:image/png;base64," + base64.b64encode(b"png").decode()


def test_an_embedded_picture_is_swapped_for_its_place():
    text, pictures, missing = take_markdown_pictures(f"# A\n\n![A chart]({URI})\n\nAfter")
    assert text == "# A\n\nA chart\n\nREADERPICTUREPLACE0X\n\nAfter"
    assert [(p.data, p.alt) for p in pictures] == [(b"png", "A chart")]
    assert missing == 0


def test_a_picture_in_a_table_does_not_cut_the_table():
    table = f'| a | b |\n|---|---|\n| ![x]({URI} "t") | 1 |\n| <img alt="y" src="{URI}"> | 2 |'
    text, pictures, _ = take_markdown_pictures(table)
    assert text.startswith("| a | b |\n|---|---|\n| x | 1 |\n| y | 2 |\n\nREADERPICTURE")
    assert [p.alt for p in pictures] == ["x", "y"]


def test_linked_and_broken_pictures_are_counted_and_code_is_left_alone():
    code = f"```\n![a]({URI})\n```\n`![b](c.png)`"
    text, pictures, missing = take_markdown_pictures(
        f"{code}\n![linked](https://example.com/a.png)\n![bad](data:image/png;base64,%%)"
    )
    assert text == f"{code}\nlinked\nbad"
    assert (pictures, missing) == ([], 2)


def test_a_word_chart_is_read_from_its_own_numbers():
    c = 'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

    def points(*values):
        return "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in values)

    chart = (
        f'<c:chartSpace {c} xmlns:a="a"><c:chart><c:title><a:t>Energy</a:t></c:title><c:barChart>'
        f"<c:ser><c:tx>{points((0, 'Made'))}</c:tx><c:cat>{points((0, 'Jan'), (1, 'Feb'))}</c:cat>"
        f"<c:val>{points((0, 412), (1, 455))}</c:val></c:ser>"
        f"<c:ser><c:tx>{points((0, 'Used'))}</c:tx><c:val>{points((1, 7))}</c:val></c:ser>"
        "</c:barChart></c:chart></c:chartSpace>"
    )
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as docx:
        docx.writestr(
            "word/document.xml", f'<d {c} {r}><c:chart r:id="r1"/><c:chart r:id="no"/></d>'
        )
        docx.writestr(
            "word/_rels/document.xml.rels", '<R><L Id="r1" Target="charts/chart1.xml"/></R>'
        )
        docx.writestr("word/charts/chart1.xml", chart)
    first, second = word_charts(file.getvalue())
    assert (first.title, first.kind) == ("Energy", "bar chart")
    assert first.table == "|  | Made | Used |\n|---|---|---|\n| Jan | 412 |  |\n| Feb | 455 | 7 |"
    assert second is None
