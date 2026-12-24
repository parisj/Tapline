"""The Model Context Protocol, so that Claude can work with Tapline. One address, plain JSON answers, no sessions.

Serves the version 2026-07-28, in which every request stands for itself, and the older ones that begin with
``initialize``. Both are answered without remembering anything between two requests.
https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from flask import Blueprint, Response, current_app, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from src.utils.logging import get_logger
from src.visualization.routes.access import ACCESS_KEY
from src.visualization.routes.integrity import integrity_of
from src.visualization.routes.metrics import has_older_results, summaries_of
from src.visualization.routes.pipeline import EXTENSION_KEY
from src.visualization.tools import INSTRUCTIONS, REFUSALS, Services, Tool, allowed

if TYPE_CHECKING:
    from src.access.accounts import Caller

logger = get_logger(__name__)

FlaskResponse = Response | tuple[Response, int] | tuple[str, int]

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER = {"name": "tapline", "title": "Tapline", "version": "0.1.0"}
_META = "io.modelcontextprotocol/"
_MAX_BYTES = 512 * 1024
_PARSE, _INVALID, _NO_METHOD, _BAD_PARAMS, _INTERNAL = -32700, -32600, -32601, -32602, -32603
_HEADER_MISMATCH, _UNSUPPORTED = -32020, -32022

mcp_bp = Blueprint("mcp", __name__)


class _ProtocolError(Exception):
    def __init__(self, code: int, message: str, status: int = 400, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.data = code, message, status, data


@mcp_bp.route("/mcp", methods=["GET", "DELETE"])
def no_stream() -> FlaskResponse:
    """There is nothing to listen to and no session to end."""
    response = jsonify({"error": "Send requests with POST"})
    response.headers["Allow"] = "POST"
    return response, 405


@mcp_bp.post("/mcp")
def endpoint() -> FlaskResponse:
    """Answer one request."""
    request.max_content_length = _MAX_BYTES
    if not _is_own_page(request.headers.get("Origin")):
        return _error(None, _INVALID, "This request comes from another website"), 403
    caller = _caller()
    if caller is None:
        response = _error(None, _INVALID, "A valid access key is needed. Create one in the dashboard under Account")
        response.headers["WWW-Authenticate"] = 'Bearer realm="Tapline"'
        return response, 401
    message_id: Any = None
    try:
        message = _message()
        message_id = message.get("id")
        if "id" not in message:
            return "", 202
        is_modern = _check_version(message)
        result = _answer(message["method"], message.get("params") or {}, caller, is_modern=is_modern)
    except _ProtocolError as error:
        return _error(message_id, error.code, error.message, error.data), error.status
    except RequestEntityTooLarge:
        return _error(None, _INVALID, f"A request has at most {_MAX_BYTES // 1024} KB"), 413
    except Exception:
        logger.exception("A request of an assistant failed")
        return _error(message_id, _INTERNAL, "The server reported an error, see its log"), 500
    if is_modern:
        result = {"resultType": "complete", **result, "_meta": {f"{_META}serverInfo": SERVER}}
    return jsonify({"jsonrpc": "2.0", "id": message_id, "result": result})


def _is_own_page(origin: str | None) -> bool:
    """Programs send no origin. A browser does, and only the dashboard's own page may ask from there.

    What really protects this address is the key, which no website has.
    """
    if not origin:
        return True
    try:
        return urlsplit(origin).netloc == request.host
    except ValueError:
        return False


def _caller() -> Caller | None:
    kind, _, key = request.headers.get("Authorization", "").partition(" ")
    if kind.lower() != "bearer" or not key.strip():
        return None
    return cast("Caller | None", current_app.extensions[ACCESS_KEY].accounts.caller_with_key(key.strip()))


def _message() -> dict[str, Any]:
    if not request.is_json:
        raise _ProtocolError(_INVALID, "Send JSON", 415)
    try:
        message = json.loads(request.get_data())
    except (ValueError, RecursionError) as error:
        raise _ProtocolError(_PARSE, "This is no JSON") from error
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        raise _ProtocolError(_INVALID, "This is no request of JSON-RPC 2.0")
    if "id" in message and (isinstance(message["id"], bool) or not isinstance(message["id"], int | str)):
        raise _ProtocolError(_INVALID, "The id must be a text or a whole number")
    if not isinstance(message.get("params") or {}, dict):
        raise _ProtocolError(_BAD_PARAMS, "params must be an object")
    return message


def _check_version(message: dict[str, Any]) -> bool:
    """Return whether the request follows the version without sessions, which describes itself in ``_meta``."""
    params = message.get("params") or {}
    meta = params.get("_meta")
    named = meta.get(f"{_META}protocolVersion") if isinstance(meta, dict) else None
    header = request.headers.get("MCP-Protocol-Version")
    if named is None or not isinstance(meta, dict):
        if header == MODERN:
            raise _ProtocolError(_BAD_PARAMS, f"_meta needs {_META}protocolVersion")
        if header and header not in LEGACY and message["method"] != "initialize":
            raise _unsupported(header)
        return False
    if header != named:
        raise _ProtocolError(_HEADER_MISMATCH, f"The header MCP-Protocol-Version is {header}, _meta says {named}")
    if named != MODERN:
        raise _unsupported(named)
    if not isinstance(meta.get(f"{_META}clientCapabilities"), dict):
        raise _ProtocolError(_BAD_PARAMS, f"_meta needs {_META}clientCapabilities")
    if request.headers.get("Mcp-Method") != message["method"]:
        raise _ProtocolError(_HEADER_MISMATCH, "The header Mcp-Method does not name the method of the request")
    if message["method"] == "tools/call" and _decoded(request.headers.get("Mcp-Name", "")) != params.get("name"):
        raise _ProtocolError(_HEADER_MISMATCH, "The header Mcp-Name does not name the tool of the request")
    return True


def _unsupported(version: str) -> _ProtocolError:
    data = {"supported": [MODERN, *LEGACY], "requested": version}
    return _ProtocolError(_UNSUPPORTED, "Unsupported protocol version", data=data)


def _decoded(value: str) -> str:
    if not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[9:-2], validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return value


def _answer(method: str, params: dict[str, Any], caller: Caller, *, is_modern: bool) -> dict[str, Any]:
    if method == "server/discover" and is_modern:
        return {
            "supportedVersions": [MODERN, *LEGACY],
            "capabilities": {"tools": {}},
            "instructions": INSTRUCTIONS,
            "ttlMs": 3_600_000,
            "cacheScope": "public",
        }
    if method == "initialize" and not is_modern:
        wanted = params.get("protocolVersion")
        return {
            "protocolVersion": wanted if wanted in LEGACY else LEGACY[0],
            "capabilities": {"tools": {}},
            "serverInfo": SERVER,
            "instructions": INSTRUCTIONS,
        }
    if method == "ping" and not is_modern:
        return {}
    code = current_app.extensions[ACCESS_KEY].code.is_enabled
    if method == "tools/list":
        tools = {"tools": [tool.described() for tool in allowed(caller, code=code)]}
        return {**tools, "ttlMs": 60_000, "cacheScope": "private"} if is_modern else tools
    if method == "tools/call":
        return _call(params, caller, allowed(caller, code=code))
    raise _ProtocolError(_NO_METHOD, f"Method not found: {method[:100]}", 404 if is_modern else 200)


def _call(params: dict[str, Any], caller: Caller, tools: list[Tool]) -> dict[str, Any]:
    tool = next((tool for tool in tools if tool.name == params.get("name")), None)
    if tool is None:
        raise _ProtocolError(_BAD_PARAMS, "There is no such tool, or your role does not allow it", 200)
    arguments = params.get("arguments") or {}
    problem = _problem(tool, arguments)
    if problem:
        return _text(problem, is_error=True)
    access = current_app.extensions[ACCESS_KEY]
    services = Services(
        access,
        current_app.extensions[EXTENSION_KEY],
        summaries_of,
        has_older_results,
        lambda: integrity_of(access.journal),
    )
    try:
        result = tool.call(services, caller, arguments)
    except REFUSALS as error:
        problems = getattr(error, "problems", {})
        return _text("\n".join([str(error), *(f"{name}: {text}" for name, text in problems.items())]), is_error=True)
    if isinstance(result, str):
        return _text(result)
    images = _take_images(result)
    answer = _text(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    answer["content"] += [{"type": "image", "data": image["png"], "mimeType": "image/png"} for image in images]
    return answer


def _take_images(result: Any) -> list[dict[str, Any]]:  # noqa: ANN401  what a tool returns
    """Send pictures as pictures. In the text only their names stay."""
    images: list[dict[str, Any]] = []
    for part in ("now", "changed"):
        found = result.get(part) if isinstance(result, dict) else None
        if isinstance(found, dict) and "images" in found:
            images += found["images"]
            found["images"] = [f"{image['file']}: {image['name']}" for image in found["images"]]
    return images


_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "object": dict}


def _problem(tool: Tool, arguments: Any) -> str | None:  # noqa: ANN401  checked here
    """Compare the arguments with the schema, as far as the schemas of the tools go."""
    if not isinstance(arguments, dict):
        return "The arguments must be an object"
    missing = [name for name in tool.required if name not in arguments]
    if missing:
        return f"Missing: {', '.join(missing)}"
    for name, value in arguments.items():
        rule = tool.properties.get(name)
        if rule is None:
            return f"{tool.name} has no argument {name}. It has {', '.join(tool.properties) or 'none'}"
        if not isinstance(value, _TYPES[rule["type"]]) or isinstance(value, bool):
            return f"{name} must be of the type {rule['type']}"
        if "enum" in rule and value not in rule["enum"]:
            return f"{name} must be one of {', '.join(rule['enum'])}"
        if isinstance(value, int) and not rule.get("minimum", value) <= value <= rule.get("maximum", value):
            return f"{name} must be from {rule['minimum']} to {rule['maximum']}"
        if isinstance(value, str) and any("\ud800" <= letter <= "\udfff" for letter in value):
            return f"{name} has characters that cannot be stored"
        if isinstance(value, str) and not rule.get("minLength", 0) <= len(value.strip()) <= rule.get(
            "maxLength", _MAX_BYTES
        ):
            return f"{name} must have {rule['minLength']} to {rule['maxLength']} characters"
    return None


def _text(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _error(message_id: Any, code: int, message: str, data: dict[str, Any] | None = None) -> Response:  # noqa: ANN401
    error = {"code": code, "message": message, **({"data": data} if data else {})}
    answer = {"jsonrpc": "2.0", "error": error, **({"id": message_id} if message_id is not None else {})}
    return jsonify(answer)
