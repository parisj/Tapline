"""Changes settings files: checked, without losing comments, and logged. Notices changes made by others as well."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import posixpath
import re
import stat
import tempfile
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from src.access.accounts import Role
from src.algorithms.settings import HIDDEN, Setting, find_contradictions, flatten, is_secret
from src.setup.review import review
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from src.access.accounts import Caller
    from src.access.journal import Journal
    from src.access.store import Connection

logger = get_logger(__name__)

OUTSIDE = "outside the dashboard"
CODE = "code"  # the name under which a file of code is in the log
_HASH = "sha256:"  # JSON never starts like this
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


Place = tuple[str, str]  # file and name of a setting


@dataclass(frozen=True)
class Change:
    """A new value, and the one that was shown to whoever changes it."""

    file: str
    name: str
    before: Any
    after: Any


class EditRefusedError(ValueError):
    """Nothing was changed. ``problems`` says why, by file and name of the setting with a space between them."""

    def __init__(self, message: str, problems: dict[str, str] | None = None, *, is_conflict: bool = False) -> None:
        super().__init__(message)
        self.problems = problems or {}
        self.is_conflict = is_conflict


class Written(Protocol):
    """New content of files, by their path in the project, and a folder that has to be there."""

    @property
    def files(self) -> dict[str, str]: ...

    @property
    def folder(self) -> str | None: ...


class SettingsEditor:
    """Writes to the files below ``root``. A change and its entry in the log happen together or not at all."""

    def __init__(self, root: Path, journal: Journal) -> None:
        self._root = root
        self._project = root.parent.parent  # the configuration is in src/config
        self._journal = journal

    def apply(self, changes: list[Change], caller: Caller, reason: str = "") -> None:
        """Change settings of one or more files: all of them, or none when one is wrong.

        Raises:
            EditRefusedError: When a value is wrong or was changed by someone else meanwhile

        """
        with self._writing(caller, Role.EDITOR) as (database, replaced):
            known = self._editable()
            values = _checked(known, changes)
            texts: dict[Path, str] = {}
            for (file, name), value in values.items():
                place = _normal(file)
                path = self._root / place
                texts[path] = set_value(texts[path] if path in texts else _read(path), name, value)
                self._journal.add(
                    database,
                    "setting",
                    "setting_changed",
                    caller.name,
                    name,
                    place=place,
                    before=known[file, name][1],
                    after=value,
                    reason=reason,
                    via=caller.via,
                )
                self._remember(database, (place, name), _stored(value))
            for path, text in texts.items():
                _put(path, text, replaced)

    def write(self, plan: Callable[[], Written], caller: Caller, reason: str) -> None:
        """Write whole files of the project, such as code and routes, and log every setting and file that changes.

        ``plan`` is asked once nobody else can change anything, so that it starts from what is there now.
        """
        with self._writing(caller, Role.DEVELOPER) as (database, replaced):
            planned = plan()
            for file, text in planned.files.items():
                _check_content(file, text)
            before = self._now(database)
            details = {
                (file, CODE): _difference(file, _read_if_there(self._project / file), text)
                for file, text in planned.files.items()
                if file.endswith(".py")
            }
            if planned.folder:
                try:
                    (self._project / planned.folder).mkdir(parents=True, exist_ok=True)
                except OSError as error:
                    msg = f"The folder {planned.folder} cannot be made: {error.strerror}"
                    raise EditRefusedError(msg) from error
            for file, text in planned.files.items():
                _put(self._project / file, text, replaced)
            self._log(database, before, self._now(database), caller, reason, details)

    def log_run(self, name: str, code: str, now: str, caller: Caller) -> None:
        """Log that code nobody has saved is about to run, with its difference to what is there."""
        with self._journal.store.write() as database:
            caller.permit(database, Role.DEVELOPER)
            self._journal.add(
                database,
                "setting",
                "code_tried",
                caller.name,
                name,
                after=fingerprint_of(code.encode()),
                via=caller.via,
                detail=_difference(f"{name}.py", now, code),
            )

    def require(self, caller: Caller, role: Role) -> None:
        """Raise when someone may not do this, before something is done that is no change."""
        with self._journal.store.read() as database:
            caller.permit(database, role)

    @contextmanager
    def _writing(self, caller: Caller, role: Role) -> Iterator[tuple[Connection, dict[Path, bytes | None]]]:
        """Let one change happen at a time, and take it back when it cannot be logged."""
        replaced: dict[Path, bytes | None] = {}
        with self._journal.store.write(undo=lambda: _take_back(replaced)) as database:  # Others who edit wait.
            caller.permit(database, role)
            self._log_outside_changes(database)
            yield database, replaced

    def notice_outside_changes(self) -> None:
        """Log what was changed in the files without the dashboard since the last look."""
        with self._journal.store.read() as database:
            is_new = _known(database) != self._now(database)
        if is_new:
            with self._journal.store.write() as database:
                self._log_outside_changes(database)

    def _editable(self) -> dict[Place, tuple[Setting, Any]]:
        """Return the settings that can be changed, with their values. Only files in use are considered."""
        found = review(self._root)
        editable: dict[Place, tuple[Setting, Any]] = {}
        for folder in found.folders:
            for value in folder.settings:
                if folder.file and value.rule and _is_inside(folder.file):
                    editable[folder.file, value.name] = (value.rule, value.value)
        for general in found.general:
            if general.rule and not general.from_environment:
                editable[general.file, general.name] = (general.rule, general.value)
        return editable

    def _log_outside_changes(self, database: Connection) -> None:
        known = _known(database)
        now = self._now(database)
        if not known:
            self._journal.add(database, "log", "log_started", "Tapline")
            for place, value in now.items():
                self._remember(database, place, value)
            return
        self._log(database, known, now)

    def _log(
        self,
        database: Connection,
        known: dict[Place, str],
        now: dict[Place, str],
        caller: Caller | None = None,
        reason: str = "",
        details: dict[Place, str] | None = None,
    ) -> None:
        """Log every difference. Without a caller nobody knows who it was."""
        for place in sorted(known.keys() | now.keys()):
            before, after = known.get(place), now.get(place)
            if before == after:
                continue
            file, name = place
            self._journal.add(
                database,
                "setting",
                "code_changed" if name == CODE else "setting_changed",
                caller.name if caller else OUTSIDE,
                name,
                place=file,
                before=_from_store(before),
                after=_from_store(after),
                reason=reason,
                via=caller.via if caller else None,
                detail=(details or {}).get(place),
            )
            self._remember(database, place, after)

    def _now(self, database: Connection) -> dict[Place, str]:
        """Return every setting in the files as JSON. A file that cannot be read counts as unchanged."""
        [salt] = database.execute("SELECT value FROM salt").fetchone()
        now: dict[Place, str] = {}
        known = _known(database)
        for path in sorted(self._root.rglob("*.toml")):
            file = path.relative_to(self._root).as_posix()
            try:
                document = flatten(tomllib.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                now |= {place: value for place, value in known.items() if place[0] == file}
                continue
            for name, value in document.items():
                text = _stored(value)
                if is_secret(name, value):
                    # Enough to notice a change, and nothing to read.
                    text = _HASH + hashlib.sha256((salt + text).encode()).hexdigest()
                now[file, name] = text
        for path in sorted((self._project / "src/algorithms").rglob("*.py")):
            file = path.relative_to(self._project).as_posix()
            try:
                now[file, CODE] = _stored(fingerprint_of(path.read_bytes()))
            except OSError:
                now |= {place: value for place, value in known.items() if place[0] == file}
        return now

    @staticmethod
    def _remember(database: Connection, place: Place, value: str | None) -> None:
        if value is None:
            database.execute("DELETE FROM known_settings WHERE file = ? AND name = ?", place)
        else:
            database.execute("INSERT OR REPLACE INTO known_settings VALUES (?, ?, ?)", (*place, value))


def _stored(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _from_store(text: str | None) -> Any:  # noqa: ANN401  a setting can have any type
    if text is None:
        return None
    return HIDDEN if text.startswith(_HASH) else json.loads(text)


def _normal(file: str) -> str:
    """Return the one spelling of a path: ./a/../b.toml is b.toml."""
    return posixpath.normpath(file)


def _is_inside(file: str) -> bool:
    """The log watches only the files below the configuration, so only those can be changed."""
    return not posixpath.isabs(file) and not _normal(file).startswith("..")


def _check_content(file: str, text: str) -> None:
    """Refuse a file that could not be read again. Tapline would not start with it."""
    try:
        if file.endswith(".toml"):
            tomllib.loads(text)
        elif file.endswith(".py"):
            compile(text, file, "exec")
    except (SyntaxError, ValueError) as error:
        msg = f"{file} would not be readable afterwards: {error}"
        raise EditRefusedError(msg) from error


def fingerprint_of(content: bytes) -> str:
    """Return a short text that changes with the content of a file."""
    return hashlib.sha256(content).hexdigest()[:12]


def _difference(file: str, before: str, after: str) -> str:
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), file, file, lineterm="")
    return "\n".join(lines)


def _read_if_there(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _put(path: Path, text: str, replaced: dict[Path, bytes | None]) -> None:
    """Write a file and remember what was there before."""
    before = path.read_bytes() if path.exists() else None
    _replace(path, text.encode())
    replaced[path] = before


def _take_back(replaced: dict[Path, bytes | None]) -> None:
    """Put the old content back after the log could not be written, in every file that can be written."""
    for path, before in replaced.items():
        try:
            if before is None:
                path.unlink(missing_ok=True)
            else:
                _replace(path, before)
        except (EditRefusedError, OSError):
            logger.exception("The change of %s was not logged and could not be taken back", path)


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        msg = f"{path.name} cannot be read"
        raise EditRefusedError(msg) from error


def set_value(text: str, name: str, value: object) -> str:
    """Set one value in the text of a TOML file and leave everything else as it is, comments included.

    Raises:
        EditRefusedError: When the file is written in a way this does not understand

    """
    section, _, key = name.rpartition(".")
    changed = _with_value(text, section, key, toml(value))
    try:
        expected = flatten(tomllib.loads(text)) | {name: value}
        is_right = flatten(tomllib.loads(changed)) == expected
    except tomllib.TOMLDecodeError:
        is_right = False
    if not is_right:
        msg = f"The file is written in a way the dashboard cannot change. Change {name} by hand"
        raise EditRefusedError(msg, {name: "Change this one by hand"})
    return changed


def without_table(text: str, name: str) -> str:
    """Remove a table, such as ``[route.line2]``, from the text of a TOML file. The rest stays as it is."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if re.match(r"\s*\[", line)]
    first, last = _span(lines, [0, *starts], name)
    if first is None:
        return text
    while last > first and re.match(r"\s*(#|$)", lines[last - 1]):  # What stands before the next table belongs to it.
        last -= 1
    before = lines[: first - 1]
    while before and not before[-1].strip():
        before.pop()
    return _verified(text, "".join(before + lines[last:]), name)


def without_value(text: str, name: str) -> str:
    """Remove one value from the text of a TOML file."""
    section, _, key = name.rpartition(".")
    lines = text.splitlines(keepends=True)
    starts = [0, *(i for i, line in enumerate(lines) if re.match(r"\s*\[", line))]
    first, last = _span(lines, starts, section)
    for i in range(first or 0, last):
        if re.match(rf"\s*{re.escape(key)}\s*=", lines[i]):
            return _verified(text, "".join(lines[:i] + lines[i + 1 :]), name)
    return text


def _verified(before: str, after: str, removed: str) -> str:
    try:
        old = flatten(tomllib.loads(before))
        expected = {key: value for key, value in old.items() if key != removed and not key.startswith(f"{removed}.")}
        is_right = flatten(tomllib.loads(after)) == expected
    except tomllib.TOMLDecodeError:
        is_right = False
    if not is_right:
        msg = f"The file is written in a way the dashboard cannot change. Remove {removed} by hand"
        raise EditRefusedError(msg)
    return after


def _with_value(text: str, section: str, key: str, value: str) -> str:
    end = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    starts = [0, *(i for i, line in enumerate(lines) if re.match(r"\s*\[", line))]
    first, last = _span(lines, starts, section)
    if first is None:
        gap = "" if not text else end if text.endswith("\n") else end * 2
        return f"{text}{gap}[{section}]{end}{key} = {value}{end}"
    for i in range(first, last):
        found = re.match(rf"\s*{re.escape(key)}\s*=\s*", lines[i])
        if found:
            rest = "".join(lines[i:])[found.end() :]
            length = _length_of_value(rest)
            if _has_comment(rest[:length]):
                msg = f"There are comments between the values of {key}, which would be lost. Change it by hand"
                raise EditRefusedError(msg)
            return "".join(lines[:i]) + found.group() + value + rest[length:]
    if not section:
        while first < last and re.match(r"\s*(#|$)", lines[first]):  # below the remarks at the top
            first += 1
    before = "".join(lines[:first])
    gap = end if before and not before.endswith("\n") else ""
    return f"{before}{gap}{key} = {value}{end}{''.join(lines[first:])}"


def _span(lines: list[str], starts: list[int], section: str) -> tuple[int | None, int]:
    """Return the lines below the heading of a section, up to the next heading."""
    if not section:
        return 0, next((i for i in starts if i < len(lines) and re.match(r"\s*\[", lines[i])), len(lines))
    parts = r"\s*\.\s*".join(re.escape(part) for part in section.split("."))
    for i in starts:
        if i < len(lines) and re.match(rf"\s*\[\s*{parts}\s*\]\s*(#.*)?$", lines[i]):
            return i + 1, next((other for other in starts if other > i), len(lines))
    return None, 0


def _length_of_value(rest: str) -> int:
    """Return how long the value at the start of the text is. It can hold # and line breaks itself."""
    for match in re.finditer(r"[ \t]*(#|\r?\n|$)", rest):
        try:
            tomllib.loads(f"v = {rest[: match.start()]}")
        except tomllib.TOMLDecodeError:
            continue
        return match.start()
    return 0


def _has_comment(value: str) -> bool:
    """Say whether a list over several lines has comments in it. A # inside of a text is none."""
    for match in re.finditer(r"#[^\n]*", value):
        try:
            tomllib.loads(f"v = {value[: match.start()]}{value[match.end() :]}")
        except tomllib.TOMLDecodeError:
            continue
        return True
    return False


def toml(value: object) -> str:
    """Write a value the way TOML does."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list | tuple):
        return f"[{', '.join(toml(item) for item in value)}]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    return repr(value)


def _checked(known: dict[Place, tuple[Setting, Any]], changes: list[Change]) -> dict[Place, Any]:
    problems: dict[str, str] = {}
    values: dict[Place, Any] = {}
    is_conflict = False
    for change in changes:
        place = (change.file, change.name)
        title = " ".join(place)
        if place not in known or not all(_BARE_KEY.fullmatch(part) for part in change.name.split(".")):
            problems[title] = "This setting cannot be changed here"
            continue
        rule, current = known[place]
        if change.before != current:
            is_conflict = True
            problems[title] = f"Someone changed this to {current} meanwhile"
            continue
        problem = rule.problem(change.after)
        if problem:
            problems[title] = problem
        elif is_secret(change.name, change.after):
            problems[title] = "A password, also one in an address, can be set only in the file"
        elif any((_normal(file), name) == (_normal(change.file), change.name) for file, name in values):
            problems[title] = "This is in the request twice"
        elif change.after != current:
            values[place] = rule.convert(change.after)
    problems |= _contradictions(known, values)
    if problems:
        msg = "Nothing was saved"
        raise EditRefusedError(msg, problems, is_conflict=is_conflict)
    if not values:
        msg = "There is nothing to save"
        raise EditRefusedError(msg)
    return values


def _contradictions(known: dict[Place, tuple[Setting, Any]], values: dict[Place, Any]) -> dict[str, str]:
    """Say which new values contradict another setting of their file. What was contradictory before is no reason."""
    problems: dict[str, str] = {}
    for file in dict.fromkeys(file for file, _ in values):
        rules = {name: rule for (other, name), (rule, _) in known.items() if other == file}
        after = {name: values.get((file, name), known[file, name][1]) for name in rules}
        for name, problem in find_contradictions(tuple(rules.values()), after).items():
            changed = next((one for one in (name, rules[name].at_most) if (file, one) in values), None)
            if changed:
                problems[f"{file} {changed}"] = problem
    return problems


def _known(database: Connection) -> dict[Place, str]:
    return {(file, name): value for file, name, value in database.execute("SELECT * FROM known_settings")}


def _replace(path: Path, content: bytes) -> None:
    """Write the whole file aside and put it in place at once, so that nobody ever reads half of it."""
    target = path.resolve()
    temporary: str | None = None
    try:
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".tapline-")
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        Path(temporary).chmod(stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644)
        os.replace(temporary, target)  # noqa: PTH105  the tests make this fail
    except OSError as error:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
        msg = f"{path.name} cannot be written. Look at the permissions of the file and its folder"
        raise EditRefusedError(msg) from error
