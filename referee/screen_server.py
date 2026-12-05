"""Live screen server: serves screen/ and pushes ScreenState to browsers over server-sent events.

Fire-and-forget: publishing never waits for a browser. Each client has a bounded queue; when it is full the oldest
frame events are dropped first.
"""
import base64
import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from referee.config import Config, PlayerInfo
from referee.player import Answer
from referee.screen_state import ScreenModel, SeatInfo

log = logging.getLogger(__name__)

QUEUE_MAX = 240
KEEPALIVE_S = 10.0


class _Client:
    def __init__(self):
        self.events: deque[tuple[str, str]] = deque()
        self.cond = threading.Condition()
        self.closed = False

    def push(self, kind: str, data: str) -> None:
        with self.cond:
            if len(self.events) >= QUEUE_MAX:
                for i, (k, _) in enumerate(self.events):
                    if k == "frame":
                        del self.events[i]
                        break
                else:
                    self.events.popleft()
            self.events.append((kind, data))
            self.cond.notify()

    def next(self, timeout: float) -> tuple[str, str] | None:
        with self.cond:
            if not self.events and not self.closed:
                self.cond.wait(timeout)
            return self.events.popleft() if self.events else None

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify()


class _Handler(SimpleHTTPRequestHandler):
    server: "_HTTPServer"

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path.split("?")[0] == "/events":
            self._events()
        else:
            super().do_GET()

    def _events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        client = _Client()
        self.server.add_client(client)  # registered before the snapshot, so nothing between them is missed
        try:
            snap = self.server.snapshot()
            if snap is not None:
                self._send("state", snap)
            while not client.closed:
                ev = client.next(KEEPALIVE_S)
                if ev is None:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                else:
                    self._send(*ev)
        except (OSError, ValueError):
            pass
        finally:
            self.server.remove_client(client)

    def _send(self, kind: str, data: str) -> None:
        self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode())
        self.wfile.flush()


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, server: "ScreenServer"):
        super().__init__(addr, handler)
        self._owner = server

    def add_client(self, c): self._owner._add(c)
    def remove_client(self, c): self._owner._remove(c)
    def snapshot(self): return self._owner._snapshot()


class ScreenServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, static_dir: Path = Path("screen"),
                 snapshot: Callable[[], str | None] | None = None):
        """snapshot returns the JSON of the latest full state; it is sent to each client as it connects."""
        self._clients: list[_Client] = []
        self._lock = threading.Lock()
        self._snapshot_fn = snapshot or (lambda: None)
        handler = partial(_Handler, directory=str(static_dir))
        self._httpd = _HTTPServer((host, port), handler, self)
        self.host, self.port = self._httpd.server_address[:2]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="screen-server", daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def set_snapshot(self, fn: Callable[[], str | None]) -> None:
        self._snapshot_fn = fn

    def _snapshot(self) -> str | None:
        try:
            return self._snapshot_fn()
        except Exception:
            log.exception("screen snapshot failed")
            return None

    def _add(self, c: _Client) -> None:
        with self._lock:
            self._clients.append(c)

    def _remove(self, c: _Client) -> None:
        with self._lock:
            if c in self._clients:
                self._clients.remove(c)

    @property
    def has_clients(self) -> bool:
        return bool(self._clients)

    def broadcast(self, kind: str, data: str) -> None:
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            c.push(kind, data)

    def stop(self) -> None:
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            c.close()
        self._httpd.shutdown()
        self._httpd.server_close()



def _seat_info(seat, side: str, players: dict[str, PlayerInfo]) -> SeatInfo:
    info = players.get(seat.player)
    if info is None:  # a dummy label
        return SeatInfo(seat.player.upper(), "dummy", "", side, seat.character)
    return SeatInfo(info.ai, info.model, info.effort, side, seat.character)


class Publisher:
    """A ScreenSink: feeds a ScreenModel and pushes what changes to the browsers. Every call returns at once.

    game_started(spec) is an extra, optional hook (run_game calls it when the sink has it) that starts a fresh model
    for the game, so the header, seats and stats are right for each game of a match.
    """

    def __init__(self, model: ScreenModel, server: ScreenServer, players: dict[str, PlayerInfo] | None = None,
                 fps: float = 60.0, mode: str = "live"):
        self.model, self.server = model, server
        self.players, self.fps, self.mode = players or {}, fps, mode
        self._lock = threading.Lock()
        self._match_start_ms: int | None = None
        server.set_snapshot(self._snapshot)

    def _snapshot(self) -> str:
        with self._lock:
            return json.dumps(self.model.state())

    def _push_state(self) -> None:
        if self.server.has_clients:
            self.server.broadcast("state", self._snapshot())

    def game_started(self, spec) -> None:
        with self._lock:
            self.model = ScreenModel(spec.header_label, spec.score, _seat_info(spec.p1, "P1", self.players),
                                     _seat_info(spec.p2, "P2", self.players), self.fps, self.mode,
                                     started_wall_ms=self._match_start_ms)
        self._push_state()

    def asked(self, decision: int, wall_ms: int) -> None:
        with self._lock:
            self.model.asked(decision, wall_ms)
            self._match_start_ms = self.model.started_wall_ms  # real time runs across the games of a match
        self._push_state()

    def answered(self, decision: int, answers: dict[str, Answer]) -> None:
        with self._lock:
            self.model.answered(decision, answers)
        self._push_state()

    def frame(self, n: int, png: bytes, frame_index: int | None, holding: dict[str, set]) -> None:
        with self._lock:
            self.model.frame(n, png, frame_index, holding)
        if self.server.has_clients:
            self.server.broadcast("frame", json.dumps({
                "n": n, "src": "data:image/png;base64," + base64.b64encode(png).decode(), "frame_index": frame_index,
                "holding": {s: sorted(holding.get(s, ())) for s in ("P1", "P2")}}))

    def skipped(self, n: int, png: bytes) -> None:
        self.frame(n, png, None, {})

    def close(self) -> None:
        self.server.stop()

    stop = close


def start_screen(cfg: Config) -> Publisher:
    """Start the live screen server on the configured host and port (127.0.0.1 by default)."""
    placeholder = SeatInfo("", "", "", "P1", ""), SeatInfo("", "", "", "P2", "")
    model = ScreenModel("", (0, 0), *placeholder, 60.0, "live")
    server = ScreenServer(cfg.screen_host, cfg.screen_port, cfg.root / "screen")
    return Publisher(model, server, cfg.players)
