"""The match runner: the finals format (sets of games, seat swaps, score per entrant), recorded under one folder and
resumable at any point (spec §7)."""
import asyncio
import json
import os
import pwd
import secrets
import subprocess
import time
from pathlib import Path

from referee.config import Config
from referee.emulator import Emulator
from referee.game import GameResult, GameSpec, ScreenSink, Seat, run_game
from referee.menus import available_matchups, start_state_path
from referee.player import configured_player
from referee.tape import TapeReader

GAMES_TO_WIN_SET = 3
ENTRANTS = ("claude", "chatgpt")  # the finals entrants: their mk.toml [players.*] keys
SIDES = ("P1", "P2")
FINALS_CHARACTERS = ("scorpion", "subzero")  # (P1's, P2's) in every finals game: P1 always plays Scorpion
SETS = ((1, "claude"), (2, "chatgpt"))  # (set_no, the entrant in seat P1); the other entrant is P2
DECIDER = {"game_id": "decider", "set_no": 3, "game_no": 1}  # its seats follow the coin flip
MATCH_FORMAT = 2  # match.json layout: 2 = scores and seats per entrant (seats swap between sets)


class EntrantError(ValueError):
    """The finals were given the wrong players."""


class MatchFormatError(ValueError):
    """A match.json this referee cannot continue."""


class ShotsRootError(ValueError):
    """The finals' screenshot root is not a shared folder both players can read."""


