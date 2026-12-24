"""Adds processors and folders to the project. Either everything is written or nothing."""

from __future__ import annotations

import json
import keyword
import re
from pathlib import Path
from typing import TYPE_CHECKING

from src.algorithms.registry import build_default_registry
from src.algorithms.settings import Setting
from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml

if TYPE_CHECKING:
    from collections.abc import Iterable

    from src.dispatch.routes import LoadedRoute

CONFIG = Path("src/config")
ALGORITHMS = Path("src/algorithms")
REGISTRY = ALGORITHMS / "registry.py"
FIRST_VERSION = "1.0.0"

_TEMPLATE = '''"""{title}"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.algorithms.base import Processor
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Measurement, ProcessorResult

if TYPE_CHECKING:
    from collections.abc import Mapping


class {class_name}(Processor):
    """Replace this example with your own measurement."""

    name = "{name}"
    version = "{version}"
    description = "Measures the size of a file."
    settings = (Setting("large_above_kb", 500.0, "Files above this size count as large", low=0),)

    def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Get the bytes of one file, return measurements and files."""
        limit = self.values(settings)["large_above_kb"]
        size_kb = len(image_bytes) / 1024
        return ProcessorResult(
            metrics={{
                "size_kb": Measurement(size_kb, AggregationType.STATS | AggregationType.HISTOGRAM),
                "is_large": Measurement(size_kb > limit, AggregationType.RATE),
            }},
        )
'''
_TEMPLATE_SETTINGS = (Setting("large_above_kb", 500.0, "Files above this size count as large", low=0),)


class RefusedError(ValueError):
    """The command cannot be carried out. Nothing was changed."""


def new_processor(name: str, folder: str) -> list[Path]:
    """Create a processor that works, with its settings, and let it watch a folder. Returns what was written."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or keyword.iskeyword(name):
        msg = f"{name} cannot be used as a name. Use small letters, digits and underscores, such as part_size"
        raise RefusedError(msg)
    module = ALGORITHMS / f"{name}.py"
    if module.exists() or (ALGORITHMS / name).exists() or any(name == known for known, _ in _known()):
        msg = f"There is already a processor or a module {name}"
        raise RefusedError(msg)
    class_name = "".join(part.capitalize() for part in name.split("_"))
    title = f"{name.replace('_', ' ').capitalize()}."
    line = f'    ("{name}", "{FIRST_VERSION}"): "src.algorithms.{name}:{class_name}",\n'
    files = {
        module: _TEMPLATE.format(title=title, class_name=class_name, name=name, version=FIRST_VERSION),
        REGISTRY: _insert(REGISTRY, r"PROCESSORS = \{\n(?:    .*\n)*", line),
        **_watch(name, folder, name, FIRST_VERSION, settings_text(name, FIRST_VERSION, _TEMPLATE_SETTINGS)),
    }
    return _write(files, folder)


def watch_folder(folder: str, processor: str) -> list[Path]:
    """Let a processor watch one more folder, with a settings file of its own. Returns what was written."""
    versions = [version for name, version in _known() if name == processor]
    if not versions:
        msg = f"There is no processor {processor}. Known are {', '.join(dict(_known()))}"
        raise RefusedError(msg)
    used = [route for route in _routes().values() if route.algorithm == processor]
    if used:
        version = used[0].version
        settings = (CONFIG / used[0].settings_relpath).read_text(encoding="utf-8")
    else:
        version = versions[-1]
        declared = build_default_registry().create(processor, version).settings
        settings = settings_text(processor, version, declared)
    key = re.sub(r"\W+", "_", Path(folder).name.lower(), flags=re.ASCII).strip("_") or processor
    return _write(_watch(key, folder, processor, version, settings), folder)


def settings_text(name: str, version: str, declared: Iterable[Setting]) -> str:
    """Write the settings file of a processor with its defaults, each with its meaning above it."""
    lines = [f"# Settings of {name} {version}"]
    section = ""
    for setting in sorted(declared, key=lambda setting: "." in setting.name):  # Names without a section come first.
        table, _, key = setting.name.rpartition(".")
        if table != section:
            lines += ["", f"[{table}]"]
            section = table
        lines += ["", f"# {setting.meaning}", f"{key} = {json.dumps(setting.default)}"]
    return "\n".join(lines) + "\n"


def _known() -> list[tuple[str, str]]:
    return build_default_registry().known()


def _routes() -> dict[str, LoadedRoute]:
    return load_routes_toml(CONFIG / "routes.toml", config_root=CONFIG)


def _watch(key: str, folder: str, processor: str, version: str, settings: str) -> dict[Path, str]:
    """Return the new content of every file that connects a folder with a processor."""
    if re.search(r'["\\\n]', folder) or not folder.strip():
        msg = "The folder must have a name without quotation marks and backslashes"
        raise RefusedError(msg)
    directories = load_runtime_config(CONFIG / "pipeline.toml").directories
    if Path(folder).resolve() in {path.resolve() for path in directories.values()}:
        msg = f"{folder} is already watched"
        raise RefusedError(msg)
    file = f"algorithms/{key}.toml"
    is_shipped = processor == key and (CONFIG / file).exists() and not _is_used(file)
    if key in directories or key in _routes() or ((CONFIG / file).exists() and not is_shipped):
        msg = f"The name {key} is already used in {CONFIG}. Choose a folder with another name"
        raise RefusedError(msg)
    route = f'\n[route.{key}]\nalgorithm = "{processor}"\nversion = "{version}"\nsettings = "{file}"\n'
    routes = (CONFIG / "routes.toml").read_text(encoding="utf-8").rstrip("\n") + "\n"
    files = {
        CONFIG / "pipeline.toml": _insert(
            CONFIG / "pipeline.toml",
            r"^\[directories\][^\n]*\n(?:(?!\[)[^\n]*\n)*",
            f'{key} = "{folder}"\n',
        ),
        CONFIG / "routes.toml": routes + route,
    }
    return files if is_shipped else {CONFIG / file: settings, **files}


def _is_used(file: str) -> bool:
    return any(route.settings_relpath == file for route in _routes().values())


def _insert(path: Path, block: str, line: str) -> str:
    """Add a line at the end of the block that the expression finds, before blank lines that follow it."""
    text = path.read_text(encoding="utf-8")
    found = re.search(block, text if text.endswith("\n") else text + "\n", re.MULTILINE)
    if found is None:
        msg = f"{path} does not look as expected, so nothing was added"
        raise RefusedError(msg)
    kept = found.group().rstrip("\n") + "\n"
    return text[: found.start()] + kept + line + found.group()[len(kept) :] + text[found.end() :]


def _write(files: dict[Path, str], folder: str) -> list[Path]:
    Path(folder).mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    return list(files)
