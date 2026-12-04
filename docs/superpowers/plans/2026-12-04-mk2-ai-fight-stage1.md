# MK2 AI Fight, Stage 1: Referee, Screen and Replay. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the referee, rules, player workspaces, practice runner, live match screen (direction A) and replay-to-video for the MK2 AI fight. Prove it with a full dummy-vs-dummy game, watched live on the screen, then replayed to a video whose frames hash the same as the live run.

**Architecture:** A Python package `referee` hosts the Snes9x libretro core through `ctypes` and runs the game one frame at a time. Every 12 frames it asks two player subprocesses (JSON lines over stdin/stdout) for their next 12 frames of buttons, and it logs everything to a tape. The `screen/` web page is a pure renderer of a `ScreenState` JSON object. Live, the referee pushes it over server-sent events. For video, Playwright drives the same page frame by frame. `replay` re-runs a tape deterministically to verify frame hashes and render an MP4 with ffmpeg.

**Tech Stack:** Python 3.12 via `uv`, `ctypes`, `asyncio`, numpy, Pillow, pytest; Playwright for Python using the installed Google Chrome (`channel="chrome"`); ffmpeg; plain HTML/CSS/ES modules; `node --test` for the screen's pure helpers.

**Spec:** `docs/superpowers/specs/2026-12-04-mk2-ai-fight-design.md`. Read it before any task. Section numbers below (§) refer to it.

## Global Constraints

- Work on a branch: `git checkout -b stage1` before Task 1. The repo has no commits yet.
- Python ≥ 3.12, managed by `uv` (`uv init`, `uv add`, `uv run`). Never the system Python 3.9.
- ROM: `~/Downloads/Mortal Kombat II (U) (V1.1).zip` holds `Mortal Kombat II (U) (V1.1).smc`. Strip the 512-byte copier header when `len(data) % 1024 == 512`. The headerless SHA-1 must be `f6aa5291759e982ea249c4b76f729ca2f4ab1cf4`, or refuse to run. Never copy the ROM into the repo.
- Core: `https://buildbot.libretro.com/nightly/apple/osx/arm64/latest/snes9x_libretro.dylib.zip` goes into `cores/`. **Already fetched by the user on 2026-12-04:** `cores/snes9x_libretro.dylib`, 3,006,440 bytes, SHA-1 `47fae4d34f91098d202aefc4daa208e578ced86f`. Put that SHA-1 in `mk.toml`. The referee refuses a core with a different SHA-1. Don't download it again: "latest" changes every night, and replays depend on this exact build.
- `.gitignore`: `*.smc`, `*.sfc`, `*.state`, `*.state.z`, `cores/`, `states/`, `tapes/`, `renders/`, `.superpowers/`, `.venv/`, `__pycache__/`, `node_modules/`.
- Rules constants: 12 frames per decision. 20 s answer limit. A player is *down* after 10 failures in a row, a process exit, or an `error` reply of `usage_limit`/`auth`/`unavailable`. `say` is one sentence of at most 200 characters.
- Button names: `up down left right HP LP HK LK BL`. SNES mapping: Y = HP, B = LP, X = HK, A = LK, L = BL. Directions are raw pad directions.
- Format: Claude is always P1. In set 1 P1 is Scorpion and P2 is Sub-Zero. In set 2 P1 is Sub-Zero and P2 is Scorpion. A game is first to 2 rounds, a set is first to 3 games, and the finals are always 2 sets. At 1–1 in sets, play one deciding game with set 1's characters.
- Screen: 16:9, designed at 1920×1080. Scorpion `#ff8a2a` and Sub-Zero `#4ea8ff`. Colour follows the character. The left panel is P1 (Claude) and the right panel is P2 (ChatGPT).
- Video: rendered frame by frame (never a real-time screen recording) at 1920×1080, with the game audio muxed in.
- The screen must never block, slow or change the referee. Publishing is fire-and-forget.
- Stage 1 makes no model calls. Only dummy players run. Every step that uses the AIs waits for the user's go-ahead (§10a).
- One libretro core per process. Cores keep global state. Tests share one session-scoped emulator and restore states between tests.
- Pytest markers: `rom` (needs ROM and core; skipped if either is missing) and `video` (needs Chrome and ffmpeg).

## Review Focus

1. **A player prints non-protocol lines to stdout or floods stderr** (CLI banners, debug prints). That decision is *broken* for that player only. The referee never crashes, and never deadlocks on a full pipe, because stderr is drained to a log file. Test: Task 7, `test_noisy_player_is_broken_not_fatal`.
2. **A player's command is missing or exits during start-up.** The game pauses as *down*, naming the player, before any decision is asked. It never starts a game against a dead player. Test: Task 9, `test_missing_player_command_pauses_before_first_decision`.
3. **The screen tab is never opened, closed mid-game or opened late.** Referee throughput doesn't change, and a late page gets the full current state at once. Test: Task 11, `test_publisher_never_blocks_without_clients` and `test_late_client_gets_current_state`.
4. **The referee is killed mid-decision** (question logged, answers not). Resume carries on from the last completed decision, with no duplicate or missing decision numbers in the effective chain. Test: Task 10, `test_resume_after_kill_mid_decision`.
5. **Disk fills over a finals from per-decision savestates.** States are stored zlib-compressed. When a game completes they're pruned to the start, every 50th decision and the last 16, and rollback and resume still work. Test: Task 8, `test_prune_keeps_rollback_window`.

---

## File Structure

```
mk/
  pyproject.toml          uv project, deps, pytest markers
  mk.toml                 config (no secrets): rom, core, rules constants, players, paths, screen, video
  .gitignore
  README.md               how to run each command
  scripts/fetch-core.sh   download + unzip core into cores/, print SHA-1
  referee/
    __main__.py           CLI: doctor, boot, shot, ramsearch, practice, match, resume, strip-sentences, workspace
    config.py             Config dataclass from mk.toml
    rom.py                load_rom
    libretro.py           ctypes binding (Core)
    emulator.py           Emulator: frames, inputs by game button names, RAM, states, audio, PNG
    buttons.py            button names ↔ joypad masks, validate_reply
    protocol.py           message builders
    devtools.py           shot + RAM search
    menus.py              boot_to_fight → start states
    mk2_ram.toml          RAM addresses (data, filled in Task 6)
    facts.py              Facts, Phase, read_facts
    player.py             PlayerProcess (asyncio subprocess, JSON lines)
    dummies.py            dummy players: python -m referee.dummies
    tape.py               TapeWriter, TapeReader, strip_sentences
    game.py               run_game: the decision loop
    match.py              format state machine, run_match, resume_match
    screen_state.py       ScreenModel → ScreenState dicts (shared by live and replay)
    screen_server.py      static + SSE server, Publisher
    workspaces.py         make_workspace
  screen/
    index.html  screen.css  screen.js  render.mjs  model.mjs  controller.mjs
    fixtures/decision6.json
    tests/model.test.mjs
  replay/
    __main__.py           CLI: verify, render
    rerun.py              rerun, verify
    video.py              render_video
  rules/  RULES.md  BRIEF-player.md  BRIEF-audit.md  RUNBOOK.md  SIGNOFF.md
  players/claude/.gitkeep  players/chatgpt/.gitkeep
  tests/                  pytest, one file per module
```

**Player convention (fixed here, used by every later stage):** a player is a folder containing an executable `run`. The referee starts it with `cwd` set to that folder and no arguments. Dummies are named `dummy:<kind>[:<n>]` instead of a folder, where `n` is the seed for `random`, the decision to crash on for `crash`, or the number of broken decisions for `broken` (default: all). The same spec may be given for both sides, which is self-play.

---

### Task 1: Project skeleton, config and ROM loader

**Files:**
- Create: `pyproject.toml`, `mk.toml`, `.gitignore`, `referee/__init__.py`, `referee/config.py`, `referee/rom.py`, `referee/__main__.py` (with only `doctor` for now), `players/claude/.gitkeep`, `players/chatgpt/.gitkeep`
- Test: `tests/test_rom.py`, `tests/test_config.py`, `tests/conftest.py`

