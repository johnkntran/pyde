import os
import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import QProcess

from pyde import file_operations
from pyde.file_operations import create_file, create_folder, rename

# The real one, taken before the stand-in that the tests share replaces it.
really_move_to_trash = file_operations.move_to_trash


def test_a_new_file_is_empty_and_goes_in_the_folder(tmp_path):
    path = create_file(tmp_path, "notes.txt")

    assert path == tmp_path / "notes.txt"
    assert path.read_text() == ""


def test_a_new_file_can_be_named_with_folders_to_put_it_in(tmp_path):
    (tmp_path / "tests").mkdir()

    path = create_file(tmp_path, "tests/unit/test_app.py")

    assert path == tmp_path / "tests" / "unit" / "test_app.py"
    assert path.is_file()


def test_a_new_file_does_not_replace_one_that_has_the_name(tmp_path):
    (tmp_path / "notes.txt").write_text("kept")

    with pytest.raises(FileExistsError) as error:
        create_file(tmp_path, "notes.txt")

    assert error.value.strerror == "File exists"
    assert (tmp_path / "notes.txt").read_text() == "kept"


def test_a_new_folder_goes_in_the_folder_with_any_folders_on_the_way(tmp_path):
    assert create_folder(tmp_path, "docs") == tmp_path / "docs"
    assert create_folder(tmp_path, "src/pyde") == tmp_path / "src" / "pyde"

    assert (tmp_path / "docs").is_dir()
    assert (tmp_path / "src" / "pyde").is_dir()


@pytest.mark.parametrize("taken", ["a file", "a folder"])
def test_a_new_folder_does_not_take_a_name_that_is_in_use(tmp_path, taken):
    if taken == "a file":
        (tmp_path / "docs").write_text("kept")
    else:
        (tmp_path / "docs").mkdir()

    with pytest.raises(FileExistsError):
        create_folder(tmp_path, "docs")


def test_renaming_a_file_leaves_it_in_its_folder(tmp_path):
    (tmp_path / "src").mkdir()
    old = tmp_path / "src" / "old.py"
    old.write_text("code")

    new = rename(old, "new.py")

    assert new == tmp_path / "src" / "new.py"
    assert new.read_text() == "code"
    assert not old.exists()


def test_renaming_a_folder_takes_what_is_in_it_along(tmp_path):
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "notes.txt").write_text("text")

    new = rename(tmp_path / "old", "new")

    assert (new / "notes.txt").read_text() == "text"
    assert not (tmp_path / "old").exists()


def test_renaming_does_not_replace_what_has_the_name_already(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")

    with pytest.raises(FileExistsError) as error:
        rename(tmp_path / "a.txt", "b.txt")

    assert error.value.strerror == "File exists"
    assert (tmp_path / "a.txt").read_text() == "a"
    assert (tmp_path / "b.txt").read_text() == "b"


def test_renaming_can_change_only_the_capitals_in_a_name(tmp_path):
    (tmp_path / "readme.md").write_text("text")

    # On a disk that ignores capitals, README.md is there already: it is
    # readme.md itself.
    rename(tmp_path / "readme.md", "README.md")

    assert os.listdir(tmp_path) == ["README.md"]
    assert (tmp_path / "README.md").read_text() == "text"


@pytest.mark.parametrize("name", ["", ".", "docs/notes.txt"])
def test_a_file_cannot_be_renamed_to_what_is_not_a_name(tmp_path, name):
    (tmp_path / "notes.txt").write_text("kept")

    with pytest.raises(ValueError):
        rename(tmp_path / "notes.txt", name)

    assert (tmp_path / "notes.txt").read_text() == "kept"


@pytest.mark.parametrize(
    ("platform", "program", "arguments"),
    [
        ("darwin", "open", ["-R", "{path}"]),
        ("win32", "explorer", ["/select,", "{path}"]),
    ],
)
def test_revealing_asks_the_systems_file_manager_to_select_the_file(
    tmp_path, monkeypatch, platform, program, arguments
):
    started = []
    monkeypatch.setattr("sys.platform", platform)
    monkeypatch.setattr(
        QProcess, "startDetached", lambda *command: started.append(command)
    )

    file_operations.reveal(tmp_path / "notes.txt")

    path = str(tmp_path / "notes.txt")
    expected = [argument.format(path=path) for argument in arguments]
    assert started == [(program, expected)]


# The Trash is the user's own, so it is only where nobody keeps anything, on
# GitHub's machines, that the tests move things into it.
@pytest.mark.skipif("CI" not in os.environ, reason="would use the real Trash")
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_moving_to_the_trash_takes_a_file_or_a_full_folder_away(tmp_path, kind):
    path = tmp_path / f"pyde-test-{uuid.uuid4().hex[:8]}"
    if kind == "file":
        path.write_text("text")
    else:
        (path / "inner").mkdir(parents=True)
        (path / "inner" / "notes.txt").write_text("text")

    assert really_move_to_trash(path)

    assert not path.exists()


def test_moving_what_is_not_there_to_the_trash_does_not_work(tmp_path):
    assert not really_move_to_trash(tmp_path / "never-was.txt")


def test_the_tests_keep_out_of_the_real_trash(tmp_path, trash):
    (tmp_path / "notes.txt").write_text("text")

    assert file_operations.move_to_trash(tmp_path / "notes.txt")

    assert (trash / "notes.txt").read_text() == "text"
    assert trash.is_relative_to(tmp_path)
    assert not Path(tmp_path / "notes.txt").exists()
