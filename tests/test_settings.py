import pytest
from pygments.styles import get_all_styles
from PySide6.QtTest import QTest

from pyde import editor, highlighter, jsonc
from pyde.settings import Settings
from pyde.watched_file import SETTLE_MS


class Harness:
    """Settings that read a temporary file, and the messages they have sent."""

    def __init__(self, folder):
        self.path = folder / "settings.json"
        self.settings = Settings(self.path)
        self.messages = []
        self.settings.message.connect(self.messages.append)

    def load(self, text):
        self.path.write_text(text)
        self.settings.load()

    @property
    def styles(self):
        return highlighter.styles.light, highlighter.styles.dark

    @property
    def word_wrap(self):
        return editor.word_wrap.enabled

    @property
    def code_folding(self):
        return editor.code_folding.extensions


@pytest.fixture
def harness(qapp, tmp_path):
    return Harness(tmp_path)


def test_without_a_file_the_styles_are_the_ones_pyde_ships_with(harness):
    harness.settings.load()

    assert harness.styles == ("default", "github-dark")
    assert not harness.word_wrap
    assert harness.code_folding == (".json", ".jsonl", ".jsonc")
    assert harness.messages == []


def test_the_theme_names_a_style_for_each_mode(harness):
    harness.load('{"theme": {"light": "xcode", "dark": "monokai"}}')

    assert harness.styles == ("xcode", "monokai")
    assert harness.messages == []


def test_a_mode_left_out_keeps_its_usual_style(harness):
    harness.load('{"theme": {"dark": "dracula"}}')

    assert harness.styles == ("default", "dracula")
    assert harness.messages == []


def test_the_file_may_contain_comments_and_trailing_commas(harness):
    harness.load('// mine\n{\n  "theme": { "dark": "nord", }, // cooler\n}\n')

    assert harness.styles == ("default", "nord")
    assert harness.messages == []


def test_an_unknown_style_is_reported_and_the_rest_still_applies(harness):
    harness.load('{"theme": {"light": "no-such-style", "dark": "monokai"}}')

    assert harness.styles == ("default", "monokai")
    assert harness.messages == [
        "settings.json: unknown style 'no-such-style' for light mode"
    ]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ('{"theme": {"light": 5}}', "unknown style 5 for light mode"),
        ('{"theme": {"dim": "monokai"}}', "unknown theme mode 'dim'"),
        ('{"theme": "monokai"}', '"theme" must be an object'),
        ('{"word_wrap": "on"}', '"word_wrap" must be true or false'),
        ('{"word_wrap": 1}', '"word_wrap" must be true or false'),
        ('{"code_folding": ".py"}', '"code_folding" must be a list of file ext'),
        ('{"code_folding": ["py"]}', '"code_folding" must be a list of file ext'),
        ('{"code_folding": [".py", 5]}', '"code_folding" must be a list of file ext'),
        ('{"code_folding": true}', '"code_folding" must be a list of file ext'),
        ('{"font": "Menlo"}', "unknown setting 'font'"),
    ],
)
def test_other_mistakes_are_reported_and_change_nothing(harness, text, problem):
    harness.load(text)

    assert harness.styles == ("default", "github-dark")
    assert not harness.word_wrap
    assert harness.code_folding == (".json", ".jsonl", ".jsonc")
    assert len(harness.messages) == 1
    assert problem in harness.messages[0]


@pytest.mark.parametrize("broken", ['{"theme": ', '["monokai"]'])
def test_an_unreadable_file_is_reported_and_current_settings_are_kept(harness, broken):
    harness.load('{"theme": {"dark": "monokai"}}')

    harness.load(broken)

    assert harness.styles == ("default", "monokai")
    assert len(harness.messages) == 1
    assert harness.messages[0].startswith("settings.json: ")


def test_removing_the_theme_restores_the_usual_styles(harness):
    harness.load('{"theme": {"light": "xcode", "dark": "monokai"}}')

    harness.load("{}")

    assert harness.styles == ("default", "github-dark")


def test_word_wrap_is_on_only_while_the_file_says_so(harness):
    harness.load('{"word_wrap": true}')
    assert harness.word_wrap
    assert harness.messages == []

    harness.load('{"word_wrap": false}')
    assert not harness.word_wrap

    harness.load('{"word_wrap": true}')
    harness.load("{}")
    assert not harness.word_wrap