**Interfaces:**
- Produces:
  - `load_config(path: Path = Path("mk.toml")) -> Config`. Config is a frozen dataclass with `rom_path: Path` (expanded `~`), `rom_sha1: str`, `core_path: Path`, `core_sha1: str`, `frames_per_decision: int`, `answer_timeout_s: float`, `down_after_failures: int`, `say_max_chars: int`, `states_dir`, `tapes_dir`, `renders_dir: Path`, `players: dict[str, PlayerInfo]` (`PlayerInfo(ai: str, model: str, effort: str, dir: Path)` keyed `"claude"`/`"chatgpt"`), `screen_host: str`, `screen_port: int`, `video_width: int`, `video_height: int`, and `root: Path` (the directory of mk.toml; relative paths resolve against it).
  - `load_rom(path: Path, expected_sha1: str) -> RomImage`. `RomImage(name: str, data: bytes, sha1: str, had_copier_header: bool)`. Accepts a `.zip` (uses the single `.smc`/`.sfc` member) or a bare `.smc`/`.sfc`. Raises `RomError` with a message naming the expected and actual SHA-1.
  - `tests/conftest.py`: the `rom`/`video` markers, auto-skipped when the ROM, core, Chrome or ffmpeg is missing.

- [ ] **Step 1: Set up the project.** `uv init --package --name mk-referee` (then flatten it to the layout above), `uv add numpy pillow`, `uv add --dev pytest pytest-asyncio`. Write `mk.toml` with the values from Global Constraints (`core.sha1 = ""` until Task 2), `[players.claude] ai="CLAUDE" model="claude-opus-5-5" effort="low" dir="players/claude"`, `[players.chatgpt] ai="CHATGPT" model="gpt-6.2-astra" effort="low" dir="players/chatgpt"`, `[screen] host="127.0.0.1" port=8765`, `[video] width=1920 height=1080`. Write `.gitignore`.
- [ ] **Step 2: Write the failing tests.**

```python
def test_strips_copier_header_and_checks_hash(tmp_path):
    body = bytes(range(256)) * 4096          # 1 MiB, headerless
    z = make_zip(tmp_path / "g.zip", "Game (U).smc", b"\0" * 512 + body)
    rom = load_rom(z, hashlib.sha1(body).hexdigest())
    assert rom.data == body and rom.had_copier_header and rom.name == "Game (U).smc"

def test_wrong_hash_names_both(tmp_path):
    z = make_zip(tmp_path / "g.zip", "x.sfc", b"abc" * 1000)
    with pytest.raises(RomError, match="expected 0000.*got [0-9a-f]{40}"):
        load_rom(z, "0" * 40)

def test_zip_without_rom_member_fails(tmp_path): ...   # RomError("no .smc/.sfc in zip")

@pytest.mark.rom
def test_real_rom_matches_spec(cfg):
    rom = load_rom(cfg.rom_path, cfg.rom_sha1)
    assert rom.sha1 == "f6aa5291759e982ea249c4b76f729ca2f4ab1cf4" and len(rom.data) == 3145728

def test_config_resolves_relative_paths(): cfg = load_config(); assert cfg.core_path.is_absolute() and cfg.frames_per_decision == 12 and cfg.answer_timeout_s == 20
```

- [ ] **Step 3:** Run `uv run pytest tests/test_rom.py tests/test_config.py -v`. Expected: FAIL (import errors).
- [ ] **Step 4:** Implement `config.py` (stdlib `tomllib`) and `rom.py` (stdlib `zipfile`, `hashlib`). `python -m referee doctor` prints one line per check (Python version, ROM hash, core file present and its SHA-1 matching, `ffmpeg` on PATH, Chrome at `/Applications/Google Chrome.app`) and exits 1 if any fails.
- [ ] **Step 5:** Run the tests again. Expected: PASS. Run `uv run python -m referee doctor`. Expected: the ROM line is OK, and the core line FAILS (no core yet).
- [ ] **Step 6: Commit.** `git add -A && git commit -m "feat: project skeleton, config, ROM loader"`

---

### Task 2: Core download and the libretro emulator host

**Files:**
- Create: `referee/libretro.py`, `referee/emulator.py` (`scripts/fetch-core.sh` already exists; commit it in this task)
- Modify: `mk.toml` (set `core.sha1`)
- Test: `tests/test_emulator.py`

**Interfaces:**
- Consumes: `Config`, `load_rom`.
- Produces:
  - `Core(dylib: Path, system_dir: Path)` with `load_game(rom: RomImage) -> None`, `run() -> None` (one frame), `set_input(port: int, mask: int) -> None` (libretro joypad id bits: B0 Y1 SELECT2 START3 UP4 DOWN5 LEFT6 RIGHT7 A8 X9 L10 R11), `last_frame -> RawFrame(width, height, pitch, pixel_format, data)`, `take_audio() -> bytes` (interleaved int16 stereo since the last call), `ram() -> bytes` (copy of `RETRO_MEMORY_SYSTEM_RAM`, 131072 bytes), `serialize() -> bytes`, `unserialize(data: bytes) -> None`, `av_info -> AVInfo(fps: float, sample_rate: float, base_width: int, base_height: int)`, `close()`.
  - `Emulator(cfg: Config)`: verifies the ROM and core SHA-1 (raises `EmulatorError`) and loads the game. It has `step(p1: Iterable[str], p2: Iterable[str]) -> str` (game button names, runs one frame, returns the frame hash), `step_raw(mask_p1: int, mask_p2: int) -> str` (for menus: START/SELECT), `frame_rgb() -> bytes` (rgb24, `width*height*3`), `frame_png() -> bytes`, `ram() -> bytes`, `save_state() -> bytes`, `load_state(b: bytes) -> None`, `take_audio() -> bytes`, and `frame_count: int`, `width`, `height`, `fps`, `sample_rate`.
  - Frame hash = `hashlib.sha1(frame_rgb()).hexdigest()[:16]`, used everywhere.
  - Session fixture `emu` in `tests/conftest.py` (marker `rom`).

- [ ] **Step 1: The core is already here.** `scripts/fetch-core.sh` exists, and the user ran it on 2026-12-04 (see Global Constraints). Check `shasum -a 1 cores/snes9x_libretro.dylib` = `47fae4d34f91098d202aefc4daa208e578ced86f` and set `core.sha1` in `mk.toml`. Only run the script again if the file is missing, and if you do, record the new SHA-1 and say so in the commit message. *If Claude Code's auto mode refuses to load the dylib, stop and ask the user.*
- [ ] **Step 2: Write the failing tests.**

```python
pytestmark = pytest.mark.rom
def test_geometry_and_timing(emu):
    assert (emu.width, emu.height) == (256, 224) and 59.9 < emu.fps < 60.2 and emu.sample_rate > 30000
def test_ram_is_128k(emu): assert len(emu.ram()) == 131072
def test_same_inputs_same_frames(emu):
    s = emu.save_state(); script = scripted_inputs(seed=3, frames=600)
    a = [emu.step(p1, p2) for p1, p2 in script]; emu.load_state(s)
    b = [emu.step(p1, p2) for p1, p2 in script]
    assert a == b and len(set(a)) > 50
def test_audio_flows(emu): emu.take_audio(); [emu.step((), ()) for _ in range(60)]; assert len(emu.take_audio()) > 4 * 30000 * 0.9
def test_wrong_core_hash_refused(cfg_with_bad_core_sha1): with pytest.raises(EmulatorError, match="core"): Emulator(cfg_with_bad_core_sha1)
def test_png_roundtrip(emu): img = Image.open(io.BytesIO(emu.frame_png())); assert img.size == (256, 224)
```

