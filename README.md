# Pyde - The code editor written in Python

Pyde is a desktop code editor built with Python and Qt (PySide6), with syntax
highlighting by Pygments and a built-in terminal. It is made for macOS 14 or
later on Apple Silicon, and for 64-bit Windows.

## Install

Download the latest `.dmg` from the
[Releases page](https://github.com/johnkntran/pyde/releases/latest), open it,
and drag Pyde into Applications.

Pyde is not code-signed, so macOS blocks it the first time you open each
downloaded version. Either approve it under System Settings → Privacy &
Security → Open Anyway, or clear the quarantine flag:

```sh
xattr -dr com.apple.quarantine /Applications/Pyde.app
```

### The `pyde` command

To open Pyde from a terminal, choose **Install 'pyde' Command in PATH** from
the Pyde menu. It links the command into `/usr/local/bin`, and macOS asks for
your password if that folder needs one. After that:

```sh
pyde                  # open Pyde
pyde .                # open the folder you are in
pyde path/to/folder   # open that folder
pyde path/to/file     # open that file in a tab
pyde path/to/file:42  # open that file at line 42
```

A line can have a column after it, as in `pyde app.py:42:7`.

The command returns at once, without waiting for Pyde to quit. Pyde has one
window, so if it is already running, the command uses that window: a file
opens in another tab, and a folder takes the place of the one that was open,
as it does when you drop one on the window. Asking for the folder that is
already open only brings the window to the front.

The command starts the copy of Pyde that installed it, so install it again
if you move Pyde. To remove it, delete `/usr/local/bin/pyde`.

### Windows

Download the latest `.zip` from the same page, unzip it, and run `Pyde.exe`
in the `Pyde` folder. It is not code-signed either, so Windows warns the first
time: choose More info, then Run anyway.

What differs from macOS:

- The terminal runs PowerShell, or the Command Prompt if there is none.
- A shortcut written with `cmd` uses the Control key, so `cmd+p` is ctrl+p,
  and one written with `option` uses Alt. In the terminal those shortcuts go
  to Pyde, not to the shell. The keys for multiple cursors and for moving
  lines are the exception, as they work only in a file: ctrl+d still ends a
  shell's input.
- **Go to Line…** is alt+g, because ctrl+g is **Find Next** there.
- In a file, alt+left and alt+right take the cursor to the start and the end
  of its line, as `cmd+left` and `cmd+right` do on a Mac, and with shift held
  they select that far. With several cursors, each goes to the end of its own
  line. Home and End still do the same.
- Settings are kept in `%APPDATA%\Pyde`.
- In the file tree's menu, **Reveal in Finder** is **Reveal in File
  Explorer**, and **Move to Trash** is **Move to Recycle Bin**.
- There is no `pyde` command to install. Add the `Pyde` folder to your `Path`
  to have one. It takes the same arguments, but each use starts another
  Pyde, even if one is already running.
- Dev containers are untested.

## Command Palette

Press `cmd+shift+p` to run any command by name. Type a few letters of it,
such as `wrap` for **Toggle Word Wrap**, move through the matches with the
arrow keys, and press return. Escape closes the palette. The commands are
the ones in the menus, and in the [file tree](#file-tree)'s menu, so it is
also where to find one whose key you have forgotten, or that has none.

## Terminal

Press ``ctrl+` `` to show the terminal and type in it, and again to hide it
and return to your file. It is hidden when Pyde opens, and its shell starts the
first time you show it. It runs your login shell, so the tools on your usual
path are available, and it starts in the folder you have open. Opening another
folder restarts the shell there.

## Go to File and Go to Line

Press `cmd+p` (**Go to File…**, in the File menu) and type a few letters of a
file's name to pick one of the files in the folder you have open. The arrow
keys move through the matches, and Return opens the one that is selected.

- Add a colon and a number to open the file at that line, as in `edit:120`.
  Add another for a column, as in `edit:120:9`. That is the way compilers and
  linters write a place in a file.
- Press `ctrl+g` (**Go to Line…**, in the Edit menu) to go to a line of the
  file you are in. It opens the same list with the colon typed for you: type
  the line, and press Return. The key works while you are in a file or in
  the file tree. In the terminal it is left to the shell, which has uses of
  its own for it.
- A line past the end of the file goes to the last one.

The status bar shows where the cursor is in the file, as a line and a column,
at its right-hand end.

## File tree

The folder you have open shows as a tree at the left of the window. Right-click
a file or folder in it for a menu of things to do with it:

- **New File…** and **New Folder…** ask for a name, and make it in the folder
  you clicked, or beside the file you clicked. A new file opens in a tab. A
  name such as `tests/unit/test_app.py` also makes any of the folders on the
  way that are missing.
- **Reveal in Finder** shows it in the Finder, selected.
- **Copy Path** copies its full path. **Copy Relative Path** copies its path
  from the folder you have open, which is where the terminal starts, so that
  one works in the terminal, in a dev container as well.
- **Rename…** asks for the new name. A tab that has the file open carries on
  with it under that name, along with any changes you have not saved. So do
  the tabs for the files in a folder you rename.
- **Move to Trash** asks nothing first, because the Trash gives back what you
  take out of it. The tabs for what went close, except any with changes you
  have not saved: those stay, and saving puts the file back.

Right-click the space below the files to make a file or folder at the top of
the folder you have open.

The same commands are in the Command Palette, where they are for whatever is
selected in the tree. None has a key, but you can give one a key in the
[keyboard shortcuts](#keyboard-shortcuts) file, as in
`"fileTree.rename": "f2"`. Such a key works while keyboard focus is in the
tree.

## Changes made outside Pyde

When another program changes a file that is open in a tab, the tab shows the
change a moment later. A formatter or `git checkout` run in the terminal does
that, and so does saving the file from another editor. The view and the
cursor stay where they were, and Undo takes the change back out of the tab.

- A tab with changes you have not saved is left as it is. When you save it,
  Pyde asks first: **Overwrite** replaces what is on disk with what the tab
  has, **Revert** shows what is on disk in place of your changes, and
  **Cancel** does neither. Undo brings back changes you reverted.
- If the file is deleted, its tab stays open with the text it had, and saving
  puts the file back.
- A [preview](#previews) is made again from the changed file.

## Find in Files

Press `cmd+shift+f` to search every file in the folder you have open. The
search is a tab beside the terminal, in the panel along the bottom. Type what
to find and press Return, and each line that matches is listed under its file.

- Double-click a result, or press Return on it, to open the file with the text
  selected. The down arrow moves from the field into the results, and Escape
  returns to your file.
- The text is found as written, not as a pattern. Its case is ignored unless
  you tick **Match Case**.
- To search only some of the files, list globs for them in the **Include**
  field, with commas between: `*.py, *.toml`. To leave files out, list globs
  for those in the **Exclude** field: `test_*.py`. Press Return in either
  field to search again.
- A glob matches a name in any folder, and a folder's name stands for all that
  is in it: `tests` is every file under a folder called `tests`. Globs can
  name folders too, as in `src/**/*.md`, and one that starts with `/` matches
  only from the top of the folder you have open. Case is ignored.
- In a Git repository, the files Git ignores are not searched. Nor are files
  that are not UTF-8 text, which Pyde could not open either.
- Files are searched as they were last saved, so save to find what you have
  just typed.
- A search stops once it has found 5,000 lines.

## Previews

Markdown files (`.md`, `.markdown`) and files of comma- or tab-separated
values (`.csv`, `.tsv`) have a read-only preview. Choose **Preview** from the
picker at the right of the tab bar, or press `cmd+shift+v`, to see Markdown
formatted, or the values as a table. Choose **Raw** to get the text back and
edit it; Find does that for you.

- The preview shows the text as it is in the editor, saved or not.
- Simple HTML in a Markdown file is shown as what it means: a `<br>` breaks
  the line, an `<img>` shows its picture, and a comment is left out. A tag
  that is never closed, like the `<name>` of a placeholder, is shown as it is
  written.
- A table takes its column headings from the file's first row.
- A `.csv` file is split on commas only, so one that uses semicolons shows as
  a single column.

## Side by side

To see two files at once, press `cmd+\` (**Move Tab to Other Side**, in the
View menu). The current tab moves to the right half of the window, beside the
tabs it left. Each side has its own tabs and its own Raw/Preview picker, so
two Markdown files can be previewed next to each other.

- Press `cmd+\` again to send a tab back across. A side goes away when its
  last tab is moved or closed, and the other then has the whole window.
- The side in use is the one you last clicked or typed in. Files open there,
  and Save, Find, Close Tab, and the keys that step through the tabs work
  there. Press `cmd+k cmd+\` (**Focus Other Side**) to switch sides from the
  keyboard.
- A file has one tab. Opening a file that is already open on the other side
  shows it where it is.
- Drag the divider between the sides to give one of them more room.

## Drag and drop

Drag files or a folder onto Pyde's window, from the Finder or from another
app, to open them. Each file opens in a tab, and a folder becomes the folder
Pyde has open, as **Open Folder…** would make it.

- With the window split in two, a file dropped on one of the sides opens on
  that side. Dropped anywhere else, it opens on the side in use.
- Only one folder can be open, so of several dropped together the first is
  the one opened.

## Indentation

The Tab key indents the way the file already does. In a file indented with
tabs it types a tab. In any other it types spaces as far as the next stop,
and the stops are as far apart as the file's own indentation: every 2 columns
in a file indented by 2 spaces, every 4 in one indented by 4.

- Pyde works out what a file is indented with when it opens the file, when
  the file changes on disk, and when you save it. It is a tab if more lines
  start with a tab than with spaces. Otherwise it is as many spaces as lines
  are most often indented further than the line above them.
- A file with no indented lines is indented by 4 spaces, and so is a new one.
  To have another width in a new file, indent its first lines by hand and
  save it.
- Select some lines and press Tab to indent them all by one level, or press
  `shift+tab` to take a level off them. `shift+tab` with nothing selected
  takes a level off the line the cursor is on.
- Return starts the new line as far in as the one it leaves.
- A tab shows as 4 columns wide.

## Multiple cursors

To type in several places at once, give the file more cursors. What you type
goes in at every one of them, and the keys that move, select, and delete work
at them all. The commands are in the **Selection** menu.

- Hold `option` and click to add a cursor where you click, or drag to add a
  selection.
- Press `cmd+option+down` or `cmd+option+up` (**Add Cursor Below**, **Add
  Cursor Above**) to add a cursor on the next line down or up, as far along
  it. Press again to carry on down or up the file.
- Press `cmd+d` (**Select Next Occurrence**) to select the word at the cursor,
  and again to select the next place the same text appears as well. After the
  last, it carries on from the top of the file. Then type to change them all.
  Capitals have to match, and a whole word is found only as a whole word:
  `id` is not found inside `width`. Select part of a word to find that text
  wherever it appears.
- Select some lines and press `option+shift+i` (**Add Cursors to Line Ends**)
  to swap the selection for a cursor at the end of each line.
- Press Escape, or click, to go back to one cursor: the one that blinks, which
  is the last you added.
- Copy takes what every cursor has selected, a line for each. Pasting as many
  lines as there are cursors gives each cursor its own; anything else is
  pasted whole at each.
- Each key press is one step to undo, at all the cursors together.

## Moving and cutting lines

- Press `option+up` or `option+down` (**Move Line Up**, **Move Line Down**, in
  the Selection menu) to move the line the cursor is on. With a selection,
  every line it touches moves, and with several cursors, the lines of each.
- Press `cmd+x` with nothing selected to cut the whole line. With a selection
  it cuts the selection, as usual.

The keys in these two sections work only while you are typing in a file.

## Commenting lines out

Press `cmd+/` (**Toggle Line Comment**, in the Edit menu) to comment out the
line the cursor is on, or every line that a selection touches. Press it again
to make them code once more. With several cursors, it is the lines of each.

- The comment mark is the language's own: `#` in Python and YAML, `//` in
  JavaScript, `--` in SQL. A language whose comments have to be closed, as
  those of HTML and CSS do, gets a mark at each end of every line:
  `<!-- like this -->`.
- Pyde finds the mark by trying the usual ones, to see which the syntax
  highlighting takes for a comment. So it knows the mark for the languages
  it colors. A file it has no colors for, such as `.gitignore` or `.env`,
  gets `#`.
- The marks line up, as far in as the line that is indented least. Blank
  lines are left as they are.
- If only some of the lines are comments already, all of them are commented
  out, and the next press puts them back as they were.
- Like the keys of the two sections above, this one works only while you are
  typing in a file.

## Code folding

In a JSON file (`.json`, `.jsonl`, `.jsonc`), a line with lines below it that
are indented further has an arrow beside its number. Click the arrow to fold
those lines away, which leaves the line ending in three dots, and click it
again to bring them back. The commands are in the **View** menu, and work on
the file you are typing in.

- Press `cmd+option+[` (**Fold**) to fold the lines under the cursor's line.
  If it has none, or they are folded already, the lines it is itself among
  fold instead, so pressing again folds one level further out each time.
  Press `cmd+option+]` (**Unfold**) on a folded line to unfold it.
- Press `cmd+k cmd+0` (**Fold All**) to fold every level at once. Unfolding a
  line then shows the lines under it with their own still folded, which makes
  a quick way down into a big file. `cmd+k cmd+j` (**Unfold All**) shows
  everything again.
- Folding goes by indentation, not by brackets. The lines under a line are
  those below it that are indented further, with any blank lines among them.
  The line that closes a bracket is indented no further, so it stays in view.
- The arrow keys pass over folded lines. A selection that runs across them
  takes them in, so they are copied, cut, and deleted with the rest of it.
- Lines unfold by themselves when the cursor is put among them, as when Find
  or Find in Files finds text there, and when they are edited, as Replace All
  and Undo can do.
- Folding changes how a file looks, not the file. Nothing is saved of it, so
  a file opens with all its lines showing.
- To fold other kinds of file, list them under `code_folding` in the
  [settings](#settings).

## Dev containers

When the folder you open has a `.devcontainer/devcontainer.json` (or a
`.devcontainer.json`) based on Docker Compose, Pyde offers to **Reopen in
Container**. That starts the Compose project and turns the terminal into a
shell inside the service's container, in `workspaceFolder`, as `remoteUser`.
Your files are still edited where they are; the container sees them through
the mount in your Compose file. **Reopen Folder Locally**, in the File menu,
goes back.

- **Read from `devcontainer.json`:** `dockerComposeFile`, `service`,
  `runServices`, `workspaceFolder`, `remoteUser`, `containerEnv`, `remoteEnv`,
  `mounts`, `overrideCommand`, `shutdownAction`, and the lifecycle commands,
  with variables such as `${localWorkspaceFolder}`, `${localEnv:NAME}`, and
  `${containerEnv:NAME}`.
- **Lifecycle commands** run in the terminal before the shell opens.
  `initializeCommand` runs on your Mac; the rest run in the container.
  `onCreateCommand`, `updateContentCommand`, and `postCreateCommand` run once
  per container, `postStartCommand` once each time it starts, and
  `postAttachCommand` every time you reopen in it. A command that fails is
  tried again next time. Where the specification runs an object of commands
  side by side, Pyde runs them one after another.
- **Rebuild Container**, in the File menu, builds the images again and
  replaces the containers, so the once-per-container commands run again. Use
  it after changing a Dockerfile or the Compose file.
- **Not supported:** configurations based on an `image` or a Dockerfile,
  Features, and `forwardPorts`; publish ports in your Compose file instead.
  `customizations` are for other editors and are ignored.
- **Shared with VS Code:** Pyde gives the Compose project the same name and
  labels VS Code does, so the two use the same containers. Each keeps its own
  record of which lifecycle commands have run, so the first time Pyde opens a
  container VS Code created, the once-per-container commands run again.
- **On close:** the containers are stopped, unless `shutdownAction` is
  `"none"`.

## Settings

Choose **Settings…** from the Pyde menu (`cmd+,`) to edit
`~/Library/Application Support/Pyde/settings.json`. Changes apply as soon as
you save it.

```jsonc
{
  // Which Pygments style colors the code, in light mode and in dark mode.
  "theme": { "light": "xcode", "dark": "monokai" },
  // Which kinds of file have lines that fold.
  "code_folding": [".json", ".jsonl", ".jsonc", ".py"],
  // Whether long lines wrap.
  "word_wrap": true
}
```

- The file lists the styles to choose from, and
  [pygments.org/styles](https://pygments.org/styles/) shows what each looks
  like.
- A mode you leave out keeps its usual style: `default` in light mode and
  `github-dark` in dark mode.
- Only the code's colors change. The background, the rest of the window, and
  the terminal keep their own colors, so a style made for a dark background
  is hard to read in light mode, and the other way around.
- `code_folding` lists the kinds of file whose lines fold; see
  [Code folding](#code-folding). Each is the end of a file's name, starting
  with a dot, such as `".py"` or `".d.ts"`, and capitals make no difference.
  Left out, it is `[".json", ".jsonl", ".jsonc"]`. With `[]`, no file's lines
  fold.
- With `"word_wrap": true`, a line too long to fit across the editor carries
  on along the rows below it. The gutter shows the line's number beside its
  first row only, and is blank beside the rest. Left out, or `false`, long
  lines run off the right edge and the editor scrolls sideways.
- **Toggle Word Wrap**, in the View menu and the Command Palette, turns
  `word_wrap` on or off in the file for you, and creates the file if there
  is none. The rest of the file, comments included, is left as it is. If
  the file is open with changes you have not saved, save it first.

## Keyboard shortcuts

Choose **Open Keyboard Shortcuts** from the Pyde menu (`cmd+k cmd+s`) to edit
`~/Library/Application Support/Pyde/keybindings.json`. The file maps commands
to keys, and changes apply as soon as you save it:

```jsonc
{
  "view.toggleTerminal": "cmd+j", // a different key
  "preferences.openKeybindings": "" // no shortcut at all
}
```

- Keys are written like `cmd+p` or `cmd+shift+f`. The modifiers are `cmd`,
  `ctrl`, `alt` (or `option`), and `shift`.
- A two-step shortcut is two keys separated by a space, like `cmd+k cmd+s`.
- **Open Default Keyboard Shortcuts**, also in the Pyde menu, lists every
  command with its default key.
- If something in the file is wrong, the status bar at the bottom of the
  window says what.
- Only Pyde's own commands can be rebound. The standard text-editing keys,
  such as copy, paste, undo, and cursor movement, are fixed, and so is
  `option` with a click.

## Develop

You need [uv](https://docs.astral.sh/uv/); it installs Python and the
dependencies for you.

```sh
uv run pyde             # launch the app
uv run pyde .           # launch it on a folder (or pass a file)
uv run pytest           # run the tests
uv run ruff check       # lint
uv run ruff format      # format
scripts/build_dmg.sh    # build dist/Pyde.app and dist/Pyde-<version>-arm64.dmg
```

On Windows, `scripts\build_windows.ps1` builds `dist\Pyde` and
`dist\Pyde-<version>-windows-x64.zip`.

To check a packaged build without clicking through it, run
`dist/Pyde.app/Contents/MacOS/Pyde --smoke-test`. It starts the app, waits for
the embedded web engine to load a page, and exits with status 0 on success.

## Release

Create a new version tag, such as `v0.2.0`, in either of two ways:

- On GitHub, draft a new release that creates the tag, and publish it. Your
  title and notes are kept.
- From the command line, push the tag. The release is created for you with
  generated notes.

  ```sh
  git tag v0.2.0
  git push origin v0.2.0
  ```

GitHub Actions then tests the code, builds the macOS `.dmg` and the Windows
`.zip`, and attaches them to the release a few minutes later. If the Windows
build fails, the release still gets the `.dmg`.

The tag is the only place the version is set: `v0.2.0` builds Pyde 0.2.0. The
version in `pyproject.toml` is a placeholder that development builds report.

## Credits

Pyde's syntax highlighter adapts code from
[qtconsole](https://github.com/jupyter/qtconsole) and
[Pygments](https://pygments.org), both BSD-licensed. Its terminal is
[xterm.js](https://xtermjs.org), MIT-licensed, which is included in
`src/pyde/resources/xterm/` unmodified. Their license texts are in
`src/pyde/licenses/` and ship inside the app.
