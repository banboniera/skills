"""Meter sandboxed pi-native calls without exposing the host's provider credentials."""

from __future__ import annotations

import json
import secrets
import socketserver
import subprocess
import tempfile
import threading
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from decimal import MAX_PREC, Decimal, InvalidOperation, localcontext
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

MODELS = "/v1/pi/models"
STREAM = "/v1/pi/stream"
MIN_OUTPUT_TOKENS = 1024
MAX_REQUEST_BYTES = 16 * 1024 * 1024
# Option values billed at the catalog's base rates. A premium service tier or 1h
# cache writes bill above them, so the reservation could not bound the request.
BASE_PRICING = {
    "serviceTier": (None, "none", "default"),
    "cacheRetention": (None, "none", "short"),
}
STARTUP_SECONDS = 30
STREAM_SECONDS = 3600


def _amount(value: object) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None  # The catalog or usage event gave no numeric value.
    return amount if amount.is_finite() and amount >= 0 else None


@dataclass(frozen=True)
class Price:
    write: Decimal
    output: Decimal
    max_tokens: int

    @classmethod
    def of(cls, catalog_model: dict) -> Price | None:
        cost = catalog_model.get("cost")
        max_tokens = catalog_model.get("maxTokens")
        if not isinstance(cost, dict) or type(max_tokens) is not int or max_tokens <= 0:
            return None
        rates = [
            _amount(cost.get(key, default))
            for key, default in (
                ("input", None),
                ("cacheWrite", 0),
                ("cacheRead", 0),
                ("output", None),
            )
        ]
        if None in rates:
            return None
        input_rate, cache_write, cache_read, output = rates
        with localcontext(prec=MAX_PREC):
            worst = max(input_rate, cache_write, cache_read)
            return cls(worst.scaleb(-6), output.scaleb(-6), max_tokens)


