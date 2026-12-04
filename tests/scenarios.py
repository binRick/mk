"""Scripted fight scenarios for ROM tests: input scripts and helpers that run them from a start state."""
from referee.devtools import parse_script, run_script
from referee.facts import Phase, read_facts

# Frames from a start state (round-1 intro) until the game takes input: the fight goes live after 217.
FIGHT_READY = "220:-|-"

# Walk in, then four high punches; knock-back from the hits means P1 has to walk in again each time.
_WALK_IN_AND_PUNCH = "40:right|-;" + ";".join(["2:HP|-;10:-|-"] * 4)
# From the moment the fight is live, KOs an idle P2 in about 600 frames (and finishes him in a deciding
# round) and runs 1144 frames in all. Played twice from FIGHT_READY it wins round 1, then round 2 once
# round 2 goes live, and stops during the winner's pose, before the game resets the round counters.
ROUND_WIN_P1 = ";" + ";".join([_WALK_IN_AND_PUNCH] * 13)


def at(emu, state: bytes, script: str) -> bytes:
    """Load the state, run the script and return work RAM."""
    emu.load_state(state)
    run_script(emu, parse_script(script))
    return emu.ram()


def phase_trace(emu, state: bytes, script: str) -> list[Phase]:
    """Load the state, run the script and return the phase after each frame."""
    emu.load_state(state)
    phases: list[Phase] = []
    run_script(emu, parse_script(script), lambda _n: phases.append(read_facts(emu.ram()).phase))
    return phases
