"""Folder sync: what to read, delete and keep so the database matches the folders."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from core.uploads import LocalFile, PlanningInputs, picture_text, plan_sync, scan, whole_text
from mcp_servers.knowledge.uploads_contract import StoredUpload
from reader.contract import Block

T0 = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def local(kind: str, name: str, digest: str = "a", minutes: int = 0) -> LocalFile:
    return LocalFile(kind, Path(kind) / name, digest * 64, T0 + timedelta(minutes=minutes))


def stored(kind: str, name: str, digest: str = "a", upload_id: int = 1) -> StoredUpload:
    return StoredUpload(
        id=upload_id,
        kind=kind,
        file_name=name,
        content_hash=digest * 64,
        file_modified_at=T0,
        parts=0,
        loaded_at=T0,
    )


def names(files) -> list[str]:
    return [f.name if isinstance(f, LocalFile) else f.file_name for f in files]


def test_new_files_are_read_and_unchanged_ones_kept():
    plan = plan_sync(
        [local("doc", "a.md"), local("doc", "b.md", "b")],
        [stored("doc", "a.md")],
    )
    assert names(plan.add) == ["b.md"] and names(plan.unchanged) == ["a.md"]
    assert plan.remove == []


def test_a_changed_file_is_read_again():
    plan = plan_sync([local("jd", "job.txt", "b")], [stored("jd", "job.txt", "a")])
    assert names(plan.add) == ["job.txt"] and plan.remove == []


def test_a_file_gone_from_its_folder_is_removed():
    plan = plan_sync([], [stored("doc", "old.md", upload_id=7)])
    assert [u.id for u in plan.remove] == [7]


def test_only_the_newest_resume_counts():
    plan = plan_sync(
        [local("resume", "2024.pdf", "a", 0), local("resume", "2025.pdf", "b", 60)], []
    )
    assert names(plan.add) == ["2025.pdf"]
    assert plan.notes == ["resume/2024.pdf: not used, 2025.pdf is newer."]


def test_a_new_resume_replaces_the_stored_one_instead_of_deleting_first():
    """Saving the new résumé replaces the old in one transaction; deleting it first would
    leave no résumé if the new one then failed to read."""
    plan = plan_sync([local("resume", "new.pdf", "b")], [stored("resume", "old.pdf")])
    assert names(plan.add) == ["new.pdf"] and plan.remove == []


def test_a_renamed_document_is_read_under_its_new_name_and_the_old_one_removed():
    """The content is the same, but the sync matches by folder and name, not by content."""
    plan = plan_sync([local("doc", "new.md")], [stored("doc", "old.md", upload_id=3)])
    assert names(plan.add) == ["new.md"] and [u.id for u in plan.remove] == [3]
    assert plan.unchanged == []


def test_the_same_name_in_different_folders_is_two_files():
    plan = plan_sync([local("doc", "notes.md")], [stored("jd", "notes.md")])
    assert names(plan.add) == ["notes.md"] and names(plan.remove) == ["notes.md"]


def test_scan_skips_hidden_and_unreadable_files(tmp_path):
    (tmp_path / "doc").mkdir()
    (tmp_path / "doc" / "notes.md").write_text("# Notes")
    (tmp_path / "doc" / ".DS_Store").write_text("x")
    (tmp_path / "doc" / "~$draft.docx").write_text("x")  # Word's lock file.
    (tmp_path / "doc" / "slides.key").write_text("x")

    files, notes = scan(tmp_path)

    assert [f.name for f in files] == ["notes.md"] and files[0].kind == "doc"
    assert notes == ["doc/slides.key: can't read .key files."]


def test_a_resume_is_read_whole_with_its_headings():
    blocks = [
        Block(kind="text", headings=["Meera"], text="Backend engineer."),
        Block(kind="text", headings=["Meera", "Experience"], text="Order Service Rewrite."),
        Block(kind="picture", headings=["Meera"], text="", image_png_base64="x"),
    ]
    expected = "Meera\n\nBackend engineer.\n\nExperience\n\nOrder Service Rewrite."
    assert whole_text(blocks) == expected


def test_a_picture_is_stored_as_its_description_and_exact_words():
    block = Block(
        kind="picture",
        headings=["Caching notes"],
        text="",
        origin="diagram 1",
        labels=["App server", "Redis cache"],
        picture_class="diagram",
    )
    assert picture_text(block, "A flow from the app to the cache.") == (
        "Picture (diagram, diagram 1): A flow from the app to the cache.\n"
        "Words in it: App server, Redis cache"
    )


def test_nothing_uploaded_means_nothing_for_the_planner():
    empty = PlanningInputs()
    assert empty.resume is None and empty.job is None and empty.parts == []
