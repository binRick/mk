import http.client
import json
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from referee.screen_server import QUEUE_MAX, Publisher, ScreenServer
from tests.test_screen_state import PNG, ask_answer, model, ok

HOLD = {"P1": {"BL"}, "P2": set()}


def publisher(tmp_path: Path):
    server = ScreenServer("127.0.0.1", 0, tmp_path)
    return Publisher(model(), server)


def read_events(url: str, count: int, timeout=5.0) -> list[dict]:
    host, port = url.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
    conn.request("GET", "/events")
    resp = conn.getresponse()
    assert resp.getheader("Content-Type") == "text/event-stream"
    events, cur = [], {}
    while len(events) < count:
        line = resp.fp.readline().decode().rstrip("\n")
        if line == "":
            if cur:
                events.append(cur)
                cur = {}
        elif not line.startswith(":"):
            k, _, v = line.partition(": ")
            cur[k] = v
    conn.close()
    return events


def test_publisher_never_blocks_without_clients(tmp_path):
    p = publisher(tmp_path)
    try:
        t = time.perf_counter()
        for i in range(5000):
            p.frame(i, PNG, i % 12, {})
        assert time.perf_counter() - t < 1.0
    finally:
        p.close()


def test_late_client_gets_current_state(tmp_path):
    p = publisher(tmp_path)
    try:
        ask_answer(p, 1, ok("A.", 1.0), ok("B.", 2.0))
        first = read_events(p.server.url, 1)[0]
        assert first["event"] == "state"
        assert json.loads(first["data"])["panels"]["left"]["current"]["say"] == "A."
    finally:
        p.close()


def test_client_receives_frame_events_after_state(tmp_path):
    p = publisher(tmp_path)
    try:
        got = []
        t = threading.Thread(target=lambda: got.extend(read_events(p.server.url, 3)))
        t.start()
        while not p.server.has_clients:
            time.sleep(0.01)
        time.sleep(0.1)
        p.frame(7, PNG, 2, HOLD)
        p.asked(1, 1000)
        t.join(5)
        assert [e["event"] for e in got] == ["state", "frame", "state"]
        frame = json.loads(got[1]["data"])
        assert frame["n"] == 7 and frame["frame_index"] == 2 and frame["holding"] == {"P1": ["BL"], "P2": []}
    finally:
        p.close()


def test_slow_client_drops_frames_not_referee(tmp_path):
    p = publisher(tmp_path)
    sock = socket.create_connection(("127.0.0.1", p.server.port))
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    sock.sendall(b"GET /events HTTP/1.1\r\nHost: x\r\n\r\n")  # and never reads
    try:
        while not p.server.has_clients:
            time.sleep(0.01)
        big = PNG * 20000
        t = time.perf_counter()
        for i in range(1000):
            p.frame(i, big, i % 12, HOLD)
        assert time.perf_counter() - t < 10.0  # generous: only a referee blocked on the socket would take this long
        assert all(len(c.events) <= QUEUE_MAX for c in p.server._clients)
    finally:
        sock.close()
        p.close()


def test_static_files_and_loopback_only(tmp_path):
    (tmp_path / "index.html").write_text("hi")
    p = publisher(tmp_path)
    try:
        host, port = p.server.url.removeprefix("http://").split(":")
        assert host == "127.0.0.1"
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.request("GET", "/index.html")
        assert conn.getresponse().read() == b"hi"
    finally:
        p.close()


def test_game_started_builds_a_model_for_the_game(tmp_path):
    p = publisher(tmp_path)
    try:
        seat = lambda player, ch: SimpleNamespace(player=player, spec="x", character=ch)
        spec = SimpleNamespace(header_label="PRACTICE", score=(0, 2), p1=seat("dummy-a", "subzero"), p2=seat("chatgpt", "scorpion"))
        p.players = {"chatgpt": SimpleNamespace(ai="CHATGPT", model="m", effort="low")}
        p.game_started(spec)
        s = p.model.state()
        assert s["header"]["label"] == "PRACTICE" and s["panels"]["left"]["ai"] == "DUMMY-A"
        assert s["panels"]["right"]["model"] == "m" and s["panels"]["right"]["games_won"] == 2
    finally:
        p.close()
