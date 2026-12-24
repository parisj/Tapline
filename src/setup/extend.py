"""Plans what has to be written to add processors and folders to the project."""

from __future__ import annotations

import keyword
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from src.algorithms.registry import build_default_registry
from src.algorithms.settings import Setting, find_contradictions, find_problems
from src.clients.config import FILE as CLIENTS
from src.clients.config import Client, Clients, ClientsError, RemoteFolder, load_clients
from src.config.base import load_toml
from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml
from src.setup.edit import toml, without_table, without_value

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from src.dispatch.routes import LoadedRoute

HERE = Path()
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


@dataclass(frozen=True)
class Plan:
    """The new content of every file, by its path in the project, and the folder that has to be there."""

    files: dict[str, str]
    folder: str | None = None


@dataclass(frozen=True)
class Module:
    """What has to be known of the code of a processor to register it."""

    text: str
    class_name: str
    version: str
    settings: tuple[Setting, ...]

    def __post_init__(self) -> None:
        """Refuse what cannot be written into the registry and the settings files."""
        problem = self._problem()
        if problem:
            raise RefusedError(problem)

    def _problem(self) -> str | None:
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,29}", self.version):
            return f"{self.version[:50]!r} cannot be a version. Use one such as 1.0.0"
        if not (self.class_name.isidentifier() and self.class_name.isascii()):
            return "The class needs an ordinary name"
        names = [setting.name for setting in self.settings]
        for setting in self.settings:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}(\.[A-Za-z0-9_-]{1,60}){0,3}", setting.name):
                return f"{setting.name[:50]!r} cannot name a setting. Use letters, digits, _, like detector.min_area"
            if names.count(setting.name) > 1 or any(name.startswith(f"{setting.name}.") for name in names):
                return f"The setting {setting.name} is there twice, or is a section too"
            if not setting.meaning.strip() or len(setting.meaning) > 300 or not setting.meaning.isprintable():
                return f"{setting.name} needs a meaning in one line of at most 300 characters"
            problem = setting.problem(setting.default)
            if problem:
                return f"The default of a setting is wrong: {problem}"
        numbers = {setting.name for setting in self.settings if setting.kind in {"whole", "number"}}
        for setting in self.settings:
            if setting.at_most and not {setting.name, setting.at_most} <= numbers:
                return f"at_most of {setting.name} has to name another setting, and both have to be numbers"
        for problem in find_contradictions(self.settings, {}).values():
            return f"The default of a setting is wrong: {problem}"
        return None


def planned(plan: Callable[..., Plan], *arguments: object) -> Plan:
    """Make a plan. Settings that cannot be read are a reason to refuse it, and no fault of the program."""
    try:
        return plan(*arguments)
    except RefusedError:
        raise
    except (ValueError, OSError) as error:
        msg = f"This cannot be done now: {error}"
        raise RefusedError(msg) from error


def example(name: str) -> Module:
    """Return a processor that works, to start from."""
    class_name = "".join(part.capitalize() for part in name.split("_"))
    title = f"{name.replace('_', ' ').capitalize()}."
    text = _TEMPLATE.format(title=title, class_name=class_name, name=name, version=FIRST_VERSION)
    return Module(text, class_name, FIRST_VERSION, _TEMPLATE_SETTINGS)


