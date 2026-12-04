import pytest

from referee.facts import MAX_HEALTH, Phase, read_facts
from tests.scenarios import FIGHT_READY, ROUND_WIN_P1, at, phase_trace

pytestmark = pytest.mark.rom


def test_start_facts(emu, start_ss):
    f = read_facts(at(emu, start_ss, "240:-|-"))
    assert f.p1.health == f.p2.health == MAX_HEALTH
    assert f.p1.rounds_won == f.p2.rounds_won == 0
    assert f.p1.x < f.p2.x
    assert (f.p1.character, f.p2.character) == ("scorpion", "subzero")
    assert f.timer == 99 and f.phase == Phase.FIGHTING


def test_swapped_characters(emu, start_zs):
    f = read_facts(at(emu, start_zs, "240:-|-"))
    assert (f.p1.character, f.p2.character) == ("subzero", "scorpion")


def test_intro_then_fighting(emu, start_ss):
    phases = phase_trace(emu, start_ss, "600:-|-")
    assert phases[0] == Phase.INTRO
    assert Phase.FIGHTING in phases and phases.index(Phase.FIGHTING) > 0


def test_fight_ready_is_the_first_live_frames(emu, start_ss):
    phases = phase_trace(emu, start_ss, FIGHT_READY)
    assert phases[-1] == Phase.FIGHTING and Phase.INTRO in phases


def test_walk_right_moves_p1(emu, start_ss):
    a = read_facts(at(emu, start_ss, FIGHT_READY)).p1.x
    b = read_facts(at(emu, start_ss, FIGHT_READY + ";60:right|-")).p1.x
    assert b > a


def test_walk_left_moves_p2(emu, start_ss):
    a = read_facts(at(emu, start_ss, FIGHT_READY)).p2.x
    b = read_facts(at(emu, start_ss, FIGHT_READY + ";60:-|left")).p2.x
    assert b < a


def test_jump_lowers_y(emu, start_ss):
    ground = read_facts(at(emu, start_ss, FIGHT_READY))
    f = read_facts(at(emu, start_ss, FIGHT_READY + ";5:up|-;25:-|-"))
    assert f.p1.y < ground.p1.y and f.p2.y == ground.p2.y


def test_hits_lower_health(emu, start_ss):
    # A held HP punches once, at the start; walk in first, then tap it.
    f = read_facts(at(emu, start_ss, FIGHT_READY + ";70:right|-;2:HP|-;30:-|-"))
    assert f.p2.health < MAX_HEALTH and f.p1.health == MAX_HEALTH


def test_timer_counts_down(emu, start_ss):
    # The timer ticks every 33-41 frames, not every 60.
    a = read_facts(at(emu, start_ss, FIGHT_READY)).timer
    b = read_facts(at(emu, start_ss, FIGHT_READY + ";180:-|-")).timer
    assert a - b in (4, 5, 6)


def test_round_one_win_has_no_finish_him(emu, start_ss):
    # MK2 only says "FINISH HIM" in the round that decides the game.
    trace = phase_trace(emu, start_ss, FIGHT_READY + ROUND_WIN_P1)
    f = read_facts(emu.ram())
    assert f.p1.rounds_won == 1 and f.p2.rounds_won == 0
    assert Phase.ROUND_OVER in trace and Phase.FINISH_HIM not in trace and Phase.GAME_OVER not in trace


def test_deciding_round_win_passes_finish_him(emu, start_ss):
    trace = phase_trace(emu, start_ss, FIGHT_READY + ROUND_WIN_P1 + ROUND_WIN_P1)
    assert Phase.FINISH_HIM in trace
    assert trace.index(Phase.FINISH_HIM) < trace.index(Phase.GAME_OVER)
    assert read_facts(emu.ram()).p1.rounds_won == 2


def test_two_round_wins_is_game_over(emu, start_ss):
    at(emu, start_ss, FIGHT_READY + ROUND_WIN_P1 + ROUND_WIN_P1)
    assert read_facts(emu.ram()).phase == Phase.GAME_OVER


def test_p2_round_win(emu, start_ss):
    mirrored = ROUND_WIN_P1.replace("right|-", "-|left").replace("HP|-", "-|HP")
    f = read_facts(at(emu, start_ss, FIGHT_READY + mirrored))
    assert f.p2.rounds_won == 1 and f.p1.rounds_won == 0 and f.phase == Phase.ROUND_OVER
