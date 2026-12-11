"""The user's settings file.

    {
      "theme": { "light": "xcode", "dark": "monokai" },
      "code_folding": [".json", ".py"],
      "word_wrap": true
    }

It sets which Pygments style colors the code, in light mode and in dark, which
kinds of file have lines that fold, and whether long lines wrap. The file is
watched, so changes apply as soon as it is saved.
"""

import json
import textwrap
from pathlib import Path

from pygments.styles import get_all_styles
from PySide6.QtCore import QObject, Signal

from pyde import editor, highlighter, jsonc
from pyde.watched_file import WatchedFile

_TEMPLATE = """\
// Pyde settings. Changes apply as soon as you save this file.
{{
  // The colors of the code, in light mode and in dark mode. Each is the name
  // of a Pygments style; https://pygments.org/styles/ shows what they look
  // like. Only the code's colors change: the background stays the system's.
  //
  // The styles to choose from:
{styles}
  //
  // "theme": {{ "light": "{light}", "dark": "{dark}" }},

  // The kinds of file whose lines fold, each given as the end of its name.
  // In those files, a line with lines below it that are indented further has
  // an arrow beside its number. Click the arrow, or choose Fold from the View
  // menu, to fold those lines away, and again to bring them back. With [],
  // no file's lines fold.
  //
  // "code_folding": {folding},

  // Whether a line too long to fit across the editor carries on along the
  // rows below it. The gutter shows the line's number beside its first row
  // only. With false, long lines run off the right edge instead.
  //
  // "word_wrap": false,
}}
"""

# Every setting there is.
_NAMES = {"theme", "code_folding", "word_wrap"}


class Settings(QObject):
    """Keeps Pyde in step with the user's settings file."""

    # A one-line status for the user: a reload confirmation, or what is wrong
    # with the file.
    message = Signal(str)

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self._file = WatchedFile(path, self)
        self._file.changed.connect(self._reload)

    def load(self) -> None:
        """Apply the file, or the defaults if it does not exist, and watch it."""
        self._apply(self._file.read())

    def ensure_user_file(self) -> Path:
        """Create the settings file from a template if it does not exist."""
        if not self.path.exists():
            names = ", ".join(sorted(get_all_styles()))
            # Names such as github-dark must not be split at their hyphen.
            lines = textwrap.wrap(names, width=72, break_on_hyphens=False)
            template = _TEMPLATE.format(
                styles="\n".join(f"  //   {line}" for line in lines),
                light=highlighter.LIGHT_STYLE,
                dark=highlighter.DARK_STYLE,
                folding=json.dumps(editor.FOLDING_EXTENSIONS),
            )
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(template, encoding="utf-8")
            self.load()
        return self.path

    def toggle_word_wrap(self) -> None:
        """Have long lines wrap if they do not, or stop if they do, by writing
        the setting into the file as the user would: the rest of the file is
        left as it is, and the file is created if it does not exist."""
        wrap = not editor.word_wrap.enabled
        # Read and written with their line endings as they are in the file.
        text = self.ensure_user_file().read_text(encoding="utf-8", newline="")
        try:
            text = jsonc.with_member(text, "word_wrap", wrap)
        except ValueError as error:
            # The file has to be put right by hand before it can be added to.
            self.message.emit(f"{self.path.name}: {error}")
            return
        self.path.write_text(text, encoding="utf-8", newline="")
        # Applied now, not when the change to the file is noticed. Anything
        # else wrong with the file is reported in place of the confirmation.
        if self._apply(self._file.read()):
            self.message.emit("Word wrap on" if wrap else "Word wrap off")

    def _reload(self) -> None:
        if self._apply(self._file.read()):
            self.message.emit("Settings reloaded")

    def _apply(self, text: str | None) -> bool:
        """Put the settings into effect. Returns whether the file was problem-free."""
        try:
            settings = jsonc.loads(text) if text is not None else {}
            if not isinstance(settings, dict):
                raise ValueError("expected an object of settings")
        except ValueError as error:
            # Likely a half-finished edit: leave the current settings alone.
            self.message.emit(f"{self.path.name}: {error}")
            return False

        problems = [
            f"unknown setting {name!r}" for name in settings if name not in _NAMES
        ]
        theme = settings.get("theme", {})
        if not isinstance(theme, dict):
            problems.append('"theme" must be an object with "light" and "dark"')
            theme = {}

        # A mode left out, or given a style that does not exist, keeps the
        # style Pyde comes with.
        chosen = {"light": highlighter.LIGHT_STYLE, "dark": highlighter.DARK_STYLE}
        available = set(get_all_styles())
        for mode, style in theme.items():
            if mode not in chosen:
                problems.append(f'unknown theme mode {mode!r}; use "light" or "dark"')
            elif style not in available:
                problems.append(f"unknown style {style!r} for {mode} mode")
            else:
                chosen[mode] = style
        highlighter.styles.set(chosen["light"], chosen["dark"])

        # Left out, or given as anything else, the files whose lines fold are
        # the ones Pyde comes with.
        folding = settings.get("code_folding", editor.FOLDING_EXTENSIONS)
        if not isinstance(folding, list | tuple) or not all(
            isinstance(extension, str) and extension.startswith(".")
            for extension in folding
        ):
            problems.append(
                '"code_folding" must be a list of file extensions, such as [".json"]'
            )
            folding = editor.FOLDING_EXTENSIONS
        editor.code_folding.set(tuple(extension.lower() for extension in folding))

        # Left out, or given as anything else, long lines do not wrap.
        word_wrap = settings.get("word_wrap", False)
        if not isinstance(word_wrap, bool):
            problems.append('"word_wrap" must be true or false')
            word_wrap = False
        editor.word_wrap.set(word_wrap)

        if problems:
            self.message.emit(f"{self.path.name}: " + "; ".join(problems))
        return not problems
