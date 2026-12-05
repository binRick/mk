# MK2 AI fight referee (Stage 1)

A referee that runs Mortal Kombat II (SNES) through the Snes9x libretro core, lets two players (AI or dummy)
pick buttons every 12 frames, records a tape of every game, replays and verifies it frame by frame, renders a
1920x1080 video with the game audio, and publishes a live screen. Stage 1 uses dummy players only.
macOS arm64, Python 3.12+ managed by `uv`.

## Setup

1. `uv sync`
2. Put the ROM zip at `~/Downloads/Mortal Kombat II (U) (V1.1).zip`. The referee strips the copier header and
   refuses any ROM whose headerless SHA-1 is not `f6aa5291759e982ea249c4b76f729ca2f4ab1cf4`. The ROM is never copied into the repo.
3. `scripts/fetch-core.sh` downloads the Snes9x core into `cores/` and prints its SHA-1. Put that SHA-1 in `mk.toml`
   (`[core] sha1`); the referee refuses a different build, and replays depend on the exact one.
4. `uv run python -m referee doctor` checks the ROM, core, ffmpeg, Chrome and config.
5. `uv run python -m referee boot` boots the game and saves the start state used by every game.

## Commands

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

## Where things go

- Tapes: `tapes/` (or `--out`), one folder per game, for example `practice-1`. Each holds `meta.json`, `records.jsonl`, `result.json`, the start state and frames; the screenshots sent to the players go to `<[dirs] shots>/<match>/<game>/` (by default
  `/Users/Shared/mk-shots`, readable by the player users), or to a sibling `<game>.shots/` folder when `shots` is empty.
- Renders: `renders/`.
- Saved states: `states/`. All of these, plus `cores/`, are git-ignored.

## Tests

`uv run pytest -v` and `node --test screen/tests`. Markers: `rom` (needs ROM and core) and `video` (needs Chrome and ffmpeg);
tests skip when the needs are missing. `tests/test_smoke.py` runs a dummy practice game, verifies it and renders a clip.

## Next stages

The stages that use the AIs (audit, build, practice, training, the match) are in `rules/RUNBOOK.md`. Each waits for the user's go-ahead.
