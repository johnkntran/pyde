import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from pygments.util import ClassNotFound
from PySide6.QtCore import QUrl
from PySide6.QtGui import QFileOpenEvent
from PySide6.QtWidgets import QApplication

import pyde.app


def run_pyde(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyde", *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_version_flag_prints_the_project_version():
    result = run_pyde("--version")

    assert result.returncode == 0
    assert result.stdout.strip() == f"pyde {version('pyde')}"


def test_smoke_test_loads_the_web_view_and_exits_cleanly():
    result = run_pyde("--smoke-test")

    assert result.returncode == 0, result.stderr


def test_the_app_starts_with_a_folder_or_a_file_to_open(tmp_path):
    file = tmp_path / "notes.txt"
    file.write_text("hello\n")

    for path in (tmp_path, file):
        result = run_pyde("--smoke-test", str(path))

        assert result.returncode == 0, result.stderr


def test_what_macos_asks_pyde_to_open_is_passed_on(qapp, tmp_path):
    asked = []
    qapp.open_requested.connect(asked.append)

    for path in (tmp_path, tmp_path / "notes.txt"):
        QApplication.sendEvent(qapp, QFileOpenEvent(QUrl.fromLocalFile(path)))

    assert asked == [tmp_path, tmp_path / "notes.txt"]
    qapp.open_requested.disconnect(asked.append)


def test_a_file_with_a_line_comes_from_the_pyde_command_as_an_address(qapp):
    asked = []
    qapp.open_requested.connect(asked.append)
    place = "/Users/me/my project/caf\N{LATIN SMALL LETTER E WITH ACUTE}.py:42:7"

    url = QUrl(f"pyde://open/{place.encode().hex()}")
    QApplication.sendEvent(qapp, QFileOpenEvent(url))

    assert asked == [Path(place)]
    qapp.open_requested.disconnect(asked.append)


def test_an_address_that_makes_no_sense_is_passed_over(qapp):
    asked = []
    qapp.open_requested.connect(asked.append)

    for address in ("pyde://open/not-hex", "pyde://open/ff", "pyde://open/"):
        QApplication.sendEvent(qapp, QFileOpenEvent(QUrl(address)))

    assert asked == []
    qapp.open_requested.disconnect(asked.append)


def test_the_app_starts_with_a_file_and_a_line_to_open_it_at(tmp_path):
    file = tmp_path / "notes.txt"
    file.write_text("one\ntwo\nthree\n")

    result = run_pyde("--smoke-test", f"{file}:2")

    assert result.returncode == 0, result.stderr


def test_the_smoke_test_finds_nothing_missing_from_a_complete_install():
    assert pyde.app._highlighting_problems() == []


def test_the_smoke_test_reports_lexers_and_styles_left_out_of_a_build(monkeypatch):
    def lexer_for(name):
        if name == "a.py":
            raise ImportError("No module named 'pygments.lexers.python'")
        return None if name == "a.md" else object()

    def get_style_by_name(name):
        raise ClassNotFound(name)

    monkeypatch.setattr(pyde.app, "lexer_for", lexer_for)
    monkeypatch.setattr(pyde.app, "get_style_by_name", get_style_by_name)

    assert pyde.app._highlighting_problems() == [
        "no syntax highlighting for a.py",
        "no syntax highlighting for a.md",
        "the default color style is missing",
        "the github-dark color style is missing",
    ]
