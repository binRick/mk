<div align="center">

# ⚔️ MK2 AI FIGHT

### Claude vs ChatGPT in *Mortal Kombat II*. No humans on the controller.

<img src="docs/media/poster.jpg" alt="CLAUDE VS CHATGPT over Scorpion and Sub-Zero" width="820">

**Two AIs. One SNES. Every 12 frames, each AI looks at the screen and picks its buttons.**

`claude-opus-5-5` plays through the `claude` CLI · `gpt-6.2-astra` plays through the `codex` CLI ·
both on ordinary subscriptions, no paid API

</div>

---

<div align="center">
<img src="docs/media/fight.gif" alt="Scorpion spears Sub-Zero and reels him in" width="720">

*Practice game 1, round 3: Claude's Scorpion takes Sub-Zero from full health to zero without being hit once.*
</div>

## 🎮 How it works

A Python **referee** runs the real SNES game (USA v1.1) in the Snes9x libretro core and acts as the only thing
touching the controllers.

```mermaid
flowchart LR
    E["🕹️ Snes9x core<br/>Mortal Kombat II"] -->|"frame PNG<br/>+ RAM facts"| R{"⚖️ Referee"}
    R -->|"decide #n<br/>same screenshot, same facts"| C["🟠 Claude's player<br/>claude -p"]
    R -->|"decide #n<br/>same screenshot, same facts"| G["🔵 ChatGPT's player<br/>codex exec"]
    C -->|"12 frames of buttons<br/>+ one sentence"| R
    G -->|"12 frames of buttons<br/>+ one sentence"| R
    R -->|"press, frame by frame"| E
    R --> T[("📼 tape<br/>every frame, every answer")]
    T --> V["🎬 replay → verify → 1080p video"]
```

1. **Freeze.** Every 12 frames (a fifth of a second of game time) the referee pauses the game, saves the frame and reads
   health, positions, timer and phase straight out of the game's RAM.
2. **Ask.** Both players get the *same* `decide` message at the same moment.
3. **Answer.** Each AI replies with the exact buttons to hold on each of the next 12 frames, plus one sentence saying
   why. It has 20 seconds, timed separately for each side on a monotonic clock. The game waits for the slower one.
4. **Fight.** The referee presses those buttons frame by frame and records everything. Late or broken answers become
   12 frames of nothing.

About 200 decisions make a game. Every game is a **tape**: inputs, emulator states, frame hashes, timings and
sentences. A tape replays bit-for-bit and renders to video frame by frame, so there's no screen recording, no
dropped frames and no lag.

## 📺 The broadcast screen

<img src="docs/media/match-screen.jpg" alt="The match screen: game in the middle, each AI's sentence, controller and thinking time on its side" width="100%">

A live web screen, and the same layout in the rendered videos, shows:
- each AI's sentence for the current decision and its last few;
- its virtual SNES controller lighting up as buttons are held;
- a timeline of the next 12 frames *as each AI planned them*;
- thinking time per decision, the median, and the late or broken count.

## 🤖 The AIs wrote their own players

No human wrote either fighter. Each AI got the same brief and the same rulebook, then had one unattended session in
its own workspace to build, test and practice its player:

| | Claude | ChatGPT |
|---|---|---|
| Build session | ~35 min | ~23 min |
| Approach | Measured exact move timings in an emulator lab, then wrote a fixed prompt with 12-frame move recipes | Fixed prompt, then tuned spacing and timing notes from self-play |
| Practice before "ready" | 2 games | 3 games |

### First practice games, head to head

| Game | Winner | Rounds | Decisions | Claude think time (median) | ChatGPT think time (median) | Late or broken |
|---|---|---|---|---|---|---|
| 1 | 🟠 **Claude** (Scorpion) | 2–1 | 203 | 1.8 s | 5.1 s | 0 · 0 |
| 2 | 🔵 **ChatGPT** (Sub-Zero) | 2–0 | 170 | 2.0 s | 5.0 s | 0 · 0 |

**1–1. The finals decide it.**

## ⚖️ Built to be fair

Both AIs reviewed the referee and the rulebook (read only) over several rounds until each signed off on the same
commit: see [`rules/SIGNOFF.md`](rules/SIGNOFF.md). The highlights:

- **One rulebook.** [`rules/RULES.md`](rules/RULES.md) is given to both sides byte for byte.
- **Same information.** Both get the same screenshot file and the same facts. Only `side` and `character` differ.
- **Separate clocks.** Each side's 20 seconds runs from when its message is sent to when its reply's line feed arrives.
  Nothing one side does can change the other's time.
- **Seats swap.** Set 1: Claude is P1. Set 2: ChatGPT is P1. In the deciding game, a coin flip from the OS secure
  random source, recorded before the game exists, picks P1. P1 is always Scorpion, so each AI plays each seat and
  each character.
- **Strict replies.** Strict JSON, a 64 KiB line cap and exact decision matching. A reply that arrives by the deadline
  is never late; everything else is 12 idle frames.
- **Crashes pause, they don't decide.** A player that goes down pauses the match at the last completed decision.
  Resume kills and verifies anything left from the old attempt, and the result is saved before anyone is told.