def test_code_folding_lists_the_kinds_of_file_whose_lines_fold(harness):
    harness.load('{"code_folding": [".py", ".YAML", ".d.ts"]}')
    assert harness.code_folding == (".py", ".yaml", ".d.ts")
    assert harness.messages == []

    # With none listed, no file's lines fold.
    harness.load('{"code_folding": []}')
    assert harness.code_folding == ()
    assert harness.messages == []

    harness.load("{}")
    assert harness.code_folding == (".json", ".jsonl", ".jsonc")


def test_toggling_word_wrap_writes_it_into_the_file_and_applies_it(harness):
    harness.load('// mine\n{\n  "theme": { "dark": "nord" }, // cooler\n}\n')

    harness.settings.toggle_word_wrap()

    assert harness.word_wrap
    assert harness.path.read_text() == (
        '// mine\n{\n  "theme": { "dark": "nord" }, // cooler\n'
        '  "word_wrap": true,\n}\n'
    )
    assert harness.styles == ("default", "nord")
    assert harness.messages == ["Word wrap on"]

    harness.settings.toggle_word_wrap()

    assert not harness.word_wrap
    assert '\n  "word_wrap": false,\n' in harness.path.read_text()
    assert harness.messages == ["Word wrap on", "Word wrap off"]
    # Its own change to the file is not then taken for one to reload.
    QTest.qWait(5 * SETTLE_MS)
    assert harness.messages == ["Word wrap on", "Word wrap off"]


def test_toggling_word_wrap_without_a_file_creates_one(qapp, tmp_path):
    harness = Harness(tmp_path / "not-created-yet")

    harness.settings.toggle_word_wrap()

    text = harness.path.read_text()
    assert harness.word_wrap
    assert jsonc.loads(text) == {"word_wrap": True}
    # It goes below what the new file says about the setting.
    assert text.endswith('  // "word_wrap": false,\n  "word_wrap": true\n}\n')
    assert harness.messages == ["Word wrap on"]


def test_toggling_word_wrap_replaces_a_value_that_was_a_mistake(harness):
    harness.load('{"word_wrap": "yes"}')
    harness.messages.clear()

    harness.settings.toggle_word_wrap()

    assert harness.word_wrap
    assert harness.path.read_text() == '{"word_wrap": true}'
    assert harness.messages == ["Word wrap on"]


def test_toggling_word_wrap_leaves_an_unreadable_file_alone(harness):
    harness.load('{"theme": ')
    harness.messages.clear()

    harness.settings.toggle_word_wrap()

    assert not harness.word_wrap
    assert harness.path.read_text() == '{"theme": '
    assert len(harness.messages) == 1
    assert harness.messages[0].startswith("settings.json: ")


def test_saving_the_file_reapplies_it(harness, wait_until):
    harness.load('{"theme": {"dark": "monokai"}}')

    harness.path.write_text('{"theme": {"dark": "dracula"}}')

    wait_until(lambda: harness.styles == ("default", "dracula"))
    assert harness.messages == ["Settings reloaded"]


def test_ensure_user_file_creates_a_template_that_changes_nothing(qapp, tmp_path):
    harness = Harness(tmp_path / "not-created-yet")

    path = harness.settings.ensure_user_file()
    text = path.read_text()

    assert jsonc.loads(text) == {}
    assert harness.styles == ("default", "github-dark")
    assert not harness.word_wrap
    assert harness.code_folding == (".json", ".jsonl", ".jsonc")
    assert harness.messages == []
    # It lists every style there is to choose from, each name in one piece.
    lines = [line.removeprefix("  //").strip() for line in text.splitlines()]
    start = lines.index("The styles to choose from:") + 1
    listed = " ".join(lines[start : lines.index("", start)])
    assert listed.split(", ") == sorted(get_all_styles())
    # And it shows each setting itself, ready to uncomment.
    assert '// "theme": { "light": "default", "dark": "github-dark" }' in text
    assert '// "code_folding": [".json", ".jsonl", ".jsonc"],' in text
    assert '// "word_wrap": false' in text
    assert max(len(line) for line in text.splitlines()) <= 80


def test_ensure_user_file_leaves_an_existing_file_alone(harness):
    harness.load('{"theme": {"dark": "monokai"}}')

    path = harness.settings.ensure_user_file()

    assert path.read_text() == '{"theme": {"dark": "monokai"}}'