- [ ] **Step 3:** Run `uv run pytest tests/test_emulator.py -v`. Expected: FAIL.
- [ ] **Step 4:** Implement `libretro.py`. Set the environment callback before `retro_init`. Handle `SET_PIXEL_FORMAT` (10: accept what the core asks for, XRGB8888 or RGB565, and record it), `GET_SYSTEM_DIRECTORY` (9) and `GET_SAVE_DIRECTORY` (31) (point both at `cores/system` and keep the buffer alive), and `GET_CAN_DUPE` (3: answer false, so every frame is delivered). Answer false to everything else. Keep every ctypes callback object referenced on the instance. Pass the ROM as data (`retro_game_info.data`). In `emulator.py`, convert frames to rgb24 with numpy and encode PNGs with Pillow. Write the measured `fps`, `sample_rate`, pixel format and compressed state size into the commit message, because later tasks rely on them.
- [ ] **Step 5:** Run the tests. Expected: PASS. `doctor` now passes every check.
- [ ] **Step 6: Commit.** `git commit -m "feat: snes9x libretro host with deterministic stepping"`

---

### Task 3: Buttons, reply validation and protocol messages

**Files:**
- Create: `referee/buttons.py`, `referee/protocol.py`
- Test: `tests/test_buttons.py`, `tests/test_protocol.py`

**Interfaces:**
- Produces:
  - `GAME_BUTTONS = ("up","down","left","right","HP","LP","HK","LK","BL")` and `to_mask(buttons: Iterable[str]) -> int` (Y=HP, B=LP, X=HK, A=LK, L=BL; directions to UP/DOWN/LEFT/RIGHT).
  - `Reply(decision: int, frames: tuple[frozenset[str], ...], say: str)`.
  - `validate_reply(raw: dict, expected_decision: int, n_frames: int = 12, say_max: int = 200) -> tuple[Reply | None, str | None]` returns `(reply, None)`, or `(None, reason)` where the reason is a short machine-readable string such as `"frames:count"`, `"frames:unknown:XX"`, `"frames:opposite"`, `"say:empty"`, `"say:too_long"`, `"say:multi_sentence"`, `"decision:mismatch"` or `"shape"`.
  - `is_one_sentence(s: str) -> bool`: no newline, and no match for `r'[.!?]["”’)\]]*\s+\S'`.
  - `protocol.hello(player: str, side: str, character: str, cfg: Config) -> dict`, `protocol.decide(decision: int, game_id: str, set_no: int, game_no: int, round_no: int, side: str, character: str, screenshot: Path, facts: Facts) -> dict`, `protocol.game_over(game_id: str, winner: str | None) -> dict`, `protocol.bye() -> dict`. The exact shapes are in Task 15's RULES.md and must match.

- [ ] **Step 1: Write the failing tests** (pure, no ROM):

```python
def test_mapping(): assert to_mask(["HP"]) == 1 << 1 and to_mask(["LP"]) == 1 << 0 and to_mask(["HK"]) == 1 << 9 and to_mask(["LK"]) == 1 << 8 and to_mask(["BL"]) == 1 << 10 and to_mask(["down","BL"]) == (1 << 5) | (1 << 10)
def test_valid(): r, e = validate_reply({"decision": 6, "frames": [["down","BL"]]*6 + [["down","HP"]]*6, "say": "Crouch-block, then uppercut."}, 6); assert e is None and r.frames[0] == frozenset({"down","BL"})
@pytest.mark.parametrize("raw,reason", [
  ({"decision": 6, "frames": [[]]*11, "say": "x."}, "frames:count"),
  ({"decision": 6, "frames": [["KICK"]]*12, "say": "x."}, "frames:unknown:KICK"),
  ({"decision": 6, "frames": [["left","right"]]*12, "say": "x."}, "frames:opposite"),
  ({"decision": 6, "frames": [[]]*12, "say": ""}, "say:empty"),
  ({"decision": 6, "frames": [[]]*12, "say": "a" * 201}, "say:too_long"),
  ({"decision": 6, "frames": [[]]*12, "say": "Block. Then punch."}, "say:multi_sentence"),
  ({"decision": 5, "frames": [[]]*12, "say": "x."}, "decision:mismatch"),
  ("not a dict", "shape")])
def test_broken(raw, reason): assert validate_reply(raw, 6) == (None, reason)
def test_decide_message_shape(sample_facts): m = protocol.decide(6, "set1-game2", 1, 2, 1, "P1", "scorpion", Path("/t/frames/000006.png"), sample_facts); assert m["type"] == "decide" and m["facts"]["p2"]["health"] == sample_facts.p2.health
```

- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS. (`sample_facts` builds a `Facts` by hand. Task 3 may define `Facts`/`Fighter`/`Phase` in `facts.py` as plain dataclasses early, and Task 6 adds `read_facts`.)
- [ ] **Step 5: Commit.** `git commit -m "feat: button mapping, reply validation, protocol messages"`

**Facts types (defined here, filled from RAM in Task 6):** `Phase(str, Enum): INTRO, FIGHTING, FINISH_HIM, ROUND_OVER, GAME_OVER` (values lower-case, e.g. `"finish_him"`). `Fighter(health: int, x: int, y: int | None, rounds_won: int, character: str)`. `Facts(timer: int, phase: Phase, p1: Fighter, p2: Fighter)` with `to_json() -> dict` shaped `{"timer": 97, "phase": "fighting", "p1": {...}, "p2": {...}}`. `accepts_input(phase) -> bool` is true for FIGHTING and FINISH_HIM.

---

### Task 4: Dev tools: screenshots and RAM search

**Files:**
- Create: `referee/devtools.py`. Modify: `referee/__main__.py` (`shot`, `ramsearch`).
- Test: `tests/test_devtools.py`

**Interfaces:**
- Produces:
  - `InputScript` is a list of `(frames: int, p1: list[str], p2: list[str])` segments, parsed from text like `"60:right|-;10:HP|-;30:-|left"` (`-` = no buttons, `+` joins buttons) by `parse_script(s: str) -> InputScript`. Raw menu buttons `START`/`SELECT` are allowed in scripts.
  - `run_script(emu: Emulator, script: InputScript, on_frame: Callable[[int], None] | None = None) -> None`.
  - `RamSearch(emu)` with `snapshot(label: str)` and `candidates(rule: str, width: int = 1) -> list[tuple[int, list[int]]]`. Rules: `"dec"`, `"inc"`, `"same"`, `"changed"` and `"eq:<n>"`, each across consecutive snapshots, for 8- and 16-bit little-endian values. It returns addresses as WRAM offsets (`7E:xxxx` = offset `xxxx`, `7F:xxxx` = `0x10000 + xxxx`) with their value history.
  - CLI: `python -m referee shot --state S --script "..." --every 30 --out DIR` (PNG dumps) and `python -m referee ramsearch --state S --steps "label:script;..." --rule dec --width 1`.

- [ ] **Step 1:** Write failing tests for `parse_script` (round trip, `+`, `-`, errors on bad names) and for `RamSearch.candidates` on a fake emulator object whose `ram()` returns crafted byte arrays (a byte that goes 161→150→140 is found by `dec`, a 16-bit value 0x0100→0x00F0 is found with `width=2`, and a constant byte is found by `same` but not `dec`).
- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement (numpy diffing over the whole 128 KB). **Step 4:** Run. PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: input scripts, screenshot dumps and RAM search dev tools"`

---

### Task 5: Boot to the fight, start states for both match-ups

**Files:**
- Create: `referee/menus.py`. Modify: `referee/__main__.py` (`boot`).
- Test: `tests/test_menus.py`

**Interfaces:**
- Consumes: `Emulator`, `parse_script`, `run_script`.
- Produces: `BOOT_SCRIPTS: dict[tuple[str, str], str]` keyed `("scorpion","subzero")` and `("subzero","scorpion")`, holding the full input script from power-on. `boot_to_fight(emu: Emulator, p1: str, p2: str) -> bytes` (a savestate). `start_state_path(cfg, p1, p2) -> Path` = `states/start-<p1>-<p2>.state`. CLI: `python -m referee boot` writes both and prints their SHA-1s.

- [ ] **Step 1: Explore.** Use `shot --every 15` from power-on to find the menu path: title, then two-player versus (P2 presses START to join), then the character select cursor moves to Scorpion for P1 and Sub-Zero for P2 (and the reverse for set 2), then the fight intro. Keep the screenshots in `renders/boot/` (git-ignored). The start state is taken during the round-1 intro, at a fixed frame count after the last select press. The referee skips intro frames itself (Task 9), so it doesn't need to land exactly on "FIGHT".
- [ ] **Step 2: Write the failing tests.**