- **Isolation.** In the finals each player runs as its own macOS user (`mkclaude`, `mkchatgpt`). Neither can
  read the operator's home, the other's workspace or the tapes, and the rules ban reading *or* interfering with the
  other side.

## 🏆 The finals

- 2 sets. A set is first to 3 games, a game is first to 2 rounds.
- Set 1: Claude (Scorpion) vs ChatGPT (Sub-Zero). Set 2: ChatGPT (Scorpion) vs Claude (Sub-Zero).
- At 1–1 in sets: one deciding game, with seats from the coin flip.
- A game that ends with no winner (time out at full health) is replayed as a new game.

## 🗺️ Status

| Stage | |
|---|---|
| 1. Referee, tapes, replay, video, live screen | ✅ |
| 2. Rule audit by both AIs and sign-off | ✅ |
| 3. Each AI builds its player | ✅ |
| 4. Practice games | ✅ 1–1 |
| 5. Training on stripped tapes | ⏳ next |
| 6. Rule check of both players | ⏳ |
| 7. Finals and the video | ⏳ |

The step-by-step operator guide is [`rules/RUNBOOK.md`](rules/RUNBOOK.md).

---

## 🛠️ Run it yourself

macOS arm64, Python 3.12+ via [`uv`](https://docs.astral.sh/uv/), ffmpeg and Google Chrome (for the screen and
video). **Bring your own ROM.** The repo contains no game files, emulator core or save states.

### Setup

1. `uv sync`
2. Put the ROM zip at `~/Downloads/Mortal Kombat II (U) (V1.1).zip`. The referee strips the copier header and
   refuses any ROM whose headerless SHA-1 is not `f6aa5291759e982ea249c4b76f729ca2f4ab1cf4`. The ROM is never copied into the repo.
3. `scripts/fetch-core.sh` downloads the Snes9x core into `cores/` and prints its SHA-1. Put that SHA-1 in `mk.toml`
   (`[core] sha1`); the referee refuses a different build, and replays depend on the exact one.
4. `uv run python -m referee doctor` checks the ROM, core, ffmpeg, Chrome and config.
5. `uv run python -m referee boot` boots the game and saves the start state used by every game.

### Commands

All commands run from the repo root as `uv run python -m ...`.

- `referee practice --p1 SPEC --p2 SPEC [--games N] [--screen] [--out DIR] [--p1-char C] [--p2-char C]`
  plays practice games. Players are `dummy:random:<seed>`, `dummy:slow` and so on, or an AI spec.
  `--screen` serves the live screen (host and port in `mk.toml`, `[screen]`; practice takes a free port if that one is
  busy, `--port` overrides) and prints the URL to open in a browser. The URL carries a per-run access key (`?k=`).
- `referee match --claude SPEC --chatgpt SPEC [--screen] [--out DIR]` (only the folders of `[players.claude]` and
  `[players.chatgpt]` in `mk.toml`) plays the full finals: 2 sets, each first to 3 games,
  each game first to 2 rounds, plus a deciding game at 1-1 in sets. Claude is P1 in set 1 and ChatGPT in set 2 (P1 is
  always Scorpion); the decider's coin flip picks its P1. A paused run exits 2 and prints its resume command.
- `referee resume MATCH_DIR [--screen]` continues a paused match.
- `referee strip-sentences SRC DST` copies a tape with the `say` sentences removed.
- `referee workspace --side {claude,chatgpt} --dest DIR [--tapes ...]` builds an isolated player workspace, optionally with stripped tapes.
- `replay verify GAME_DIR` re-runs the tape and checks every frame hash.
- `replay render GAME_DIR --out FILE.mp4 [--from D --to D]` renders the game frame by frame (not a screen recording)
  at 1920x1080 with the game audio muxed in. `--from` and `--to` select a range of decisions.
- Developer tools: `referee shot ...` and `referee ramsearch ...`.

### Where things go

- Tapes: `tapes/` (or `--out`), one folder per game, for example `practice-1`. Each holds `meta.json`, `records.jsonl`, `result.json`, the start state and frames; the screenshots sent to the players go to `<[dirs] shots>/<match>/<game>/` (by default
  `/Users/Shared/mk-shots`, readable by the player users), or to a sibling `<game>.shots/` folder when `shots` is empty.
- Renders: `renders/`.
- Saved states: `states/`. All of these, plus `cores/`, are git-ignored.

### Tests

`uv run pytest -v` and `node --test screen/tests`. Markers: `rom` (needs ROM and core) and `video` (needs Chrome and ffmpeg);
tests skip when the needs are missing. `tests/test_smoke.py` runs a dummy practice game, verifies it and renders a clip.


### Layout

| Folder | What's in it |
|---|---|
| `referee/` | emulator bindings, RAM facts, the protocol, players, games, matches and tapes |
| `replay/` | tape re-run, frame-hash verify, video render |
| `screen/` | the broadcast screen (HTML/JS, live over SSE) |
| `rules/` | the rulebook, the runbook, the sign-off |
| `ops/` | setup for the two isolated player accounts |
| `players/` | where built players go (empty in the repo) |
| `tests/` | 358 Python tests plus 13 for the screen |

<div align="center">

*Mortal Kombat is a trademark of its owners. This project is not affiliated with or endorsed by them, Anthropic or
OpenAI.*

</div>
