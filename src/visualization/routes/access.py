"""Signing in, and everything that needs it: settings, the log and users.

Whether looking needs a user too is decided in ``reading.py`` and enforced here, by ``refuse_strangers``. The role is
read from the database for every request, so a change counts at once. What the page shows or hides is a convenience;
what someone may do is decided here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar, cast

from flask import Blueprint, Response, current_app, g, jsonify, request

from src.access.accounts import SESSION_SECONDS, Accounts, RefusedError, Role, SignInRefusedError
from src.access.journal import Journal
from src.access.store import Store
from src.setup.code import ProcessorCode
from src.setup.edit import Change, EditRefusedError, SettingsEditor
from src.setup.extend import RefusedError as CommandRefusedError
from src.setup.folders import Folders
from src.setup.trial import Trials
from src.visualization.reading import SIGN_IN_KEY

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from src.access.accounts import User
    from src.access.journal import Kind

FlaskResponse = Response | tuple[Response, int]
P = ParamSpec("P")
R = TypeVar("R")

ACCESS_KEY = "tapline.access"
COOKIE = "tapline_session"
# What answers without a session when looking needs one: the page itself, whether the server runs, and signing in.
# Changing the password and the interface for assistants check for themselves. Everything else is refused, also what is
# added later.
_FOR_EVERYBODY = frozenset(
    {
        "serve_dashboard",
        "static",
        "metrics.health",
        "access.session",
        "access.sign_in",
        "access.sign_out",
        "access.change_password",
        "mcp.endpoint",
        "mcp.no_stream",
    }
)
_PAGE = 50
_MAX_REASON = 500
_MAX_CHANGES = 100

access_bp = Blueprint("access", __name__, url_prefix="/api")


@dataclass(frozen=True)
class AccessServices:
    """What these endpoints need. The application puts it into ``app.extensions``."""

    accounts: Accounts
    journal: Journal
    editor: SettingsEditor
    trials: Trials
    code: ProcessorCode
    folders: Folders


def open_access(
    database: Path, config_root: Path, *, allow_code: bool = False, allow_clients: bool = True
) -> AccessServices:
    """Open the database, creating it if needed. ``allow_code`` lets developers write processors."""
    store = Store(database)
    journal = Journal(store)
    editor = SettingsEditor(config_root, journal)
    project = config_root.parent.parent
    trials = Trials(project)
    code = ProcessorCode(project, editor, trials, is_enabled=allow_code)
    folders = Folders(project, editor, database.parent, allow_clients=allow_clients)
    return AccessServices(Accounts(store), journal, editor, trials, code, folders)


class _BadRequestError(ValueError):
    pass


def _services() -> AccessServices:
    return cast("AccessServices", current_app.extensions[ACCESS_KEY])


def _user() -> User | None:
    token = request.cookies.get(COOKIE)
    return _services().accounts.user_of(token) if token else None


def needs(role: Role) -> Callable[[Callable[P, R]], Callable[P, R | FlaskResponse]]:
    """Let only users with this role, or one that includes it, use an endpoint.

    They are in ``g.user`` then, the token of their session in ``g.session``, and both together in ``g.caller``.
    """

    def decorate(endpoint: Callable[P, R]) -> Callable[P, R | FlaskResponse]:
        @wraps(endpoint)
        def guarded(*args: P.args, **kwargs: P.kwargs) -> R | FlaskResponse:
            user = _user()
            if user is None:
                return jsonify({"error": "Sign in first"}), 401
            if user.must_change_password:
                return jsonify({"error": "Choose a password of your own first"}), 403
            if not user.role.includes(role):
                return jsonify({"error": f"This needs the role {role.value}"}), 403
            g.user = user
            g.session = request.cookies[COOKIE]
            g.caller = _services().accounts.caller(user, g.session)
            return endpoint(*args, **kwargs)

        return guarded

    return decorate


def _sign_in_to_look() -> bool:
    return bool(current_app.extensions.get(SIGN_IN_KEY, True))


def refuse_strangers() -> FlaskResponse | None:
    """Answer every request without a session with 401 when looking needs one. Runs before each request."""
    if not _sign_in_to_look() or request.endpoint in _FOR_EVERYBODY:
        return None
    return _let_in()


@needs(Role.VIEWER)
def _let_in() -> None:
    """Do nothing: the check is in ``needs``."""


@access_bp.errorhandler(_BadRequestError)
def _bad_request(error: _BadRequestError) -> FlaskResponse:
    return jsonify({"error": str(error)}), 400


@access_bp.errorhandler(RefusedError)
@access_bp.errorhandler(CommandRefusedError)
def _refused(error: ValueError) -> FlaskResponse:
    return jsonify({"error": str(error)}), 409


@access_bp.errorhandler(EditRefusedError)
def _edit_refused(error: EditRefusedError) -> FlaskResponse:
    return jsonify({"error": str(error), "problems": error.problems, "conflict": error.is_conflict}), 409


def _body() -> dict[str, Any]:
    try:
        body = request.get_json(silent=True)
    except RecursionError:  # brackets in brackets in brackets
        body = None
    if not isinstance(body, dict):
        msg = "The request is not a JSON object"
        raise _BadRequestError(msg)
    return body


def _text(body: dict[str, Any], name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str):
        msg = f"{name} must be a text"
        raise _BadRequestError(msg)
    if any("\ud800" <= letter <= "\udfff" for letter in value):  # halves of a letter, which cannot be stored
        msg = f"{name} has characters that cannot be stored"
        raise _BadRequestError(msg)
    return value


def _role(body: dict[str, Any]) -> Role:
    try:
        return Role(_text(body, "role"))
    except ValueError as error:
        msg = f"role must be one of {', '.join(Role)}"
        raise _BadRequestError(msg) from error


def _shown(user: User) -> dict[str, Any]:
    return {**asdict(user), "role": user.role.value}


# Session


@access_bp.get("/session")
def session() -> FlaskResponse:
    """Return who is signed in, whether that is needed to look, and whether anybody could sign in at all."""
    user = _user()
    is_stranger = user is None and _sign_in_to_look()
    return jsonify(
        {
            "user": _shown(user) if user else None,
            "has_users": bool(_services().accounts.users()),
            "needs_sign_in": _sign_in_to_look(),
            "code_enabled": None if is_stranger else _services().code.is_enabled,
        }
    )


@access_bp.post("/session")
def sign_in() -> FlaskResponse:
    """Sign in and set the cookie of the session."""
    body = _body()
    accounts = _services().accounts
    try:
        token = accounts.sign_in(_text(body, "name").strip(), _text(body, "password"), request.remote_addr or "")
    except SignInRefusedError as error:
        response = jsonify({"error": str(error), "wait_seconds": error.wait_seconds})
        if error.wait_seconds:
            response.headers["Retry-After"] = str(error.wait_seconds)
        return response, 429 if error.wait_seconds else 401
    old = request.cookies.get(COOKIE)
    if old:
        accounts.sign_out(old)
    user = accounts.user_of(token)
    response = jsonify({"user": _shown(user) if user else None})
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        secure=request.is_secure,
        httponly=True,  # no script can read it
        samesite="Strict",
    )
    return response


@access_bp.delete("/session")
def sign_out() -> FlaskResponse:
    """End the session."""
    token = request.cookies.get(COOKIE)
    if token:
        _services().accounts.sign_out(token)
    response = jsonify({"user": None})
    response.delete_cookie(COOKIE, httponly=True, samesite="Strict")
    return response


@access_bp.post("/session/password")
def change_password() -> FlaskResponse:
    """Change the own password. The only thing someone with a first password can do."""
    if _user() is None:
        return jsonify({"error": "Sign in first"}), 401
    body = _body()
    _services().accounts.change_password(request.cookies[COOKIE], _text(body, "current"), _text(body, "new"))
    return jsonify({})


# Settings and log


@access_bp.post("/settings")
@needs(Role.EDITOR)
def change_settings() -> FlaskResponse:
    """Change settings: all of them or, when one is wrong, none."""
    body = _body()
    entries = body.get("changes")
    if not isinstance(entries, list) or not 0 < len(entries) <= _MAX_CHANGES:
        msg = "changes must be a list"
        raise _BadRequestError(msg)
    if not all(isinstance(entry, dict) and {"before", "after"} <= entry.keys() for entry in entries):
        msg = "A change has a file, a name, before and after"
        raise _BadRequestError(msg)
    reason = _reason(body)
    changes = [Change(_text(entry, "file"), _text(entry, "name"), entry["before"], entry["after"]) for entry in entries]
    _services().editor.apply(changes, g.caller, reason)
    return jsonify({})


@access_bp.post("/trial")
@needs(Role.EDITOR)
def try_settings() -> FlaskResponse:
    """Run a processor on the newest files of a folder, with its settings and with others. Changes nothing."""
    body = _body()
    changes = body.get("changes")
    if not isinstance(changes, dict):
        msg = "changes must be an object"
        raise _BadRequestError(msg)
    return jsonify(
        _services().trials.evaluate(_text(body, "processor"), folder=_text(body, "folder"), changes=changes, images=1)
    )


@access_bp.get("/processors/<name>/code")
@needs(Role.DEVELOPER)
def code(name: str) -> FlaskResponse:
    """Return the code of a processor."""
    return jsonify(asdict(_services().code.read(name)))


# Folders and other devices


def _reason(body: dict[str, Any]) -> str:
    reason = _text(body, "reason").strip()
    if len(reason) > _MAX_REASON:
        msg = f"The reason has at most {_MAX_REASON} characters"
        raise _BadRequestError(msg)
    return reason


@access_bp.post("/folders")
@needs(Role.DEVELOPER)
def add_folder() -> FlaskResponse:
    """Let a processor watch one more folder, on this machine or on a client."""
    body = _body()
    client = _text(body, "client") or None
    _services().folders.watch(_text(body, "path"), _text(body, "processor"), g.caller, _reason(body), client)
    return jsonify({}), 201


@access_bp.delete("/folders/<key>")
@needs(Role.DEVELOPER)
def stop_folder(key: str) -> FlaskResponse:
    """Stop watching a folder. Files, settings and results stay."""
    _services().folders.stop(key, g.caller, _reason(_body()))
    return jsonify({})


@access_bp.get("/clients")
@needs(Role.DEVELOPER)
def client_key() -> FlaskResponse:
    """Return what has to be put on a device to let Tapline read there. The clients themselves are in /api/setup."""
    return jsonify({"public_key": _services().folders.public_key()})


@access_bp.post("/clients")
@needs(Role.DEVELOPER)
def create_client() -> FlaskResponse:
    """Add another device."""
    body = _body()
    port = body.get("port")
    if not isinstance(port, int) or isinstance(port, bool):
        msg = "port must be a whole number"
        raise _BadRequestError(msg)
    name, address, user = (_text(body, key) for key in ("name", "address", "user"))
    _services().folders.add_client(name.strip(), address, user, port, g.caller, _reason(body))
    return jsonify({}), 201


@access_bp.post("/clients/<name>/check")
@needs(Role.DEVELOPER)
def check_client(name: str) -> FlaskResponse:
    """Connect to a device now."""
    return jsonify(asdict(_services().folders.check(name)))


@access_bp.delete("/clients/<name>")
@needs(Role.DEVELOPER)
def forget_client(name: str) -> FlaskResponse:
    """Forget a device no folder uses."""
    _services().folders.remove_client(name, g.caller, _reason(_body()))
    return jsonify({})


# Access keys


@access_bp.get("/keys")
@needs(Role.VIEWER)
def keys() -> FlaskResponse:
    """Return the access keys of whoever asks, without the keys themselves."""
    return jsonify({"keys": [asdict(key) for key in _services().accounts.keys(g.user.name)]})


@access_bp.post("/keys")
@needs(Role.VIEWER)
def create_key() -> FlaskResponse:
    """Create an access key and return it. It is shown this once and stored nowhere."""
    body = _body()
    days = body.get("days")
    if not isinstance(days, int) or isinstance(days, bool):
        msg = "days must be a whole number"
        raise _BadRequestError(msg)
    return jsonify({"key": _services().accounts.create_key(g.session, _text(body, "name"), _role(body), days)}), 201


@access_bp.delete("/keys/<int:key_id>")
@needs(Role.VIEWER)
def remove_key(key_id: int) -> FlaskResponse:
    """Remove an access key of whoever asks."""
    _services().accounts.remove_key(g.session, key_id)
    return jsonify({})


@access_bp.get("/log")
@needs(Role.VIEWER)
def log() -> FlaskResponse:
    """Return entries of the log, the newest first. Who signed in and who has which role is for administrators."""
    kinds: tuple[Kind, ...] = ("setting", "log")
    if g.user.role.includes(Role.ADMIN):
        kinds = {"users": ("user", "access"), "settings": kinds}.get(request.args.get("kind", ""), ())
    before = request.args.get("before", type=int)
    before = None if before is None else max(0, min(before, 2**62))  # what the database can compare
    entries = _services().journal.entries(kinds, before=before, limit=_PAGE + 1)
    shown = [asdict(entry) for entry in entries[:_PAGE]]
    if not g.user.role.includes(Role.DEVELOPER):  # The same as for the code itself.
        shown = [{**entry, "detail": None} for entry in shown]
    return jsonify({"entries": shown, "more": len(entries) > _PAGE})


# Users


@access_bp.get("/users")
@needs(Role.ADMIN)
def users() -> FlaskResponse:
    """Return all users."""
    return jsonify({"users": [_shown(user) for user in _services().accounts.users()]})


@access_bp.post("/users")
@needs(Role.ADMIN)
def create_user() -> FlaskResponse:
    """Create a user and return the first password. It is shown this once and stored nowhere."""
    body = _body()
    password = _services().accounts.create(_text(body, "name").strip(), _role(body), g.user.name, session=g.session)
    return jsonify({"password": password}), 201


@access_bp.patch("/users/<name>")
@needs(Role.ADMIN)
def change_user(name: str) -> FlaskResponse:
    """Give a user another role, or switch them off or on."""
    body = _body()
    role = _role(body) if "role" in body else None
    active = body.get("is_active")
    if active is not None and not isinstance(active, bool):
        msg = "is_active must be true or false"
        raise _BadRequestError(msg)
    _services().accounts.change_user(name, g.user.name, role=role, active=active, session=g.session)
    return jsonify({})


@access_bp.post("/users/<name>/password")
@needs(Role.ADMIN)
def reset_password(name: str) -> FlaskResponse:
    """Return a new first password for a user, and end their sessions."""
    return jsonify({"password": _services().accounts.reset_password(name, g.user.name, g.session)})
