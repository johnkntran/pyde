import pytest

from pyde.comments import comment_marks


@pytest.mark.parametrize(
    ("name", "marks"),
    [
        ("app.py", ("#", "")),
        ("build.sh", ("#", "")),
        ("compose.yml", ("#", "")),
        ("pyproject.toml", ("#", "")),
        ("Dockerfile", ("#", "")),
        ("Makefile", ("#", "")),
        ("setup.cfg", ("#", "")),
        ("main.tf", ("//", "")),
        ("app.js", ("//", "")),
        ("app.ts", ("//", "")),
        ("app.tsx", ("//", "")),
        ("main.c", ("//", "")),
        ("main.go", ("//", "")),
        ("main.rs", ("//", "")),
        ("Main.java", ("//", "")),
        ("style.scss", ("//", "")),
        # Not in JSON proper, but in the JSON of settings files.
        ("settings.json", ("//", "")),
        ("query.sql", ("--", "")),
        ("init.lua", ("--", "")),
        ("Main.hs", ("--", "")),
        ("core.clj", (";", "")),
        ("paper.tex", ("%", "")),
        ("init.vim", ('"', "")),
        ("run.bat", ("REM", "")),
        # Languages with no comment that runs to the end of its line.
        ("index.html", ("<!--", "-->")),
        ("feed.xml", ("<!--", "-->")),
        ("style.css", ("/*", "*/")),
        ("main.ml", ("(*", "*)")),
    ],
)
def test_the_marks_are_those_the_lexer_takes_for_a_comment(name, marks):
    assert comment_marks(name) == marks


@pytest.mark.parametrize(
    ("name", "marks"),
    [
        ("README.md", ("<!--", "-->")),
        ("index.php", ("//", "")),
        ("guide.rst", ("..", "")),
        ("app.properties", ("#", "")),
        ("boot.asm", (";", "")),
    ],
)
def test_a_few_languages_are_known_where_the_lexer_does_not_say(name, marks):
    assert comment_marks(name) == marks


@pytest.mark.parametrize(
    "name", [".gitignore", ".env", "requirements.txt", "notes.txt", "LICENSE", ""]
)
def test_a_file_pyde_has_no_colors_for_gets_the_commonest_mark(name):
    assert comment_marks(name) == ("#", "")


def test_json_with_comments_gets_its_own_mark_though_it_has_no_colors():
    assert comment_marks("settings.jsonc") == ("//", "")
    assert comment_marks("SETTINGS.JSONC") == ("//", "")


def test_a_language_with_no_comments_has_no_marks():
    assert comment_marks("changes.diff") is None


def test_the_text_settles_the_language_where_the_name_does_not():
    # Both Perl and Prolog files end in .pl.
    assert comment_marks("script.pl", "#!/usr/bin/perl\nuse strict;\n") == ("#", "")
    assert comment_marks("facts.pl", ":- module(facts, []).\nparent(a, b).\n") == (
        "%",
        "",
    )