def _user_can_read(user: str, root: Path) -> bool:
    """Whether a run_as player's user can list and read the shots root (sudo -n -u <user> /bin/test -r -x)."""
    try:
        p = subprocess.run(["sudo", "-n", "-u", user, "/bin/test", "-r", str(root), "-a", "-x", str(root)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0


def verify_finals_shots_root(cfg: Config, match_dir: Path) -> None:
    """The finals (start and every resume) put the players' screenshots under a shared root ([dirs] shots, or
    MK_SHOTS_ROOT): set, an existing folder, outside the operator's home and the match folder (both private), and
    readable by each run_as player's user. Practice is not checked."""
    root = cfg.shots_root
    if root is None:
        raise ShotsRootError("the finals need a shared screenshot root ([dirs] shots in mk.toml, or MK_SHOTS_ROOT); "
                             "it is empty, which would put the players' screenshots beside the tapes, in the "
                             "operator-only match folder")
    root = Path(root).resolve()
    if not root.is_dir():
        raise ShotsRootError(f"the screenshot root {root} is not a folder (rules/RUNBOOK.md step 2 creates it)")
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    for private, what in ((home, "the operator's home folder"), (Path(match_dir).resolve(), "the match folder")):
        if root == private or root.is_relative_to(private):
            raise ShotsRootError(f"the screenshot root {root} is inside {what} ({private}), which the players "
                                 f"cannot read; use a shared folder such as /Users/Shared/mk-shots")
    for key in ENTRANTS:
        info = cfg.players.get(key)
        if info is not None and info.run_as and not _user_can_read(info.run_as, root):
            raise ShotsRootError(f"{info.run_as} ([players.{key}]) cannot read the screenshot root {root}")


def verify_finals_entrants(cfg: Config, claude_spec: str, chatgpt_spec: str) -> None:
    """The finals entrants are Claude's player and ChatGPT's, from the folders configured in mk.toml [players.*];
    the seats are derived per game (SETS, and the decider's coin flip). Dummies, other folders, the same player twice
    and swapped entrants are refused. Each finals player must run as its own local user (run_as): set for both, two
    different users, neither of them the operator who runs the referee, so neither player can read the other's folder
    or the referee's tapes."""
    problems = []
    operator = _operator()
    users = {}
    for key in ENTRANTS:
        info = cfg.players.get(key)
        if info is None:
            continue
        if not info.run_as:
            problems.append(f"[players.{key}] has no run_as; the finals need each player on its own user "
                            f"(rules/RUNBOOK.md)")
        elif info.run_as == operator:
            problems.append(f"[players.{key}] run_as is {info.run_as!r}, the operator's own user; "
                            f"the finals need a separate user")
        else:
            users[key] = info.run_as
    if len(users) == 2 and len(set(users.values())) == 1:
        problems.append(f"both finals players run as {next(iter(users.values()))!r}; they need two different users")
    specs = {"claude": claude_spec, "chatgpt": chatgpt_spec}
    for key in ENTRANTS:
        spec = specs[key]
        if key not in cfg.players:
            problems.append(f"mk.toml has no [players.{key}]")
            continue
        if spec.startswith("dummy:"):
            problems.append(f"{key} is a dummy ({spec}); the finals need {key}'s player")
            continue
        found = configured_player(spec, cfg)
        if found is None:
            problems.append(f"{key} {spec} is not a configured player folder; {key}'s is {cfg.players[key].dir}")
        elif found[0] != key:
            problems.append(f"{key} must be {key}'s player ({cfg.players[key].dir}), not {found[0]}'s ({spec})")
    if claude_spec == chatgpt_spec or (not claude_spec.startswith("dummy:") and configured_player(claude_spec, cfg)
                                       and configured_player(claude_spec, cfg) == configured_player(chatgpt_spec, cfg)):
        problems.append("the same player is given for both entrants")
    if problems:
        raise EntrantError("; ".join(dict.fromkeys(problems)))


def _operator() -> str:
    """The user running the referee."""
    return pwd.getpwuid(os.getuid()).pw_name


def _other(entrant: str) -> str:
    return ENTRANTS[1 - ENTRANTS.index(entrant)]


class MatchState:
    """What has been played, persisted as match.json. Games that are paused are listed, but only complete ones count.

    specs maps each entrant to its player spec. In the finals the entrants are "claude" and "chatgpt", and their
    seats change from set to set; in practice the entrants are the seats themselves ("P1", "P2"), which never
    change. Scores, winners and match.json are kept per entrant, never per seat."""

    def __init__(self, cfg: Config, kind: str, specs: dict[str, str], games: list[dict] | None = None,
                 practice: dict | None = None, decider_flip: dict | None = None):
        if kind not in ("finals", "practice"):
            raise ValueError(f"unknown match kind {kind!r}")
        self.cfg, self.kind = cfg, kind
        self.specs = dict(specs)
        if set(self.specs) != set(self.entrants):
            raise ValueError(f"{kind} entrants must be {', '.join(self.entrants)}, not {', '.join(self.specs)}")
        self.games: list[dict] = games or []
        self.practice = practice or {}  # games, p1_char, p2_char
        self.decider_flip = decider_flip  # {"p1": "claude" | "chatgpt", "drawn_at": epoch ms}, drawn once

    @property
    def entrants(self) -> tuple[str, str]:
        return ENTRANTS if self.kind == "finals" else SIDES

    # --- persistence ---------------------------------------------------------------------------------------------
    def to_json(self) -> dict:
        d = {"format": MATCH_FORMAT, "kind": self.kind, "entrants": self.specs, "games": self.games,
             "practice": self.practice}
        if self.decider_flip is not None:
            d["decider_flip"] = self.decider_flip
        return d

    def save(self, match_dir: Path) -> None:
        match_dir.mkdir(parents=True, exist_ok=True)
        tmp = match_dir / "match.json.tmp"
        tmp.write_text(json.dumps(self.to_json(), indent=1))
        os.replace(tmp, match_dir / "match.json")

    @classmethod
    def load(cls, cfg: Config, match_dir: Path) -> "MatchState":
        path = Path(match_dir) / "match.json"
        d = json.loads(path.read_text())
        if "entrants" in d:
            specs = d["entrants"]
        elif d.get("kind") == "practice":  # an older practice match: its entrants were its seats already
            specs = {"P1": d["p1_spec"], "P2": d["p2_spec"]}
        else:
            raise MatchFormatError(
                f"{path} is a finals match from an older referee, in which Claude was always P1 and scores were kept "
                f"per seat. Seats now swap between sets, so it cannot be continued: start a new match folder.")
        flip = d.get("decider_flip")
        if flip is not None and flip.get("p1") not in ENTRANTS:
            raise MatchFormatError(f"{path}: the decider's coin flip {flip!r} does not name the entrant in seat P1; "
                                   f"it cannot be continued: start a new match folder.")
        return cls(cfg, d["kind"], specs, d["games"], d.get("practice"), flip)

    # --- the schedule --------------------------------------------------------------------------------------------
    def _complete(self) -> list[dict]:
        return [g for g in self.games if g["status"] == "complete"]

    def _wins(self, set_no: int) -> tuple[int, int]:
        """Games won in set_no, per entrant (in self.entrants order)."""
        done = [g for g in self._complete() if g["set_no"] == set_no]
        return tuple(sum(g["winner"] == e for g in done) for e in self.entrants)  # type: ignore[return-value]

    def _set_winner(self, set_no: int) -> str | None:
        need = 1 if set_no == DECIDER["set_no"] else GAMES_TO_WIN_SET  # the decider is one game
        return next((e for e, w in zip(self.entrants, self._wins(set_no)) if w >= need), None)

    def _plan_next(self) -> dict | None:
        """The next game: its id, numbers, the entrant in each seat (p1, p2) and each seat's character."""
        done = self._complete()
        if self.kind == "practice":
            n = len(done) + 1
            if n > self.practice["games"]:
                return None
            return {"game_id": f"practice-{n}", "set_no": 1, "game_no": n, "p1": "P1", "p2": "P2",
                    "p1_char": self.practice["p1_char"], "p2_char": self.practice["p2_char"]}
        p1c, p2c = FINALS_CHARACTERS
        for set_no, p1 in SETS:
            if self._set_winner(set_no) is None:
                n = sum(g["set_no"] == set_no for g in done) + 1
                return {"game_id": f"set{set_no}-game{n}", "set_no": set_no, "game_no": n, "p1": p1, "p2": _other(p1),
                        "p1_char": p1c, "p2_char": p2c}
        if self._set_winner(1) != self._set_winner(2) and self._set_winner(DECIDER["set_no"]) is None:
            n = sum(g["set_no"] == DECIDER["set_no"] for g in done) + 1  # a winnerless decider is played again
            p1 = self.decider_flip["p1"] if self.decider_flip else None
            return {**DECIDER, "game_id": "decider" if n == 1 else f"decider-{n}", "game_no": n,
                    "p1": p1, "p2": _other(p1) if p1 else None, "p1_char": p1c, "p2_char": p2c}
        return None

    def needs_decider_flip(self) -> bool:
        plan = self._plan_next()
        return plan is not None and plan["set_no"] == DECIDER["set_no"] and self.decider_flip is None

    def draw_decider_flip(self) -> dict:
        """Flip the coin for the deciding game's seats, once: it names the entrant who is P1 (and so plays Scorpion);
        the other is P2 (Sub-Zero). It comes from the OS's secure random source."""
        if self.decider_flip is None:
            self.decider_flip = {"p1": ENTRANTS[secrets.randbelow(2)], "drawn_at": int(time.time() * 1000)}
        return self.decider_flip

    def _seat(self, entrant: str, side: str, character: str) -> Seat:
        spec = self.specs[entrant]
        if self.kind == "finals":
            return Seat(entrant, spec, character)
        found = configured_player(spec, self.cfg)
        name = found[0] if found else Path(spec).name  # practice: a copy of a player folder keeps its name
        return Seat(name if name in self.cfg.players else f"dummy-{side.lower()}", spec, character)

    def next_game(self) -> GameSpec | None:
        plan = self._plan_next()
        if plan is None:
            return None
        if plan["p1"] is None:
            raise RuntimeError("the decider's coin has not been flipped (draw_decider_flip, then save)")
        wins = dict(zip(self.entrants, self.score(plan["set_no"])["games_in_set"]))
        return GameSpec(
            game_id=plan["game_id"], set_no=plan["set_no"], game_no=plan["game_no"],
            p1=self._seat(plan["p1"], "P1", plan["p1_char"]), p2=self._seat(plan["p2"], "P2", plan["p2_char"]),
            start_state=start_state_path(self.cfg, plan["p1_char"], plan["p2_char"]),
            header_label=self.header_label(plan), score=(wins[plan["p1"]], wins[plan["p2"]]),  # in seat order
            decider_flip=self.decider_flip if plan["set_no"] == DECIDER["set_no"] else None)

    def score(self, set_no: int | None = None) -> dict:
        """Per entrant (in the order of "entrants"): sets won, and games won in set_no (default: the set being
        played, or the last one when over)."""
        if self.kind == "practice":
            return {"entrants": self.entrants, "sets": (0, 0), "games_in_set": self._wins(1)}
        sets = [self._set_winner(n) for n in (1, 2, 3)]
        if set_no is None:
            plan = self._plan_next()
            set_no = plan["set_no"] if plan else max((g["set_no"] for g in self._complete()), default=1)
        return {"entrants": self.entrants, "sets": tuple(sum(w == e for w in sets) for e in self.entrants),
                "games_in_set": self._wins(set_no)}

    def header_label(self, game: dict) -> str:
        if self.kind == "practice":
            return f"PRACTICE · GAME {game['game_no']}"
        if game["set_no"] == DECIDER["set_no"]:
            return "FINALS · DECIDER"
        return f"FINALS · SET {game['set_no']} · GAME {game['game_no']} · FIRST TO {GAMES_TO_WIN_SET}"

    def record(self, result: GameResult, spec: GameSpec | None = None) -> None:
        """Note a game's result, its winner as an entrant. A paused game is listed as paused (and played again); a
        complete one is final."""
        prior = next((g for g in self.games if g["game_id"] == result.game_id), None)
        if prior and prior["status"] == "complete":
            return  # a finished game is never rewritten
        plan = self._plan_next()
        if plan is None or plan["game_id"] != result.game_id:
            if spec is None or prior is None:
                raise ValueError(f"{result.game_id} is not the next game")
            plan = {k: prior[k] for k in ("game_id", "set_no", "game_no", "p1", "p2", "p1_char", "p2_char")}
        entry = {k: plan[k] for k in ("game_id", "set_no", "game_no", "p1", "p2", "p1_char", "p2_char")}
        if spec is not None and self.kind == "finals" and (spec.p1.player, spec.p2.player) != (entry["p1"], entry["p2"]):
            raise ValueError(f"{result.game_id}: seats {spec.p1.player}/{spec.p2.player} are not the planned "
                             f"{entry['p1']}/{entry['p2']}")
        winner = {"P1": entry["p1"], "P2": entry["p2"]}.get(result.winner)
        entry.update(status=result.status, winner=winner, winner_side=result.winner)
        if result.status == "paused":
            entry.update(paused_reason=result.paused_reason, paused_player=result.paused_player)
        self.games = [g for g in self.games if g["game_id"] != result.game_id] + [entry]

    def paused(self) -> dict | None:
        return next((g for g in self.games if g["status"] == "paused"), None)


async def run_match(cfg: Config, match_dir: Path, state: MatchState, screen: ScreenSink | None = None,
                    emu: Emulator | None = None) -> MatchState:
    """Play the games still to play, stopping at the first paused one. Game folders already on disk are used as
    they are: a finished one is read, an unfinished one is resumed, so this also continues an interrupted match.
    Pass emu to reuse an emulator (a process may hold only one); otherwise one is made and closed here."""
    match_dir = Path(match_dir)
    if state.kind == "finals":  # again on every resume: the folders in match.json must still be the approved ones
        verify_finals_entrants(cfg, state.specs["claude"], state.specs["chatgpt"])
        verify_finals_shots_root(cfg, match_dir)
    state.save(match_dir)
    os.chmod(match_dir, 0o700)  # the match folder holds the tapes: the operator's only
    own = emu is None
    emu = emu or Emulator(cfg)
    try:
        while True:
            if state.needs_decider_flip():  # drawn and saved before the decider's folder exists
                flip = state.draw_decider_flip()
                state.save(match_dir)
                print(f"decider coin flip: {flip['p1']} is P1 (Scorpion), {_other(flip['p1'])} is P2 (Sub-Zero)",
                      flush=True)
            spec = state.next_game()
            if spec is None:
                break
            game_dir = match_dir / spec.game_id
            reader = TapeReader(game_dir) if (game_dir / "meta.json").exists() else None
            if reader is not None and (done := reader.result()) is not None:
                result = GameResult(**done)
            else:
                result = await run_game(emu, spec, cfg, game_dir, screen, resume=reader is not None)
            state.record(result, spec)
            state.save(match_dir)
            if result.status == "paused":
                break
    finally:
        if own:
            emu.close()
    return state


async def resume_match(cfg: Config, match_dir: Path, screen: ScreenSink | None = None,
                       emu: Emulator | None = None) -> MatchState:
    """Continue a match folder from wherever it stopped (paused, killed or not yet started on the next game)."""
    state = MatchState.load(cfg, Path(match_dir))
    return await run_match(cfg, Path(match_dir), state, screen, emu)


def finals_state(cfg: Config, claude_spec: str, chatgpt_spec: str) -> MatchState:
    """The finals between the configured entrants; the seats are derived per game."""
    verify_finals_entrants(cfg, claude_spec, chatgpt_spec)
    return MatchState(cfg, "finals", {"claude": claude_spec, "chatgpt": chatgpt_spec})


def practice_state(cfg: Config, p1_spec: str, p2_spec: str, games: int, p1_char: str, p2_char: str) -> MatchState:
    """Any players, any number of games, but only a character pairing that has a start state."""
    pairs = available_matchups(cfg)
    if (p1_char, p2_char) not in pairs:
        listed = ", ".join(f"--p1-char {a} --p2-char {b}" for a, b in pairs) or "none (run: python -m referee boot)"
        raise ValueError(f"no start state for P1 {p1_char} vs P2 {p2_char}; available: {listed}")
    return MatchState(cfg, "practice", {"P1": p1_spec, "P2": p2_spec},
                      practice={"games": games, "p1_char": p1_char, "p2_char": p2_char})