```python
pytestmark = pytest.mark.rom
def test_boot_is_deterministic(emu): assert sha(boot_to_fight(emu, "scorpion", "subzero")) == sha(boot_to_fight(emu, "scorpion", "subzero"))
def test_both_matchups_differ(emu): assert sha(boot_to_fight(emu, "scorpion", "subzero")) != sha(boot_to_fight(emu, "subzero", "scorpion"))
def test_boot_lands_in_a_fight_screen(emu, tmp_path):
    emu.load_state(boot_to_fight(emu, "scorpion", "subzero")); [emu.step((), ()) for _ in range(240)]
    (tmp_path / "fight.png").write_bytes(emu.frame_png())   # a reviewer looks at this image: Scorpion left, Sub-Zero right, health bars full
```

  Task 6 adds facts-based assertions (characters, full health) to this file.
- [ ] **Step 3:** Run. FAIL. **Step 4:** Implement the scripts found in Step 1. **Step 5:** Run. PASS. Open the saved PNGs for both match-ups and check the characters by eye. Note what you saw in the commit message.
- [ ] **Step 6: Commit.** `git commit -m "feat: scripted boot to Scorpion vs Sub-Zero start states"`

---

### Task 6: RAM map and facts

**Files:**
- Create: `referee/mk2_ram.toml`. Modify: `referee/facts.py` (add `read_facts`).
- Test: `tests/test_facts_rom.py`; extend `tests/test_menus.py`

**Interfaces:**
- Produces: `RamMap` loaded by `load_ram_map(path=Path(__file__).parent / "mk2_ram.toml")`. Each entry has `offset`, `width` (1 or 2), `encoding` (`"bin"` or `"bcd"`) and an optional `map` (raw value → name, for characters and phase). `read_facts(ram: bytes, ram_map: RamMap | None = None) -> Facts`. `MAX_HEALTH: int`, read from the start state and recorded in the toml.
- Required entries: `p1_health`, `p2_health`, `p1_x`, `p2_x`, `p1_y`/`p2_y` (optional, may be absent), `p1_rounds`, `p2_rounds`, `timer` (watch for BCD: 99 may be stored as `0x99`), `p1_char`, `p2_char`, and either a `phase` byte with a value map, or a documented rule in `read_facts` that derives the phase from the other fields plus at most two extra bytes.

- [ ] **Step 1: Find the addresses** with `ramsearch` from `states/start-scorpion-subzero.state`:
  - **Health:** P2 walks left and spams HP. Look for `dec` candidates where only the hit player's value drops. Both start at the same value, around 161 (0xA1). Seed the search with published MK2 SNES Pro Action Replay infinite-health codes if you can find them.
  - **x:** P1 holds right, then left, giving `inc` then `dec`.
  - **Timer:** it drops once every ~60 frames during FIGHTING.
  - **Rounds won:** script P1 to win a round (spam HP while walking in), and look for a 0→1 change.
  - **Characters:** compare the two start states.
  - **Phase:** compare snapshots taken in the intro, while fighting, at "FINISH HIM", after the round and after the game.
- [ ] **Step 2: Write the failing tests** (scenario scripts run from the start states; no binary fixtures):

```python
pytestmark = pytest.mark.rom
def test_start_facts(emu, start_ss):
    f = read_facts(at(emu, start_ss, "240:-|-"))
    assert f.p1.health == f.p2.health == MAX_HEALTH and f.p1.rounds_won == f.p2.rounds_won == 0 and f.p1.x < f.p2.x
    assert (f.p1.character, f.p2.character) == ("scorpion", "subzero")
def test_swapped_characters(emu, start_zs): f = read_facts(at(emu, start_zs, "240:-|-")); assert (f.p1.character, f.p2.character) == ("subzero", "scorpion")
def test_intro_then_fighting(emu, start_ss): phases = phase_trace(emu, start_ss, "600:-|-"); assert phases[0] == Phase.INTRO and Phase.FIGHTING in phases and phases.index(Phase.FIGHTING) > 0
def test_walk_right_moves_p1(emu, start_ss): a = read_facts(at(emu, start_ss, FIGHT_READY)).p1.x; b = read_facts(at(emu, start_ss, FIGHT_READY + ";60:right|-")).p1.x; assert b > a
def test_hits_lower_health(emu, start_ss): f = read_facts(at(emu, start_ss, FIGHT_READY + ";400:right+HP|-")); assert f.p2.health < MAX_HEALTH and f.p1.health == MAX_HEALTH
def test_timer_counts_down(emu, start_ss): a = read_facts(at(emu, start_ss, FIGHT_READY)).timer; b = read_facts(at(emu, start_ss, FIGHT_READY + ";180:-|-")).timer; assert a - b in (2, 3, 4)
def test_round_win_passes_finish_him(emu, start_ss): trace = phase_trace(emu, start_ss, FIGHT_READY + ROUND_WIN_P1); assert Phase.FINISH_HIM in trace and read_facts(emu.ram()).p1.rounds_won == 1
def test_two_round_wins_is_game_over(emu, start_ss): at(emu, start_ss, FIGHT_READY + ROUND_WIN_P1 + ROUND_WIN_P1); assert read_facts(emu.ram()).phase == Phase.GAME_OVER
```

  `FIGHT_READY` (frames of intro) and `ROUND_WIN_P1` (an input script that reliably KOs an idle P2) are constants you find in Step 1 and put in `tests/scenarios.py`. In `test_menus.py`, add facts checks for both start states.
- [ ] **Step 3:** Run. FAIL. **Step 4:** Fill in `mk2_ram.toml` and implement `read_facts`. **Step 5:** Run. PASS. **Step 6:** Spot-check against the screen: dump 5 PNGs across a round next to `read_facts` output, and confirm the health bars and timer agree.
- [ ] **Step 7: Commit.** `git commit -m "feat: MK2 RAM map and facts reader"`

---

### Task 7: Player processes and dummy players

**Files:**
- Create: `referee/player.py`, `referee/dummies.py`
- Test: `tests/test_player.py` (pytest-asyncio, no ROM)