def check_name(name: str, project: Path = HERE) -> None:
    """Raise when a new processor cannot have this name."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", name) or keyword.iskeyword(name):
        msg = f"{name} cannot be used as a name. Use small letters, digits and underscores, such as part_size"
        raise RefusedError(msg)
    place = project / ALGORITHMS / name
    if place.with_suffix(".py").exists() or place.exists() or any(name == known for known, _ in _known()):
        msg = f"There is already a processor or a module {name}"
        raise RefusedError(msg)


def new_processor(name: str, folder: str, module: Module, project: Path = HERE) -> Plan:
    """Register a processor with its settings, and let it watch a folder."""
    check_name(name, project)
    line = f'    ("{name}", "{module.version}"): "src.algorithms.{name}:{module.class_name}",\n'
    settings = settings_text(name, module.version, module.settings)
    return Plan(
        {
            str(ALGORITHMS / f"{name}.py"): module.text,
            str(REGISTRY): _insert(project / REGISTRY, r"PROCESSORS = \{\n(?:    .*\n)*", line),
            **_watch(name, folder, name, module.version, settings, project),
        },
        folder,
    )


def watch_folder(folder: str, processor: str, project: Path = HERE, client: str | None = None) -> Plan:
    """Let a processor watch one more folder, with a settings file of its own.

    With a client the folder is on that device, and its files are copied into a folder below ``input``.
    """
    versions = [version for name, version in _known() if name == processor]
    if not versions:
        msg = f"There is no processor {processor}. Known are {', '.join(dict(_known()))}"
        raise RefusedError(msg)
    used = [route for route in _routes(project).values() if route.algorithm == processor]
    if used:
        version = used[0].version
        settings = (project / CONFIG / used[0].settings_relpath).read_text(encoding="utf-8")
    else:
        version = versions[-1]
        settings = settings_text(processor, version, build_default_registry().create(processor, version).settings)
    name = _slug(PureWindowsPath(folder).name) or processor  # understands both kinds of slashes
    if client is None:
        return Plan(_watch(name, folder, processor, version, settings, project), folder)
    clients = _clients(project)
    if client not in clients.clients:
        msg = f"There is no client {client}. Known are {', '.join(clients.clients) or 'none'}"
        raise RefusedError(msg)
    if any((other.client, other.path) == (client, folder) for other in clients.folders.values()):
        msg = f"{folder} on {client} is already watched"
        raise RefusedError(msg)
    key = f"{client}_{name[:60]}"
    try:
        RemoteFolder(key, client, folder)
    except ClientsError as error:
        raise RefusedError(str(error)) from error
    here = f"input/{key}"
    entry = f"\n[folder.{key}]\nclient = {toml(client)}\npath = {toml(folder)}\n"
    files = _watch(key, here, processor, version, settings, project)
    return Plan({**files, str(CONFIG / CLIENTS): _read(project, CLIENTS) + entry}, here)


def add_client(client: Client, project: Path = HERE) -> Plan:
    """Add another device."""
    if client.name in _clients(project).clients:
        msg = f"There is already a client {client.name}"
        raise RefusedError(msg)
    port = f"port = {client.port}\n" if client.port != 22 else ""
    entry = (
        f"\n[client.{client.name}]\naddress = {toml(client.address)}\n{port}"
        f"user = {toml(client.user)}\nhost_key = {toml(client.host_key)}\n"
    )
    return Plan({str(CONFIG / CLIENTS): _read(project, CLIENTS) + entry})


def remove_client(name: str, project: Path = HERE) -> Plan:
    """Forget another device."""
    clients = _clients(project)
    if name not in clients.clients:
        msg = f"There is no client {name}"
        raise RefusedError(msg)
    used = [folder.key for folder in clients.folders.values() if folder.client == name]
    if used:
        msg = f"{name} is still used by the folder {', '.join(used)}. Stop watching it first"
        raise RefusedError(msg)
    return Plan({str(CONFIG / CLIENTS): _without(without_table, project, CLIENTS, f"client.{name}")})


def stop_watching(key: str, project: Path = HERE) -> Plan:
    """Take a folder out of the configuration. The folder, its files, its settings and all results stay."""
    directories = load_runtime_config(project / CONFIG / "pipeline.toml").directories
    if key not in directories:
        msg = f"There is no folder {key}. Known are {', '.join(directories)}"
        raise RefusedError(msg)
    if len(directories) == 1:
        msg = "This is the last folder. The pipeline needs at least one"
        raise RefusedError(msg)
    files = {
        str(CONFIG / "pipeline.toml"): _without(without_value, project, "pipeline.toml", f"directories.{key}"),
        str(CONFIG / "routes.toml"): _without(without_table, project, "routes.toml", f"route.{key}"),
    }
    if key in _clients(project).folders:
        files[str(CONFIG / CLIENTS)] = _without(without_table, project, CLIENTS, f"folder.{key}")
    return Plan(files)


def _without(remove: Callable[[str, str], str], project: Path, file: str, name: str) -> str:
    before = _read(project, file)
    after = remove(before, name)
    if after == before:
        msg = f"{name} is written in a way that cannot be removed here. Remove it from {file} by hand"
        raise RefusedError(msg)
    return after


def _slug(name: str) -> str:
    return re.sub(r"\W+", "_", name.lower(), flags=re.ASCII).strip("_")


def _read(project: Path, file: str) -> str:
    path = project / CONFIG / file
    return path.read_text(encoding="utf-8").rstrip("\n") + "\n" if path.exists() else ""


def _clients(project: Path) -> Clients:
    try:
        return load_clients(project / CONFIG / CLIENTS)
    except ValueError as error:
        msg = f"{CLIENTS} is wrong: {error}"
        raise RefusedError(msg) from error


def settings_text(name: str, version: str, declared: Iterable[Setting], values: Mapping[str, Any] | None = None) -> str:
    """Write a settings file with every setting and its meaning. Values that are not given are the defaults."""
    lines = [f"# Settings of {name} {version}"]
    sections: dict[str, list[Setting]] = {"": []}  # Names without a section have to come first.
    for setting in declared:
        sections.setdefault(setting.name.rpartition(".")[0], []).append(setting)
    for section, settings in sections.items():
        if section:
            lines += ["", f"[{section}]"]
        for setting in settings:
            value = (values or {}).get(setting.name, setting.default)
            lines += ["", f"# {setting.meaning}", f"{setting.name.rpartition('.')[2]} = {toml(value)}"]
    return "\n".join(lines) + "\n"


def _known() -> list[tuple[str, str]]:
    return build_default_registry().known()


def _routes(project: Path) -> dict[str, LoadedRoute]:
    return load_routes_toml(project / CONFIG / "routes.toml", config_root=project / CONFIG)


def _watch(key: str, folder: str, processor: str, version: str, settings: str, project: Path) -> dict[str, str]:
    """Return the new content of every file that connects a folder with a processor."""
    if re.search(r'["\\\x00-\x1f\x7f]', folder) or not folder.strip():
        msg = "The folder must have a name without quotation marks, backslashes and control characters"
        raise RefusedError(msg)
    if (project / folder).exists() and not (project / folder).is_dir():
        msg = f"{folder} is a file and no folder"
        raise RefusedError(msg)
    config = project / CONFIG
    directories = load_runtime_config(config / "pipeline.toml").directories
    if (project / folder).resolve() in {(project / path).resolve() for path in directories.values()}:
        msg = f"{folder} is already watched"
        raise RefusedError(msg)
    file = f"algorithms/{key}.toml"
    is_shipped = (config / file).exists() and not _is_used(file, project) and _fits(config / file, processor, version)
    if key in directories or key in _routes(project) or ((config / file).exists() and not is_shipped):
        msg = f"The name {key} is already used in {CONFIG}. Choose a folder with another name"
        raise RefusedError(msg)
    route = f'\n[route.{key}]\nalgorithm = "{processor}"\nversion = "{version}"\nsettings = "{file}"\n'
    routes = (config / "routes.toml").read_text(encoding="utf-8").rstrip("\n") + "\n"
    files = {
        str(CONFIG / "pipeline.toml"): _insert(
            config / "pipeline.toml",
            r"^\[directories\][^\n]*\n(?:(?!\[)[^\n]*\n)*",
            f'{key} = "{folder}"\n',
        ),
        str(CONFIG / "routes.toml"): routes + route,
    }
    return files if is_shipped else {str(CONFIG / file): settings, **files}


def _fits(file: Path, processor: str, version: str) -> bool:
    """Say whether a settings file nobody uses, such as the one of a folder watched before, is right for a processor."""
    known = dict.fromkeys(_known())
    if (processor, version) not in known:
        return False
    declared = build_default_registry().create(processor, version).settings
    return bool(declared) and not find_problems(declared, load_toml(file))


def _is_used(file: str, project: Path) -> bool:
    return any(route.settings_relpath == file for route in _routes(project).values())


def _insert(path: Path, block: str, line: str) -> str:
    """Add a line at the end of the block that the expression finds, before blank lines that follow it."""
    text = path.read_text(encoding="utf-8")
    found = re.search(block, text if text.endswith("\n") else text + "\n", re.MULTILINE)
    if found is None:
        msg = f"{path} does not look as expected, so nothing was added"
        raise RefusedError(msg)
    kept = found.group().rstrip("\n") + "\n"
    return text[: found.start()] + kept + line + found.group()[len(kept) :] + text[found.end() :]


def write(plan: Plan) -> list[str]:
    """Carry out a plan on the command line. The dashboard notices it and logs it. Returns what was written."""
    if plan.folder:
        Path(plan.folder).mkdir(parents=True, exist_ok=True)
    for path, text in plan.files.items():
        Path(path).write_text(text, encoding="utf-8")
    return list(plan.files)