class Grant:
    def __init__(self, cap: Decimal, models: Collection[str] = ()) -> None:
        if not cap.is_finite() or cap < 0:
            msg = "a grant needs a nonnegative finite cap"
            raise ValueError(msg)
        self.cap = cap
        # The exact provider/id models the plan approved; the bearer reaches no other.
        self.models = frozenset(models)
        self.spent = Decimal(0)
        self._reserved = Decimal(0)
        self._pending = 0
        self._closed = False
        self._changed = threading.Condition()

    def reserve(
        self, price: Price | None, request_bytes: int, wanted_tokens: int
    ) -> tuple[Decimal, int] | None:
        # A zero cap admits nothing, not even a model the catalog lists as free:
        # `check` relies on it to start omp without any inference.
        if price is None or wanted_tokens <= 0 or self.cap <= 0:
            return None
        wanted = min(wanted_tokens, price.max_tokens)
        # A previous cache hit cannot predict the next rate. Charge the worst
        # input rate without rounding available funds up to the admission limit.
        with self._changed, localcontext(prec=MAX_PREC):
            input_cost = request_bytes * price.write
            room = self.cap - self.spent - self._reserved - input_cost
            if self._closed or room < 0:
                return None
            tokens = (
                wanted if wanted * price.output <= room else int(room // price.output)
            )
            if tokens < min(MIN_OUTPUT_TOKENS, wanted):
                return None
            held = input_cost + tokens * price.output
            self._reserved += held
            self._pending += 1
            return held, tokens

    def settle(self, held: Decimal, reported: Decimal | None) -> None:
        with self._changed, localcontext(prec=MAX_PREC):
            self._reserved -= held
            self._pending -= 1
            if reported is None or reported > held:
                self._closed = (
                    True  # Never admit more calls on a grant whose bound failed.
                )
            self.spent += held if reported is None else reported
            self._changed.notify_all()

    def revoke(self) -> Decimal:
        with self._changed:
            self._closed = True
            self._changed.wait_for(lambda: not self._pending)
            return self.spent


def _final_event(body: str) -> dict:
    final = {}
    for line in body.splitlines():
        if line.startswith("data:") and line[5:].strip() != "[DONE]":
            try:
                event = json.loads(line[5:], parse_float=Decimal)
            except json.JSONDecodeError:
                continue  # Non-JSON SSE data is not a usage event.
            if isinstance(event, dict) and event.get("type") in {"done", "error"}:
                final = event
    return final


def stream_usage(body: str) -> tuple[Decimal | None, dict | None]:
    final = _final_event(body)
    message = final.get("message") or final.get("error")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return None, None
    cost = usage.get("cost")
    total = _amount(cost.get("total")) if isinstance(cost, dict) else None
    counts = {key: usage.get(key) for key in ("input", "cacheRead", "cacheWrite")}
    if final["type"] != "done" or not all(
        type(count) is int and count >= 0 for count in counts.values()
    ):
        return total, None
    return total, counts


class _Stdio:
    def __init__(self, log: Path, resources: ExitStack) -> None:
        output = resources.enter_context(log.open("a", encoding="utf-8"))
        self._process = resources.enter_context(
            subprocess.Popen(
                ["omp", "auth-gateway", "stdio"],
                cwd=tempfile.gettempdir(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=output,
                text=True,
                encoding="utf-8",
            )
        )
        self._changed = threading.Condition()
        self._write_lock = threading.Lock()
        self._ready = False
        self._closed = False
        self._next_id = 0
        self._pending: dict[int, dict | None] = {}
        self._reader = threading.Thread(target=self._read, daemon=True)
        resources.callback(self._stop)
        self._reader.start()
        with self._changed:
            self._changed.wait_for(lambda: self._ready or self._closed, STARTUP_SECONDS)
            if not self._ready or self._closed:
                msg = f"omp auth-gateway stdio did not become ready; see {log}"
                raise RuntimeError(msg)

    def _read(self) -> None:
        stdout = self._process.stdout
        if stdout is None:
            msg = "omp auth-gateway requires a stdout pipe"
            raise RuntimeError(msg)
        try:
            for line in stdout:
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue  # Stdio protocol messages are JSON, not startup chatter.
                if isinstance(message, dict):
                    with self._changed:
                        if message.get("ready") is True:
                            self._ready = True
                        elif message.get("id") in self._pending:
                            self._pending[message["id"]] = message
                        self._changed.notify_all()
        finally:
            with self._changed:
                self._closed = True
                self._changed.notify_all()

    def _stop(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
        self._process.wait()
        self._reader.join()

    def call(self, path: str, body: dict | None = None) -> dict:
        stdin = self._process.stdin
        if stdin is None:
            msg = "omp auth-gateway requires a stdin pipe"
            raise RuntimeError(msg)
        with self._changed:
            self._next_id += 1
            request_id = self._next_id
            self._pending[request_id] = None
        request = {"id": request_id, "path": path}
        if body is not None:
            request["body"] = body
        try:
            with self._write_lock:
                stdin.write(json.dumps(request) + "\n")
                stdin.flush()
        except BrokenPipeError:
            with self._changed:
                self._closed = True
                self._changed.notify_all()
        with self._changed:
            self._changed.wait_for(
                lambda: self._closed or self._pending[request_id] is not None,
                STARTUP_SECONDS if path == MODELS else STREAM_SECONDS,
            )
            answer = self._pending.pop(request_id)
        return answer or {
            "status": HTTPStatus.BAD_GATEWAY,
            "body": {"error": "omp auth-gateway did not reply"},
        }


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    timeout = STARTUP_SECONDS


class Gateway:
    def __init__(self, socket: Path, log: Path) -> None:
        self.socket = socket
        self.log = log
        self._resources = ExitStack()
        self._grants: dict[str, Grant] = {}
        self._lock = threading.Lock()

    def __enter__(self) -> Self:
        with ExitStack() as resources:
            self._stdio = _Stdio(self.log, resources)
            answer = self._stdio.call(MODELS)
            catalog = answer.get("body")
            if (
                answer.get("status") != HTTPStatus.OK
                or not isinstance(catalog, dict)
                or not isinstance(catalog.get("models"), list)
            ):
                msg = (
                    f"omp auth-gateway did not provide a model catalog; see {self.log}"
                )
                raise RuntimeError(msg)
            self._catalog = catalog
            self._prices = {
                f"{model['provider']}/{model['id']}": Price.of(model)
                for model in catalog["models"]
                if isinstance(model, dict)
                and isinstance(model.get("provider"), str)
                and isinstance(model.get("id"), str)
            }
            server = resources.enter_context(_Server(str(self.socket), self._handler()))
            resources.callback(self.socket.unlink, missing_ok=True)
            self.socket.chmod(0o600)
            worker = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            )
            worker.start()
            resources.callback(worker.join)
            resources.callback(server.shutdown)
            self._resources = resources.pop_all()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._resources.close()

    def priced(self, model: str) -> bool:
        """Whether the host catalog prices `model` (exact provider/id)."""
        return self._prices.get(model) is not None

    def issue(self, cap: Decimal, models: Collection[str]) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._grants[token] = Grant(cap, models)
        return token

    def revoke(self, token: str) -> Decimal:
        with self._lock:
            grant = self._grants.pop(token)
        return grant.revoke()

    @staticmethod
    def models_yml(providers: Sequence[str], port: int, token: str) -> str:
        return json.dumps(
            {
                "providers": {
                    name: {
                        "baseUrl": f"http://127.0.0.1:{port}",
                        "apiKey": token,
                        "transport": "pi-native",
                    }
                    for name in providers
                }
            },
            indent=2,
        )

    def _handler(self):
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            timeout = STARTUP_SECONDS

            def do_GET(self) -> None:
                gateway._serve(self)

            def do_POST(self) -> None:
                gateway._serve(self)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return  # No sandbox-controlled paths or headers in the gateway log.

        return Handler

    def _serve(self, handler: BaseHTTPRequestHandler) -> None:
        scheme, _, token = handler.headers.get("Authorization", "").partition(" ")
        with self._lock:
            grant = self._grants.get(token)
        if scheme.lower() != "bearer" or grant is None:
            _error(handler, HTTPStatus.UNAUTHORIZED, "unknown or revoked trial bearer")
            return
        path = handler.path.partition("?")[0]
        if handler.command == "GET" and path == MODELS:
            served = [
                model
                for model in self._catalog["models"]
                if isinstance(model, dict)
                and f"{model.get('provider')}/{model.get('id')}" in grant.models
            ]
            _reply(handler, HTTPStatus.OK, {**self._catalog, "models": served})
        elif handler.command == "POST" and path == STREAM:
            self._stream(handler, grant)
        else:
            _error(handler, HTTPStatus.NOT_FOUND, "unsupported gateway route")

    def _stream(self, handler: BaseHTTPRequestHandler, grant: Grant) -> None:
        received = _read_body(handler)
        if isinstance(received, HTTPStatus):
            _error(handler, received, received.phrase)
            return
        size, body = received
        model = body.get("model") or body.get("modelId")
        if not isinstance(model, str) or model not in grant.models:
            _error(
                handler, HTTPStatus.FORBIDDEN, "model is not approved for this trial"
            )
            return
        price = self._prices.get(model)
        if price is None:
            _error(handler, HTTPStatus.FORBIDDEN, "model has no trusted catalog price")
            return
        options = body.get("options")
        options = options if isinstance(options, dict) else {}
        if premium := [
            f"{key}={options[key]!r}"
            for key, allowed in BASE_PRICING.items()
            if options.get(key) not in allowed
        ]:
            _error(
                handler,
                HTTPStatus.FORBIDDEN,
                f"{', '.join(premium)} bills above the catalog's base rates",
            )
            return
        wanted = options.get("maxTokens")
        if type(wanted) is not int or wanted <= 0:
            wanted = price.max_tokens
        # Measure both the received bytes and the canonical outbound JSON so
        # that normalization (notably escaping Unicode) cannot lower the hold.
        body.pop("modelId", None)
        body["model"] = model
        body["options"] = options
        options["maxTokens"] = min(wanted, price.max_tokens)
        size = max(size, len(json.dumps(body)))
        reservation = grant.reserve(price, size, wanted)
        if reservation is None:
            _error(
                handler,
                HTTPStatus.PAYMENT_REQUIRED,
                "trial grant is closed or has insufficient budget",
            )
            return
        held, tokens = reservation
        cost = None
        try:
            options["maxTokens"] = tokens
            answer = self._stdio.call(STREAM, body)
            response = answer.get("body")
            if isinstance(response, str):
                cost, _ = stream_usage(response)
        finally:
            grant.settle(held, cost)
        _reply(handler, answer["status"], response)


def _read_body(handler: BaseHTTPRequestHandler) -> tuple[int, dict] | HTTPStatus:
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        return HTTPStatus.BAD_REQUEST
    if length > MAX_REQUEST_BYTES:
        return HTTPStatus.CONTENT_TOO_LARGE
    if length <= 0 or handler.headers.get("Transfer-Encoding"):
        return HTTPStatus.BAD_REQUEST
    raw = handler.rfile.read(length)
    if len(raw) != length:
        return HTTPStatus.BAD_REQUEST
    try:
        value = json.loads(raw)
    except ValueError, RecursionError:
        return HTTPStatus.BAD_REQUEST
    return (length, value) if isinstance(value, dict) else HTTPStatus.BAD_REQUEST


def _error(handler: BaseHTTPRequestHandler, status: HTTPStatus, message: str) -> None:
    _reply(handler, status, {"error": message})


def _reply(handler: BaseHTTPRequestHandler, status: int, body: object) -> None:
    if isinstance(body, str):
        data, content_type = body.encode(), "text/event-stream"
    else:
        data, content_type = json.dumps(body).encode(), "application/json"
    with suppress(ConnectionError):  # The trial may end before receiving the reply.
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
