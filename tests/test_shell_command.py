import os
import subprocess
import sys

import pytest
from PySide6.QtCore import QObject

from pyde import shell_command
from pyde.main_window import MainWindow

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the command is installed by the macOS app"
)

INSTALLED = "The pyde command is installed in {}"


@pytest.fixture
def script(tmp_path, monkeypatch):
    """Stands in for the launcher script inside Pyde.app."""
    script = tmp_path / "Pyde.app" / "pyde"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n")
    monkeypatch.setattr(shell_command, "launcher", lambda: script)
    return script


@pytest.fixture
def link(tmp_path, monkeypatch):
    """Where the command is installed, in place of /usr/local/bin."""
    link = tmp_path / "local" / "bin" / "pyde"
    monkeypatch.setattr(shell_command, "LINK", link)
    return link


@pytest.fixture
def install(qapp):
    """Install the command, and collect what is reported."""
    reports = []
    parent = QObject()

    def install():
        shell_command.install(parent, reports.append)
        return reports

    yield install
    parent.deleteLater()


def test_pyde_run_from_source_has_no_launcher_to_install():
    assert shell_command.launcher() is None


def test_the_launcher_script_can_be_run():
    assert os.access(shell_command._LAUNCHER, os.X_OK)


@pytest.fixture
def pyde(tmp_path, monkeypatch):
    """Run the launcher script from inside a stand-in Pyde.app, in a folder
    of the test's. Returns what `open` was then run with, as a list of its
    arguments for each time."""
    app = tmp_path / "Pyde.app"
    script = app / "Contents" / "Resources" / "pyde"
    script.parent.mkdir(parents=True)
    script.write_bytes(shell_command._LAUNCHER.read_bytes())
    script.chmod(0o755)
    # A stand-in for `open`, which writes down its arguments, one to a line.
    bin = tmp_path / "bin"
    bin.mkdir()
    log = tmp_path / "opened.log"
    (bin / "open").write_text(
        f'#!/bin/sh\nfor argument; do printf "%s\\n" "$argument"; done >> "{log}"\n'
        f'echo --- >> "{log}"\n'
    )
    (bin / "open").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin}{os.pathsep}{os.environ['PATH']}")
    folder = tmp_path / "work"
    folder.mkdir()

    def pyde(*arguments):
        log.write_text("")
        subprocess.run([script, *arguments], cwd=folder, check=True, timeout=30)
        runs = log.read_text().split("---\n")[:-1]
        # Each began with which app to open.
        assert all(run.startswith(f"-a\n{app.resolve()}\n") for run in runs)
        return [run.splitlines()[2:] for run in runs]

    pyde.folder = folder.resolve()
    return pyde


def address(path):
    """The address the launcher sends a path to Pyde as."""
    return f"pyde://open/{str(path).encode().hex()}"


def test_the_command_alone_opens_pyde(pyde):
    assert pyde() == [[]]


def test_the_command_has_pyde_open_the_folders_and_files_it_is_given(pyde):
    (pyde.folder / "notes.txt").write_text("")

    assert pyde(".", "notes.txt", "/tmp") == [[".", "notes.txt", "/tmp"]]


def test_a_file_with_a_line_after_it_is_sent_as_an_address(pyde):
    (pyde.folder / "notes.txt").write_text("")

    assert pyde("notes.txt:42") == [[address(pyde.folder / "notes.txt:42")]]
    assert pyde("notes.txt:42:7") == [[address(pyde.folder / "notes.txt:42:7")]]
    assert pyde("/tmp/notes.txt:42") == [[address("/tmp/notes.txt:42")]]


def test_an_address_can_carry_any_name_a_file_can_have(pyde):
    name = "my caf\N{LATIN SMALL LETTER E WITH ACUTE} & 100% #1?.txt:3"

    (sent,) = pyde(name)

    assert sent == [address(pyde.folder / name)]
    # Which Pyde reads back as it was.
    encoded = sent[0].removeprefix("pyde://open/")
    assert bytes.fromhex(encoded).decode() == str(pyde.folder / name)


def test_files_with_lines_and_files_without_are_each_sent_their_own_way(pyde):
    assert pyde("a.txt:1", "b.txt", "c.txt:3:2", ".") == [
        [address(pyde.folder / "a.txt:1")],
        [address(pyde.folder / "c.txt:3:2")],
        ["b.txt", "."],
    ]


def test_a_number_is_a_line_only_after_a_colon_and_a_name_that_is_no_file(pyde):
    (pyde.folder / "2024").mkdir()
    (pyde.folder / "odd:7").write_text("")

    assert pyde("2024", "odd:7", "notes.txt:", "notes.txt:x") == [
        ["2024", "odd:7", "notes.txt:", "notes.txt:x"]
    ]


def test_installing_links_the_command_to_the_launcher(script, link, install):
    assert install() == [INSTALLED.format(link.parent)]
    assert link.readlink() == script


def test_a_link_to_another_copy_of_pyde_is_replaced(script, link, install, tmp_path):
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path / "Old.app" / "pyde")

    install()

    assert link.readlink() == script


def test_a_file_that_is_not_a_link_is_left_alone(script, link, install):
    link.parent.mkdir(parents=True)
    link.write_text("someone else's pyde\n")

    assert install() == [
        f"{link} is not Pyde's. Remove it, then install the command again."
    ]
    assert link.read_text() == "someone else's pyde\n"


@pytest.fixture
def lock_folder(link):
    """Make the folder the command goes in one only an administrator can change."""

    def lock_folder():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.parent.chmod(0o555)

    yield lock_folder
    link.parent.chmod(0o755)


@pytest.fixture
def administrator(monkeypatch):
    """Stand in for the command that has macOS ask for a password.

    It exits with the code given. What it was asked to link is collected.
    """
    asked = []

    def administrator(exit_code):
        def command(*paths):
            asked.append(paths)
            return ["/bin/sh", "-c", f"exit {exit_code}"]

        monkeypatch.setattr(shell_command, "_administrator_command", command)
        return asked

    return administrator


@pytest.mark.parametrize(
    ("exit_code", "report"),
    [(0, INSTALLED), (1, "The pyde command was not installed")],
)
def test_a_folder_pyde_may_not_change_is_left_to_an_administrator(
    script, link, install, lock_folder, administrator, wait_until, exit_code, report
):
    asked = administrator(exit_code)
    lock_folder()

    reports = install()
    wait_until(lambda: reports)

    assert asked == [(script, link)]
    assert reports == [report.format(link.parent)]


def test_a_command_already_installed_asks_for_no_password(
    script, link, install, lock_folder, administrator
):
    asked = administrator(0)
    install()
    lock_folder()

    assert install() == [INSTALLED.format(link.parent)] * 2
    assert asked == []


def test_the_command_is_offered_only_by_an_app_with_a_launcher(
    qapp, script, link, tmp_path
):
    window = MainWindow(config_dir=tmp_path / "config")
    window.commands["preferences.installShellCommand"].action.trigger()

    assert link.readlink() == script
    assert window.statusBar().currentMessage() == INSTALLED.format(link.parent)
    window.close()


def test_pyde_run_from_source_does_not_offer_the_command(window):
    assert "preferences.installShellCommand" not in window.commands
