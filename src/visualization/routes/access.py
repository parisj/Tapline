"""Signing in, and everything that needs it: settings, the log and users.

Looking at the dashboard needs no user. The role is read from the database for every request, so a change counts at
once. What the page shows or hides is a convenience; what someone may do is decided here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any, ParamSpec, cast

from flask import Blueprint, Response, current_app, g, jsonify, request

from src.access.accounts import SESSION_SECONDS, Accounts, RefusedError, Role, SignInRefusedError
from src.access.journal import Journal
from src.access.store import Store
from src.setup.edit import Change, EditRefusedError, SettingsEditor

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from src.access.accounts import User
    from src.access.journal import Kind

FlaskResponse = Response | tuple[Response, int]
P = ParamSpec("P")

ACCESS_KEY = "tapline.access"
COOKIE = "tapline_session"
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


def open_access(database: Path, config_root: Path) -> AccessServices:
    """Open the database, creating it if needed."""
    store = Store(database)
    journal = Journal(store)
    return AccessServices(Accounts(store), journal, SettingsEditor(config_root, journal))


class _BadRequestError(ValueError):
    pass


def _services() -> AccessServices:
    return cast("AccessServices", current_app.extensions[ACCESS_KEY])


def _user() -> User | None:
    token = request.cookies.get(COOKIE)
    return _services().accounts.user_of(token) if token else None


def needs(role: Role) -> Callable[[Callable[P, FlaskResponse]], Callable[P, FlaskResponse]]:
    """Let only users with this role, or one that includes it, use an endpoint.

    They are in ``g.user`` then, and the token of their session in ``g.session``.
    """

    def decorate(endpoint: Callable[P, FlaskResponse]) -> Callable[P, FlaskResponse]:
        @wraps(endpoint)
        def guarded(*args: P.args, **kwargs: P.kwargs) -> FlaskResponse:
            user = _user()
            if user is None:
                return jsonify({"error": "Sign in first"}), 401
            if user.must_change_password:
                return jsonify({"error": "Choose a password of your own first"}), 403
            if not user.role.includes(role):
                return jsonify({"error": f"This needs the role {role.value}"}), 403
            g.user = user
            g.session = request.cookies[COOKIE]
            return endpoint(*args, **kwargs)

        return guarded

    return decorate


@access_bp.errorhandler(_BadRequestError)
def _bad_request(error: _BadRequestError) -> FlaskResponse:
    return jsonify({"error": str(error)}), 400


@access_bp.errorhandler(RefusedError)
def _refused(error: RefusedError) -> FlaskResponse:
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
    """Return who is signed in, and whether anybody could sign in at all."""
    user = _user()
    return jsonify({"user": _shown(user) if user else None, "has_users": bool(_services().accounts.users())})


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
    reason = _text(body, "reason").strip()
    if len(reason) > _MAX_REASON:
        msg = f"The reason has at most {_MAX_REASON} characters"
        raise _BadRequestError(msg)
    changes = [Change(_text(entry, "file"), _text(entry, "name"), entry["before"], entry["after"]) for entry in entries]
    actor, session = g.user.name, g.session
    _services().editor.apply(
        changes, actor, reason, lambda database: Accounts.permit(database, actor, Role.EDITOR, session)
    )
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
    shown = [{**asdict(entry), "at": entry.at} for entry in entries[:_PAGE]]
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
