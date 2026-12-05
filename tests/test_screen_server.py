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


def read_events(server, count: int, timeout=5.0) -> list[dict]:
    host, port = server.url.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
    conn.request("GET", f"/events?k={server.token}")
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
        first = read_events(p.server, 1)[0]
        assert first["event"] == "state"
        assert json.loads(first["data"])["panels"]["left"]["current"]["say"] == "A."
    finally:
        p.close()


def test_client_receives_frame_events_after_state(tmp_path):
    p = publisher(tmp_path)
    try:
        got = []
        t = threading.Thread(target=lambda: got.extend(read_events(p.server, 3)))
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
    sock.sendall(f"GET /events?k={p.server.token} HTTP/1.1\r\nHost: x\r\n\r\n".encode())  # and never reads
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
        conn.request("GET", f"/index.html?k={p.server.token}")
        assert conn.getresponse().read() == b"hi"
    finally:
        p.close()


def test_page_and_events_need_the_run_token(tmp_path):
    (tmp_path / "index.html").write_text("hi")
    (tmp_path / "screen.js").write_text("code")
    p = publisher(tmp_path)
    other = ScreenServer("127.0.0.1", 0, tmp_path)
    try:
        assert len(p.server.token) >= 20 and p.server.token != other.token  # random per run
        host, port = p.server.url.removeprefix("http://").split(":")

        def status(path):
            conn = http.client.HTTPConnection(host, int(port), timeout=5)
            conn.request("GET", path)
            r = conn.getresponse()
            r.read() if r.status != 200 or not path.startswith("/events") else None
            conn.close()
            return r.status

        for path in ("/", "/index.html", "/events", "/events?k=wrong", f"/index.html?k={other.token}"):
            assert status(path) == 403, path
        assert status("/screen.js") == 200  # the page's code is public; what it shows is not
        assert p.server.page_url().endswith(f"/index.html?k={p.server.token}")
        assert p.server.page_url("mode=capture").endswith(f"?k={p.server.token}&mode=capture")
        assert not p.server.has_clients
    finally:
        other.stop()
        p.close()


def test_practice_screen_takes_a_free_port_when_the_configured_one_is_busy(capsys, monkeypatch):
    import dataclasses

    import referee.__main__ as cli
    from referee.config import load_config

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    cfg = dataclasses.replace(load_config(), screen_port=busy.getsockname()[1])
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    try:
        screen = cli._screen(True, None, fallback=True)  # practice
        try:
            assert screen.server.port != cfg.screen_port
            assert f"screen: {screen.server.page_url()}" in capsys.readouterr().out and "?k=" in screen.server.page_url()
        finally:
            screen.close()
        free = cli._screen(True, 0)  # --port 0
        free.close()
        import pytest

        with pytest.raises(SystemExit):
            cli._screen(True, None, fallback=False)  # the finals keep the configured port or stop
    finally:
        busy.close()


def test_boot_writes_to_its_own_states_not_the_official_ones(tmp_path):
    import dataclasses

    from referee.config import load_config
    from referee.menus import available_matchups, boot_state_path, start_state_path

    cfg = dataclasses.replace(load_config(), states_dir=tmp_path / "mine", start_states_dir=tmp_path / "official")
    assert boot_state_path(cfg, "scorpion", "subzero").parent == tmp_path / "mine"
    assert start_state_path(cfg, "scorpion", "subzero").parent == tmp_path / "official"
    assert available_matchups(cfg) == []
    (tmp_path / "official").mkdir()
    (tmp_path / "official" / "start-subzero-scorpion.state").write_bytes(b"s")
    assert available_matchups(cfg) == [("subzero", "scorpion")]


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


def test_the_left_panel_is_each_game_s_p1_as_the_seats_swap(tmp_path):
    import dataclasses

    from referee.config import load_config
    from referee.game import GameResult
    from referee.match import finals_state

    cfg = load_config()
    players = {k: dataclasses.replace(p, dir=cfg.root / "players" / k, run_as=f"mk{k}") for k, p in cfg.players.items()}
    s = finals_state(dataclasses.replace(cfg, players=players), "players/claude", "players/chatgpt")
    p = publisher(tmp_path)
    p.players = cfg.players
    try:
        for _ in range(3):  # Claude (P1) wins set 1
            g = s.next_game()
            s.record(GameResult(g.game_id, "complete", "P1", ["P1", "P1"], 1, None, None), g)
        g = s.next_game()
        p.game_started(g)
        st = p.model.state()["panels"]
        assert (st["left"]["ai"], st["left"]["side"], st["left"]["character"]) == (cfg.players["chatgpt"].ai, "P1", "scorpion")
        assert (st["right"]["ai"], st["right"]["side"], st["right"]["games_won"]) == (cfg.players["claude"].ai, "P2", 0)
    finally:
        p.close()
