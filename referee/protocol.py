"""Messages the referee sends to a player process (one JSON object per line)."""
from pathlib import Path

from referee.buttons import GAME_BUTTONS
from referee.config import Config
from referee.facts import Facts


def hello(player: str, side: str, character: str, cfg: Config) -> dict:
    return {
        "type": "hello",
        "player": player,
        "side": side,
        "character": character,
        "buttons": list(GAME_BUTTONS),
        "frames_per_decision": cfg.frames_per_decision,
        "answer_timeout_s": cfg.answer_timeout_s,
        "say_max_chars": cfg.say_max_chars,
    }


def decide(decision: int, game_id: str, set_no: int, game_no: int, round_no: int, side: str,
           character: str, screenshot: Path, facts: Facts, *, attempt: int = 1,
           last_retained_decision: int = 0) -> dict:
    """attempt: 1, plus one for each resume of this game. last_retained_decision: the decision the attempt went on
    from; decisions numbered above it in earlier attempts were asked but never completed, and are void."""
    return {
        "type": "decide",
        "decision": decision,
        "attempt": attempt,
        "last_retained_decision": last_retained_decision,
        "game_id": game_id,
        "set": set_no,
        "game": game_no,
        "round": round_no,
        "side": side,
        "character": character,
        "screenshot": str(Path(screenshot).absolute()),
        "facts": facts.to_json(),
    }


def game_over(game_id: str, winner: str | None) -> dict:
    return {"type": "game_over", "game_id": game_id, "winner": winner}


def bye() -> dict:
    return {"type": "bye"}
