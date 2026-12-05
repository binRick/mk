"""The match runner: the finals format (sets of games, side swaps, score), recorded under one folder and resumable
at any point (spec §7)."""
import asyncio
import json
import os
from dataclasses import asdict
from pathlib import Path

from referee.config import Config
from referee.emulator import Emulator
from referee.game import GameResult, GameSpec, ScreenSink, Seat, run_game
from referee.menus import start_state_path
from referee.tape import TapeReader

GAMES_TO_WIN_SET = 3
SETS = ((1, "scorpion", "subzero"), (2, "subzero", "scorpion"))  # (set_no, P1 character, P2 character)
DECIDER = {"game_id": "decider", "set_no": 3, "game_no": 1, "p1_char": "scorpion", "p2_char": "subzero"}
SIDES = ("P1", "P2")


class MatchState:
    """What has been played, persisted as match.json. Games that are paused are listed, but only complete ones count."""

    def __init__(self, cfg: Config, kind: str, p1_spec: str, p2_spec: str, games: list[dict] | None = None,
                 practice: dict | None = None):
        if kind not in ("finals", "practice"):
            raise ValueError(f"unknown match kind {kind!r}")
        self.cfg, self.kind, self.p1_spec, self.p2_spec = cfg, kind, p1_spec, p2_spec
        self.games: list[dict] = games or []
        self.practice = practice or {}  # games, p1_char, p2_char

    # --- persistence ---------------------------------------------------------------------------------------------
    def to_json(self) -> dict:
        return {"kind": self.kind, "p1_spec": self.p1_spec, "p2_spec": self.p2_spec, "games": self.games,
                "practice": self.practice}

    def save(self, match_dir: Path) -> None:
        match_dir.mkdir(parents=True, exist_ok=True)
        tmp = match_dir / "match.json.tmp"
        tmp.write_text(json.dumps(self.to_json(), indent=1))
        os.replace(tmp, match_dir / "match.json")

    @classmethod
    def load(cls, cfg: Config, match_dir: Path) -> "MatchState":
        d = json.loads((Path(match_dir) / "match.json").read_text())
        return cls(cfg, d["kind"], d["p1_spec"], d["p2_spec"], d["games"], d.get("practice"))

    # --- the schedule --------------------------------------------------------------------------------------------
    def _complete(self) -> list[dict]:
        return [g for g in self.games if g["status"] == "complete"]

    def _wins(self, set_no: int) -> tuple[int, int]:
        done = [g for g in self._complete() if g["set_no"] == set_no]
        return tuple(sum(g["winner"] == s for g in done) for s in SIDES)  # type: ignore[return-value]

    def _set_winner(self, set_no: int) -> str | None:
        need = 1 if set_no == DECIDER["set_no"] else GAMES_TO_WIN_SET  # the decider is one game
        return next((s for s, w in zip(SIDES, self._wins(set_no)) if w >= need), None)

    def _plan_next(self) -> dict | None:
        done = self._complete()
        if self.kind == "practice":
            n = len(done) + 1
            if n > self.practice["games"]:
                return None
            return {"game_id": f"practice-{n}", "set_no": 1, "game_no": n,
                    "p1_char": self.practice["p1_char"], "p2_char": self.practice["p2_char"]}
        for set_no, p1c, p2c in SETS:
            if self._set_winner(set_no) is None:
                n = sum(g["set_no"] == set_no for g in done) + 1
                return {"game_id": f"set{set_no}-game{n}", "set_no": set_no, "game_no": n, "p1_char": p1c, "p2_char": p2c}
        if self._set_winner(1) != self._set_winner(2) and self._set_winner(DECIDER["set_no"]) is None:
            n = sum(g["set_no"] == DECIDER["set_no"] for g in done) + 1  # a winnerless decider is played again
            return {**DECIDER, "game_id": "decider" if n == 1 else f"decider-{n}", "game_no": n}
        return None

    def _seat(self, side: str, spec: str, character: str) -> Seat:
        name = Path(spec).name
        return Seat(name if name in self.cfg.players else f"dummy-{side.lower()}", spec, character)

    def next_game(self) -> GameSpec | None:
        plan = self._plan_next()
        if plan is None:
            return None
        return GameSpec(
            game_id=plan["game_id"], set_no=plan["set_no"], game_no=plan["game_no"],
            p1=self._seat("P1", self.p1_spec, plan["p1_char"]), p2=self._seat("P2", self.p2_spec, plan["p2_char"]),
            start_state=start_state_path(self.cfg, plan["p1_char"], plan["p2_char"]),
            header_label=self.header_label(plan), score=self.score(plan["set_no"])["games_in_set"])

    def score(self, set_no: int | None = None) -> dict:
        """Sets won, and games won in set_no (default: the set being played, or the last one when over)."""
        if self.kind == "practice":
            return {"sets": (0, 0), "games_in_set": self._wins(1)}
        sets = [self._set_winner(n) for n in (1, 2, 3)]
        if set_no is None:
            plan = self._plan_next()
            set_no = plan["set_no"] if plan else max((g["set_no"] for g in self._complete()), default=1)
        return {"sets": tuple(sum(w == s for w in sets) for s in SIDES), "games_in_set": self._wins(set_no)}

    def header_label(self, game: dict) -> str:
        if self.kind == "practice":
            return f"PRACTICE · GAME {game['game_no']}"
        if game["set_no"] == DECIDER["set_no"]:
            return "FINALS · DECIDER"
        return f"FINALS · SET {game['set_no']} · GAME {game['game_no']} · FIRST TO {GAMES_TO_WIN_SET}"

    def record(self, result: GameResult, spec: GameSpec | None = None) -> None:
        """Note a game's result. A paused game is listed as paused (and played again); a complete one is final."""
        prior = next((g for g in self.games if g["game_id"] == result.game_id), None)
        if prior and prior["status"] == "complete":
            return  # a finished game is never rewritten
        if spec is None:
            plan = self._plan_next()
            if plan is None or plan["game_id"] != result.game_id:
                raise ValueError(f"{result.game_id} is not the next game")
            entry = dict(plan)
        else:
            entry = {"game_id": spec.game_id, "set_no": spec.set_no, "game_no": spec.game_no,
                     "p1_char": spec.p1.character, "p2_char": spec.p2.character}
        entry.update(status=result.status, winner=result.winner)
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
    state.save(match_dir)
    os.chmod(match_dir, 0o700)  # the match folder holds the tapes: the operator's only
    own = emu is None
    emu = emu or Emulator(cfg)
    try:
        while (spec := state.next_game()) is not None:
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


def finals_state(cfg: Config, p1_spec: str, p2_spec: str) -> MatchState:
    return MatchState(cfg, "finals", p1_spec, p2_spec)


def practice_state(cfg: Config, p1_spec: str, p2_spec: str, games: int, p1_char: str, p2_char: str) -> MatchState:
    return MatchState(cfg, "practice", p1_spec, p2_spec,
                      practice={"games": games, "p1_char": p1_char, "p2_char": p2_char})