**Interfaces:**
- Consumes: `validate_reply`, `protocol.*`.
- Produces:
  - `Answer(status: Literal["ok","late","broken","down"], reply: Reply | None, raw: str | None, error: str | None, seconds: float, discarded: list[str])`.
  - `PlayerProcess(name: str, side: str, cmd: list[str], cwd: Path, log_path: Path)` with `async start(hello: dict) -> None` (raises `PlayerDown(reason)` if the command isn't found or the process exits within 2 s), `async ask(message: dict, timeout_s: float) -> Answer`, `async notify(message: dict) -> None`, `async stop() -> None`, `alive: bool`.
  - `player_command(spec: str, cfg: Config) -> tuple[list[str], Path]` turns a player spec into its command and cwd. `"dummy:random:7"` becomes `[sys.executable, "-m", "referee.dummies", "--kind", "random", "--seed", "7"]` with cwd = repo root. `"players/claude"` becomes `["./run"]` with cwd = that folder.
  - Dummy kinds: `idle` (12 empty frames, `say` "Standing still."), `random` (seeded combos of directions + one attack or BL), `tape` (`--tape DIR --side P1|P2` replays that side's applied buttons), and test-only `slow` (sleeps 25 s), `broken` (`--n N`: bad JSON for the first N decisions, then valid idle replies; default all), `crash` (`--at N`: exits on decision N), `noisy` (prints a banner line and 1 MB to stderr before each valid reply) and `down` (replies `{"decision": n, "error": "usage_limit", "detail": "test"}`).
- Behaviour: one background reader task per player parses stdout lines. A line that isn't JSON is logged and counts toward the current decision as *broken*. A reply whose `decision` isn't the current one is put in `discarded` and never applied. stderr is drained continuously into `log_path`. A process exit, or an `error` in `{usage_limit, auth, unavailable}`, gives status `down`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_ok_reply(cfg): a = await ask_once("dummy:idle"); assert a.status == "ok" and len(a.reply.frames) == 12
async def test_slow_is_late_and_its_reply_is_not_applied_later(cfg):
    p = await started("dummy:slow"); a = await p.ask(decide(1), timeout_s=1); assert a.status == "late"
    b = await p.ask(decide(2), timeout_s=30); assert b.status in ("ok", "late") and all(json.loads(d)["decision"] == 1 for d in b.discarded)
async def test_broken_json_is_broken(cfg): assert (await ask_once("dummy:broken")).status == "broken"
async def test_noisy_player_is_broken_not_fatal(cfg): p = await started("dummy:noisy"); a = await p.ask(decide(1), 20); b = await p.ask(decide(2), 20); assert a.status == "broken" and p.alive and log_size(p) > 1_000_000
async def test_crash_is_down(cfg): p = await started("dummy:crash", at=2); await p.ask(decide(1), 20); assert (await p.ask(decide(2), 20)).status == "down"
async def test_error_reply_is_down(cfg): assert (await ask_once("dummy:down")).status == "down"
async def test_missing_command_raises_on_start(tmp_path): with pytest.raises(PlayerDown): await PlayerProcess("x", "P1", ["/nonexistent/run"], tmp_path, tmp_path / "l").start({})
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement (`asyncio.create_subprocess_exec`; `asyncio.wait_for` on a per-decision future that the reader resolves). **Step 4:** Run. PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: player subprocess protocol and dummy players"`

---

### Task 8: Tapes

**Files:**
- Create: `referee/tape.py`
- Test: `tests/test_tape.py` (no ROM)

**Interfaces:**
- Produces:
  - Game folder layout: `meta.json`, `start.state`, `records.jsonl` (the spec's `decisions.jsonl`, renamed because it also holds skip, rollback and pause records), `frames/NNNNNN.png`, `states/NNNNNN.state.z` (zlib), `result.json`.
  - Record types in `records.jsonl` (one JSON object per line, field `type`):
    - `{"type":"skip","frames":n,"frame_hashes":[...]}`: frames run without asking (no buttons).
    - `{"type":"decision","decision":d,"frame_start":n,"facts":{...},"screenshot":"frames/000006.png","screenshot_sha1":"...","wall_asked":t,"answers":{"P1":{...},"P2":{...}},"applied":{"P1":[[...]x12],"P2":[[...]x12]},"frame_hashes":[12 hashes],"wall_done":t}`. Each answer is `{status, seconds, raw, say, reason, discarded}`.
    - `{"type":"rollback","to_decision":k,"reason":"..."}`.
    - `{"type":"pause","reason":"...","player":"P2"}` and `{"type":"resume","wall":t}`.
  - `TapeWriter(game_dir: Path, meta: dict)` with `write_start_state(b)`, `write_screenshot(decision, png) -> str`, `append(record: dict)` (fsync per line), `write_state(decision, b)`, `write_result(result: dict)` and `prune_states(keep_every: int = 50, keep_last: int = 16)`.
  - `TapeReader(game_dir: Path)` with `meta`, `start_state()`, `effective_records() -> list[dict]` (applies rollbacks: drops every decision and skip after `to_decision`'s record; drops a trailing decision that has no `frame_hashes`), `last_completed_decision() -> int` (0 if none), `state_at(decision) -> bytes | None` (`state_at(0)` is the start state) and `result()`.
  - `strip_sentences(src: Path, dst: Path) -> None` copies a game folder with every `say` and `raw` blanked to `""`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_effective_chain_applies_rollback(tmp_path): w = writer(tmp_path); add(w, "skip", "d1", "d2", "d3", "d4", "rollback:2", "d3", "d4"); assert [r.get("decision") for r in TapeReader(tmp_path).effective_records()] == [None, 1, 2, 3, 4]
def test_incomplete_last_decision_dropped(tmp_path): ...  # a "decision" line without frame_hashes at the end is ignored; last_completed_decision() is the one before
def test_strip_sentences(tmp_path): ...  # every say and raw is "", everything else byte-identical, frames/ copied
def test_prune_keeps_rollback_window(tmp_path):
    w = writer(tmp_path); [w.write_state(d, bytes([d % 256]) * 1000) for d in range(1, 131)]; w.prune_states()
    kept = sorted(int(p.stem.split(".")[0]) for p in (tmp_path / "states").iterdir())
    assert kept == [50, 100] + list(range(115, 131)) and TapeReader(tmp_path).state_at(120) is not None
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: tape writer/reader with rollback and pruning"`

---

### Task 9: The game runner (decision loop)

**Files:**
- Create: `referee/game.py`
- Test: `tests/test_game.py` (marker `rom`)

**Interfaces:**
- Consumes: `Emulator`, `read_facts`, `accepts_input`, `PlayerProcess`, `TapeWriter`/`TapeReader`, `protocol`, `ScreenModel`/`Publisher` (Task 11; pass `None` until then).
- Produces:
  - `Seat(player: str, spec: str, character: str)`, where player is `"claude"`/`"chatgpt"` or a dummy label.
  - `GameSpec(game_id: str, set_no: int, game_no: int, p1: Seat, p2: Seat, start_state: Path, header_label: str, score: tuple[int, int])`.
  - `GameResult(game_id: str, status: Literal["complete","paused"], winner: Literal["P1","P2"] | None, rounds: list[str], decisions: int, paused_reason: str | None, paused_player: str | None)`.
  - `async run_game(emu: Emulator, spec: GameSpec, cfg: Config, game_dir: Path, screen: ScreenSink | None = None, resume: bool = False) -> GameResult`. `ScreenSink` is a Protocol with `asked(decision, wall_ms)`, `answered(decision, answers)`, `frame(n, rgb_png, frame_index, holding)` and `skipped(n, png)`. All of them are non-blocking.
- `meta.json`, written by `run_game`: `rom_sha1`, `core_sha1`, `game_id`, `set_no`, `game_no`, `header_label`, `score`, `seats` (per side: `player`, `spec`, `character`, `model`, `effort`), `fps`, `sample_rate`, `frames_per_decision`, `answer_timeout_s` and `started_wall`.
- The loop (§7.5) is the algorithm the signature doesn't pin:

```text
start players (PlayerDown → pause before decision 1); load start/resume state; consecutive = {P1: 0, P2: 0}
loop:
  f = read_facts(emu.ram())
  if f.phase == GAME_OVER: break
  if not accepts_input(f.phase): step with no buttons until accepts_input or GAME_OVER (≤ 600 frames per skip record); append skip; continue
  d += 1; png = emu.frame_png(); write screenshot; screen.asked
  answers = gather(P1.ask(decide(...)), P2.ask(decide(...)))           # same message body except side/character
  for side: consecutive[side] = 0 if ok else consecutive[side] + 1
  if any answer down or any consecutive ≥ cfg.down_after_failures:
      k = last decision before that side's failure run; append rollback(k) + pause; restore state_at(k); stop players; return paused
  applied[side] = reply.frames if ok else 12 × ∅
  for i in 0..11: h = emu.step(applied P1[i], applied P2[i]); screen.frame(...)
  append decision record; write_state(d); screen.answered
on GAME_OVER: notify both game_over; result.json; prune_states; return complete
```

- Resume (`resume=True`): load `state_at(last_completed_decision())`, append `resume`, and continue numbering from there. Rounds and the winner come from the facts (track changes in `rounds_won`).

- [ ] **Step 1: Write the failing tests.**

```python
pytestmark = pytest.mark.rom
async def test_random_vs_idle_completes(emu, cfg, tmp_path): r = await run_game(emu, spec("dummy:random:1", "dummy:idle"), cfg, tmp_path); assert r.status == "complete" and r.winner in ("P1", "P2") and len(r.rounds) >= 2
async def test_tape_is_replayable_shape(emu, cfg, tmp_path): ...  # every decision record has 12 frame_hashes, applied has 12 per side, screenshots exist with matching sha1
async def test_broken_player_stands_still(emu, cfg, tmp_path): ...  # P2 = dummy:broken:3 (broken for 3 decisions, then fine) → those decisions' applied P2 are all empty, game continues
async def test_down_player_pauses_and_rolls_back(emu, cfg, tmp_path): r = await run_game(emu, spec("dummy:random:1", "dummy:crash:40"), cfg, tmp_path); assert r.status == "paused" and r.paused_player == "P2"; assert rollback_record(tmp_path)["to_decision"] == 39
async def test_ten_failures_in_a_row_is_down(emu, cfg, tmp_path): ...  # dummy:broken throughout → paused at decision 10 with rollback to 0 (start)
async def test_missing_player_command_pauses_before_first_decision(emu, cfg, tmp_path): r = await run_game(emu, spec("players/does-not-exist", "dummy:idle"), cfg, tmp_path); assert r.status == "paused" and r.decisions == 0 and "P1" in r.paused_reason
async def test_resume_continues_numbering(emu, cfg, tmp_path): ...  # pause via crash:40, rerun with P2=dummy:idle and resume=True → completes, effective decisions are 1..N with no gaps
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS. Record the wall time of `test_random_vs_idle_completes` in the commit message (expected: tens of seconds).
- [ ] **Step 5: Commit.** `git commit -m "feat: game runner with skip, broken/late, down-pause-rollback, resume"`

---

### Task 10: Match runner, practice and resume CLI

**Files:**
- Create: `referee/match.py`. Modify: `referee/__main__.py` (`practice`, `match`, `resume`, `strip-sentences`).
- Test: `tests/test_match.py` (pure state machine) and `tests/test_match_rom.py` (rom)

**Interfaces:**
- Produces:
  - `MatchState`, persisted as `match.json` in the match folder: `kind ("finals"|"practice")`, `p1_spec`, `p2_spec`, `games: list[{game_id, set_no, game_no, p1_char, p2_char, status, winner}]`, plus `next_game() -> GameSpec | None`, `record(result: GameResult)`, `score() -> {"sets": (a, b), "games_in_set": (a, b)}` and `header_label(game) -> str` (e.g. `"FINALS · SET 1 · GAME 2 · FIRST TO 3"`, `"FINALS · DECIDER"`, `"PRACTICE · GAME 1"`).
  - Finals schedule (Global Constraints): set 1 is P1 scorpion vs P2 subzero, and set 2 is P1 subzero vs P2 scorpion. Each set ends at 3 game wins. Both sets are always played. At 1–1 add game `decider` with set 1's characters. Game ids: `set1-game1` … `decider`.
  - Practice: `--games N --p1-char --p2-char`, game ids `practice-1` ….
  - `async run_match(cfg, match_dir: Path, state: MatchState, screen=None) -> MatchState` stops at the first paused game. `async resume_match(cfg, match_dir) -> MatchState` resumes the paused or in-progress game with `resume=True`, then continues.
  - CLI: `python -m referee practice --p1 SPEC --p2 SPEC [--games 1] [--p1-char scorpion] [--p2-char subzero] [--screen] [--out tapes/practice-<ts>]`, `python -m referee match --p1 players/claude --p2 players/chatgpt [--screen]`, `python -m referee resume tapes/<match> [--screen]` and `python -m referee strip-sentences SRC DST`. When paused, the CLI prints the reason, the player and the exact resume command.

- [ ] **Step 1: Write the failing tests.**

```python
def test_set_ends_at_three(): s = finals(); feed(s, "P1 P1 P1"); assert s.next_game().game_id == "set2-game1" and s.next_game().p1.character == "subzero"
def test_both_sets_always_played(): s = finals(); feed(s, "P1 P1 P1"); assert s.next_game() is not None
def test_one_one_needs_decider(): s = finals(); feed(s, "P1 P1 P1 P2 P2 P2"); g = s.next_game(); assert g.game_id == "decider" and (g.p1.character, g.p2.character) == ("scorpion", "subzero")
def test_two_nil_no_decider(): s = finals(); feed(s, "P1 P1 P1 P1 P2 P1 P1"); assert s.next_game() is None and s.score()["sets"] == (2, 0)
def test_header_label(): assert finals().header_label(first_game) == "FINALS · SET 1 · GAME 1 · FIRST TO 3"
@pytest.mark.rom
async def test_resume_after_kill_mid_decision(cfg, tmp_path):
    # run a practice game in a subprocess, SIGKILL it once records.jsonl has ≥ 20 decisions, then resume_match
    ...; recs = TapeReader(game_dir).effective_records(); ds = [r["decision"] for r in recs if r["type"] == "decision"]
    assert ds == list(range(1, len(ds) + 1)) and TapeReader(game_dir).result()["status"] == "complete"
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: finals/practice format, match runner, resume CLI"`

---

### Task 11: Screen model and live server

**Files:**
- Create: `referee/screen_state.py`, `referee/screen_server.py`. Modify: `referee/game.py` (call the sink) and `referee/__main__.py` (`--screen` starts the server and prints its URL).
- Test: `tests/test_screen_state.py`, `tests/test_screen_server.py`

**Interfaces:**
- Produces:
  - **ScreenState v1** (the contract with Task 12, keep it exact):

```json
{"v":1,"mode":"live|replay|fixture",
 "header":{"label":"FINALS · SET 1 · GAME 2 · FIRST TO 3","score":[1,0],"fight_time_s":1.1,"real_time_s":33.0},
 "frame":{"n":1234,"src":"data:image/png;base64,…"},
 "tape":{"decision":6,"decisions_total":null,"frame_index":3},
 "panels":{"left":PANEL,"right":PANEL}}
PANEL = {"ai":"CLAUDE","model":"claude-opus-5-5","effort":"low","side":"P1","character":"scorpion","character_label":"SCORPION",
 "color":"#ff8a2a","games_won":1,
 "current":{"decision":6,"say":"…","seconds":1.76,"status":"ok|late|broken"} | null,
 "previous":[{"decision":5,"say":"…","seconds":1.52,"status":"ok"}],             // newest first, max 2
 "holding":["down","BL"], "plan":[["down","BL"],… 12 …], "plan_status":"ok|late|broken|pending",
 "pending_since_ms":null, "spark":[1.52,2.09,…],                                // max 36, oldest first
 "stats":{"answered":6,"total":6,"median_s":1.84,"late":0,"broken":0}}
```

  - `ScreenModel(header_label: str, score: tuple[int, int], p1: SeatInfo, p2: SeatInfo, fps: float, mode: str)`, where `SeatInfo(ai, model, effort, side, character)` and the colour comes from the character. Methods: `asked(decision, wall_ms)` sets `pending_since_ms` for both sides and `plan_status="pending"`. `answered(decision, answers: dict[str, Answer])` rotates current to previous, updates plan, spark and stats (answer time = `Answer.seconds`), and clears pending. `frame(n, png, frame_index, holding: dict[str, set])`. `skipped(n, png)` is a frame with `frame_index` null and nothing held. `state() -> dict`. The model is pure: no I/O, no clock reads. Callers pass `wall_ms`.
  - `Publisher` implements `ScreenSink` by wrapping a `ScreenModel` and a `ScreenServer`. `ScreenServer(host, port, static_dir=Path("screen"))` runs on `ThreadingHTTPServer` in a daemon thread. It serves `screen/` statically, plus `GET /events` (SSE). On connect it sends the latest full `state` event at once. Events: `state` (full ScreenState) and `frame` (`{"n", "src", "frame_index", "holding": {"P1": [...], "P2": [...]}}`). Each client has a bounded queue of 240 events. When it's full, the oldest `frame` events are dropped and the publisher never waits. `url -> str`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_answered_rotates_and_stats(): m = model(); ask_answer(m, 1, ok("A.", 1.5), ok("B.", 4.0)); ask_answer(m, 2, ok("C.", 1.0), late()); L, R = panels(m)
    assert L["current"]["say"] == "C." and L["previous"][0]["say"] == "A." and R["current"]["status"] == "late" and R["stats"] == {"answered": 1, "total": 2, "median_s": 4.0, "late": 1, "broken": 0}
def test_colours_follow_character(): assert panels(model(p1_char="subzero"))[0]["color"] == "#4ea8ff"
def test_spark_caps_at_36(): ...
def test_publisher_never_blocks_without_clients(): p = publisher(); t = time.perf_counter(); [p.frame(i, PNG, i % 12, {}) for i in range(5000)]; assert time.perf_counter() - t < 1.0
def test_late_client_gets_current_state(): p = publisher(); ask_answer(p, 1, ok("A.", 1), ok("B.", 2)); first = read_first_sse_event(p.server.url + "/events"); assert first["event"] == "state" and json.loads(first["data"])["panels"]["left"]["current"]["say"] == "A."
def test_slow_client_drops_frames_not_referee(): ...  # client that never reads; 1000 frames published in < 1 s; server memory bounded (queue ≤ 240)
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement and wire `Publisher` into `run_game` through `--screen`. **Step 4:** Run. PASS, and the Task 9 tests still pass.
- [ ] **Step 5: Commit.** `git commit -m "feat: ScreenState model and non-blocking SSE screen server"`

---

### Task 12: The match screen page (direction A, with controllers)

**Files:**
- Create: `screen/index.html`, `screen/screen.css`, `screen/screen.js`, `screen/render.mjs`, `screen/model.mjs`, `screen/controller.mjs`, `screen/fixtures/decision6.json`
- Test: `screen/tests/model.test.mjs` (`node --test screen/tests`), and visual QA with a Playwright screenshot
- Reference: the direction A mockup (the first one in `.superpowers/brainstorm/68205-1796420431/content/layout-v4.html`), plus spec §9.

**Interfaces:**
- Consumes: ScreenState v1 (Task 11).
- Produces:
  - `model.mjs` (pure): `mergeSegments(plan: string[][]) -> {start, length, buttons, label}[]`, labels like `"↓ + BLOCK"`, `"↓ + HIGH PUNCH"`, `"← walk"` or `"nothing"`. `holdingText(buttons) -> string` (`"↓ + BLOCK"`, `"LOW PUNCH"`, `"(nothing)"`). `sparkHeights(values, cap = 6) -> number[]` (0..1, clipped at the cap). `formatClock(s) -> "0:01.1"` (fight time) and `formatReal(s) -> "0:33"` / `"1:02:05"`. `pendingSeconds(since_ms, now_ms) -> number`.
  - `controller.mjs`: `controllerSvg(color: string, held: string[]) -> string`, an SNES-style pad with L/R shoulders labelled `L · BLOCK`/`R · BLOCK`, a d-pad, and face buttons labelled X=`HK` (top), Y=`HP` (left), A=`LK` (right), B=`LP` (bottom). Held buttons fill with `color` and a glow. `BL` lights L.
  - `render.mjs`: `render(root: HTMLElement, state: ScreenState, now_ms: number) -> Promise<void>` resolves after the frame image has decoded. It is idempotent: the same state gives the same DOM.
  - `screen.js` picks a mode from `?mode=`. `live` (default) uses an EventSource on `/events` and a frame queue played at 60 fps with `requestAnimationFrame`, applying each frame's `frame_index` and `holding` when shown; states apply immediately; the pending count-up uses `Date.now()`. `fixture` (`&f=fixtures/decision6.json`) renders once. `capture` exposes `window.mkRender(state, now_ms)` for Playwright and runs no timers.
- Layout (§9): scorebug, game centre (nearest-neighbour, `image-rendering: pixelated`), side panels (name, model line, current sentence card, two fading previous sentences, controller + "HOLDING …", spark of the last 36 with a 6 s cap, stats row) and the tape under the game (merged segments, played frames dimmed, a current-frame box spanning both rows, late/broken as a dashed "stood still: late"). While `pending_since_ms` is set, the sentence card shows "THINKING… 3.2 s" counting up. Sizes in `cqw` on a 16:9 container, as in the mockup.

- [ ] **Step 1: Write the failing JS tests.**

```js
test("merge", () => assert.deepEqual(mergeSegments([...Array(6)].map(() => ["down","BL"]).concat([...Array(6)].map(() => ["down","HP"]))).map(s => [s.start, s.length, s.label]), [[0,6,"↓ + BLOCK"],[6,6,"↓ + HIGH PUNCH"]]));
test("idle", () => assert.equal(mergeSegments(Array(12).fill([]))[0].label, "nothing"));
test("holding", () => { assert.equal(holdingText(["down","BL"]), "↓ + BLOCK"); assert.equal(holdingText([]), "(nothing)"); assert.equal(holdingText(["LP"]), "LOW PUNCH"); });
test("spark cap", () => assert.deepEqual(sparkHeights([3, 6, 12]), [0.5, 1, 1]));
test("clocks", () => { assert.equal(formatClock(1.1), "0:01.1"); assert.equal(formatReal(33), "0:33"); assert.equal(formatReal(3725), "1:02:05"); });
test("controller lights", () => { const s = controllerSvg("#ff8a2a", ["down","BL"]); assert.match(s, /data-btn="down"[^>]*fill="#ff8a2a"/); assert.match(s, /data-btn="L"[^>]*fill="#ff8a2a"/); assert.doesNotMatch(s, /data-btn="B"[^>]*fill="#ff8a2a"/); });
```

- [ ] **Step 2:** Run `node --test screen/tests`. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS.
- [ ] **Step 5: Visual QA.** `uv add --dev playwright`. Run a small script, `tests/visual/shoot_fixture.py`, that serves `screen/` with `ScreenServer`, opens `?mode=fixture&f=fixtures/decision6.json` in Chrome (`channel="chrome"`) at 1920×1080, and saves `renders/qa/decision6.png`. Open it and compare it with the direction A mockup: same regions, readable text, lit controller buttons, the tape box on frame 4. Then run the same fixture with `pending_since_ms` set and check the "THINKING…" state.
- [ ] **Step 6: Commit.** `git commit -m "feat: match screen direction A with controllers"`

---

### Task 13: Replay re-run and verify

**Files:**
- Create: `replay/__init__.py`, `replay/rerun.py`, `replay/__main__.py` (`verify`)
- Test: `tests/test_replay.py` (rom)

**Interfaces:**
- Consumes: `TapeReader`, `Emulator`, `ScreenModel`.
- Produces: `ReplayFrame(n: int, png: bytes, audio: bytes, state: dict)`. `rerun(game_dir: Path, cfg: Config, emu: Emulator, with_states: bool = True) -> Iterator[ReplayFrame]` loads `start.state`, walks `effective_records()` (skip records step with no buttons, decision records step the applied buttons) and raises `ReplayMismatch(frame_n, expected, got)` on the first hash difference. It builds ScreenState through the same `ScreenModel` in `mode="replay"`: decisions apply instantly, `decisions_total` is set, and `real_time_s` comes from the logged `wall_asked`/`wall_done`. `verify(game_dir, cfg, emu) -> VerifyReport(frames: int, decisions: int, ok: bool, mismatch: ReplayMismatch | None)`. CLI: `python -m replay verify tapes/<match>/<game>`.

- [ ] **Step 1: Write the failing tests.**

```python
pytestmark = pytest.mark.rom
def test_replay_matches_live(emu, cfg, recorded_game): assert verify(recorded_game, cfg, emu).ok
def test_tampered_tape_detected(emu, cfg, recorded_game): flip_one_applied_button(recorded_game, decision=5); rep = verify(recorded_game, cfg, emu); assert not rep.ok and rep.mismatch.frame_n >= first_frame_of(recorded_game, 5)
def test_replay_honours_rollback(emu, cfg, paused_then_resumed_game): assert verify(paused_then_resumed_game, cfg, emu).ok
def test_replay_states_carry_sentences(emu, cfg, recorded_game): s = [f.state for f in rerun(recorded_game, cfg, emu)][-1]; assert s["mode"] == "replay" and s["tape"]["decisions_total"] > 0 and s["panels"]["left"]["current"]["say"]
```

  The `recorded_game` fixture runs `run_game` with `dummy:random:1` vs `dummy:random:2` once per session.
- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: deterministic replay with hash verification"`

---

### Task 14: Render replays to video

**Files:**
- Create: `replay/video.py`. Modify: `replay/__main__.py` (`render`).
- Test: `tests/test_video.py` (markers `rom` and `video`)

**Interfaces:**
- Consumes: `rerun`, `ScreenServer` (static only), and screen `?mode=capture` with `window.mkRender`.
- Produces: `render_video(game_dir: Path, out: Path, cfg: Config, emu: Emulator, start_decision: int | None = None, end_decision: int | None = None) -> Path`. It serves `screen/` on an ephemeral port, launches Playwright Chromium with `channel="chrome"` and a 1920×1080 viewport, and for each `ReplayFrame` calls `await page.evaluate("s => mkRender(s, 0)", state)` then `page.screenshot(type="png")`. The PNGs are piped into `ffmpeg -f image2pipe -framerate <emu.fps> -i - -i audio.wav -c:v libx264 -pix_fmt yuv420p -crf 18 -c:a aac -b:a 192k -shortest out.mp4`. The audio is collected from `ReplayFrame.audio` into a WAV at `int(round(emu.sample_rate))` Hz, 2 channels, 16-bit. CLI: `python -m replay render tapes/<match>/<game> --out renders/<name>.mp4 [--from D --to D]`.

- [ ] **Step 1: Write the failing tests.**

```python
pytestmark = [pytest.mark.rom, pytest.mark.video]
def test_short_render(emu, cfg, recorded_game, tmp_path):
    out = render_video(recorded_game, tmp_path / "r.mp4", cfg, emu, start_decision=1, end_decision=10)
    p = ffprobe(out); assert (p.width, p.height) == (1920, 1080) and abs(p.fps - emu.fps) < 0.05 and p.has_audio
    assert abs(p.duration - frames_in(recorded_game, 1, 10) / emu.fps) < 0.1
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** Run. PASS. Extract 3 stills with ffmpeg and look at them: they should match the live screen's layout.
- [ ] **Step 5: Commit.** `git commit -m "feat: frame-by-frame replay video render with game audio"`

---

### Task 15: Rules, briefs, runbook and player workspaces

**Files:**
- Create: `rules/RULES.md`, `rules/BRIEF-player.md`, `rules/BRIEF-audit.md`, `rules/RUNBOOK.md`, `rules/SIGNOFF.md`, `referee/workspaces.py`. Modify: `referee/__main__.py` (`workspace`).
- Test: `tests/test_rules_docs.py`, `tests/test_workspaces.py`

**Interfaces:**
- Produces:
  - **RULES.md**, the only spec the players get. Its sections: the match (§2 format, Global Constraints), the decision loop (§7.5), the protocol with the exact JSON of `hello`/`decide`/`game_over`/`bye` and of a reply and a down signal (copy from Tasks 3 and 7), the facts fields, button names and mapping, validity (§7.6, including the one-sentence regex in words), slow vs down (§7.6), allowed and banned (§7.7, verbatim), model route and model/effort (§7.7), no tools during match calls, practice and training (§7.9a) with the practice CLI, isolation, and the player convention (`run` executable in your folder).
  - **BRIEF-player.md**, one file with two placeholders: `{AI}` (Claude / ChatGPT) and `{CLI}` (`claude` / `codex`). Everything else is word-for-word identical for both. It covers the job (build `players/<side>/run`), reading RULES.md first, using the practice runner, saying "ready" when done, and that the code will be checked against §7.7.
  - **BRIEF-audit.md**, for Codex: review RULES.md and `referee/` for fairness and rule bugs, list the problems and propose sign-off text.
  - **RUNBOOK.md**: the stages in §10a order, each with the exact shell command. Get the flags by running `codex exec --help` and `claude --help`, and don't guess them. Include a preflight that checks `claude-opus-5-5` and `gpt-6.2-astra` are available, with "if either is missing, stop and ask the user". Also include the procedure for a rule breach found mid-finals (§7.9 step 7: void the game in progress, fix, sign off again, restart from 0–0 in a new match folder).
  - `make_workspace(repo: Path, side: Literal["claude","chatgpt"], dest: Path, training_tapes: list[Path] = []) -> Path` copies `rules/`, `referee/`, `pyproject.toml`, `uv.lock`, `scripts/`, `players/<side>/` and the stripped training tapes into `dest/tapes/training/`. It writes a `mk.toml` with absolute ROM, core and states paths and a rendered `BRIEF.md`, and runs `git init`. It excludes `players/<other>/`, `tapes/` (except training), `docs/`, `screen/`, `replay/` and `.superpowers/`. CLI: `python -m referee workspace --side claude --dest ~/repos/mk-workspaces/claude`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_rules_constants(): t = Path("rules/RULES.md").read_text(); assert all(s in t for s in ["12 frames", "20 seconds", "200 characters", "10 decisions in a row", "usage_limit"] + list(GAME_BUTTONS))
def test_briefs_identical_except_placeholders(): a, b = render_brief("claude"), render_brief("chatgpt"); assert a.replace("Claude", "X").replace("claude", "x") == b.replace("ChatGPT", "X").replace("codex", "x")
def test_workspace_isolation(tmp_path): ws = make_workspace(REPO, "claude", tmp_path / "ws"); assert (ws / "rules/RULES.md").exists() and (ws / "players/claude").exists() and not (ws / "players/chatgpt").exists() and not (ws / "docs").exists() and (ws / "BRIEF.md").exists()
def test_workspace_training_tapes_are_stripped(tmp_path, recorded_game): ...  # every say/raw is "" in the copied tape
@pytest.mark.rom
def test_workspace_doctor_runs(tmp_path): ws = make_workspace(REPO, "chatgpt", tmp_path / "ws"); assert run(["uv", "run", "python", "-m", "referee", "doctor"], cwd=ws).returncode == 0
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Write the documents and implement. **Step 4:** Run. PASS. Read RULES.md once against spec §7.5–7.9a and fix any drift.
- [ ] **Step 5: Commit.** `git commit -m "docs+feat: rules, briefs, runbook, isolated player workspaces"`

---

### Task 16: End-to-end smoke match and README

**Files:**
- Create: `README.md`, `tests/test_smoke.py` (markers `rom` and `video`)

- [ ] **Step 1: Write the failing test.**

```python
pytestmark = [pytest.mark.rom, pytest.mark.video]
def test_smoke(tmp_path):
    r = run(["uv", "run", "python", "-m", "referee", "practice", "--p1", "dummy:random:1", "--p2", "dummy:random:2", "--games", "1", "--screen", "--out", str(tmp_path / "m")])
    assert r.returncode == 0; game = tmp_path / "m" / "practice-1"
    assert run(["uv", "run", "python", "-m", "replay", "verify", str(game)]).returncode == 0
    assert run(["uv", "run", "python", "-m", "replay", "render", str(game), "--out", str(tmp_path / "g.mp4")]).returncode == 0 and ffprobe(tmp_path / "g.mp4").has_audio
```

- [ ] **Step 2:** Run. It should pass if Tasks 1–15 are right. Fix whatever breaks.
- [ ] **Step 3: Watch it live.** Run the same practice command by hand with `--screen`, open the printed URL in Safari, and watch the full game. Check that frames play smoothly, the sentences and controllers update every decision, the tape box moves, the "THINKING…" indicator shows (use `dummy:slow` for P2 for a few decisions), and the scorebug updates when the game ends. Note any problems in the commit message and fix them.
- [ ] **Step 4: README.** Cover setup (`uv sync`, `scripts/fetch-core.sh`, `python -m referee doctor`, `boot`) and each command (practice, match, resume, strip-sentences, workspace, replay verify, replay render), where tapes and renders go, and a pointer to `rules/RUNBOOK.md` for the AI stages.
- [ ] **Step 5:** Run the whole suite: `uv run pytest -v` and `node --test screen/tests`. Expected: all pass.
- [ ] **Step 6: Commit.** `git commit -m "test: end-to-end dummy smoke match; README"`
