# MK2 AI Fight: Claude vs ChatGPT in Mortal Kombat II

Design document · 2026-12-04 · status: approved by the user 2026-12-04

## 1. Intent

Recreate the setup from the YouTube video "I Made Claude and ChatGPT Fight in Mortal Kombat II"
(Bears Gaming Den, https://www.youtube.com/watch?v=iyuzQE4J2Zg) on this Mac, using the user's own copy of
the game, and give it a match screen that looks different from and better than the one in that video.

Two AIs play the real SNES game against each other. Neither one holds a controller. A referee program freezes the
game every 12 frames, shows both AIs the same screenshot and the same facts, and waits until both have answered
with their next 12 frames of buttons and one sentence about why.

The user has not said whether the end product is a video of their own or an arena for running repeated matches.
Choosing a broadcast-style screen suggests the matches are meant to be watched and probably recorded. The design
supports both: a live screen while a match runs, and full-speed replays that can be turned into video.

## 2. What the video did (the reference setup)

Taken from the video's description. Treat this as the spec unless this document says otherwise.

- Game: Mortal Kombat II, SNES, USA v1.1. The video ran it in BizHawk 2.11.1 with the Snes9x core.
- Every 12 frames (5 times a second of game time) the referee freezes the game and sends both AIs the same
  screenshot plus health, positions and rounds won.
- Each AI has 20 seconds to answer with 12 frames of button presses and one sentence. A late or broken answer
  means that fighter stands still for those 12 frames. The game moves on only once both have answered or timed out.
- Models: claude-opus-5-5 for Claude, and gpt-6.2-astra through Codex for ChatGPT, both on low effort.
- Each AI built its own player program in its own folder and never saw the other's code.
- Claude built the referee. ChatGPT's side audited the rules and the referee, and both signed off before the finals.
- Format: Scorpion vs Sub-Zero. Two sets, each first to 3 games. The AIs swap characters for set 2.
  Claude's panel is always on the left and ChatGPT's always on the right. Panel colours follow the character
  (orange for Scorpion, blue for Sub-Zero).
- Process: two practice games that don't count, then both AIs get the same recording of those games with the
  sentences removed and the same instruction to train as long as they want, then the finals.
- The rule fight: the model has to pick every move. A player program may not hand the model situation-specific
  tips ("walk forward and uppercut after the spear hits"). It may only pass plain facts. When Claude's program was
  caught doing this, it was changed and the finals restarted from 0-0.
- Numbers from the video, useful for sizing: about 3,200 decisions per AI over 6 games, a median answer time of
  1.38 s (Claude) and 4.20 s (ChatGPT), and 4 h 52 min of real time for 13 min 52 s of fighting.

## 3. Goals

1. A referee that runs MK2 deterministically, enforces the rules above, and logs everything needed to replay any
   game exactly.
2. Two player programs, each written by its own AI (a fresh Claude Code session for Claude, Codex for ChatGPT),
   in separate folders, without either seeing the other's code.
3. A practice → training → finals process like the video's, with the referee audited by the Codex side before
   the finals.
4. The match screen in direction A (§9), shown live while a match runs.
5. Full-speed replays of any recorded game through the same screen, with game audio, that can be saved as video.

## 4. Non-goals

- Other games: the arcade MK1, MK2 and MK3 (MAME), or any other title. They may come later as separate projects.
- Building or imitating a fighting game. We drive the real game the user owns.
- Distributing the ROM. It never goes in the repo.
- Narration, editing and uploading a finished YouTube video. That's a later step that uses this project's output.
- Counting fatalities, babalities and friendships. The video tracked them and nobody pulled one off. The screen
  design (§9) doesn't show them. Add them later only if the memory flags turn up cheaply.

## 5. Anti-goals (failure even if it technically works)

- A player program that chooses moves itself, through scripted combos, rules that fire in certain spots or
  code-generated advice. The model must pick every move.
- One side getting different information, a different screenshot, a different moment or a different time limit.
- A replay that doesn't match what happened live.
- The screen affecting the match: slowing the referee, changing timing or holding up a decision.
- Either player seeing the other's folder, prompts or recordings with sentences in them.

## 6. Constraints and environment

- Mac: Apple Silicon (arm64), macOS 26 (Darwin 25.6). Installed: system Python 3.9, `uv` (use it for a modern
  Python), Node, ffmpeg, Docker, and Google Chrome (usable headless).
- ROM: `~/Downloads/Mortal Kombat II (U) (V1.1).zip` holds one file, `Mortal Kombat II (U) (V1.1).smc`,
  3,146,240 bytes including a 512-byte copier header. Its internal header reads "MORTAL KOMBAT II", HiROM/FastROM
  (map mode 0x31), region USA, licensee 0x51 (Acclaim), version 1 (that's v1.1). SHA-1 of the ROM without the copier
  header: `f6aa5291759e982ea249c4b76f729ca2f4ab1cf4`. The referee reads the ROM from a configured path, checks
  that hash at start-up, and never copies the ROM into the repo. `.gitignore` must exclude ROMs and savestates.
- Emulator core: the prebuilt Snes9x libretro core for macOS arm64 is available from
  `https://buildbot.libretro.com/nightly/apple/osx/arm64/latest/snes9x_libretro.dylib.zip` (about 850 KB,
  reachable on 2026-12-04). "Nightly" changes, so download once, record its SHA-1 in the config and refuse to run
  with a different one. Replays depend on the exact core build.
- Model access: no `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` is set. Codex CLI 0.174.0 is logged in with a ChatGPT
  account. Claude Code 2.1.337 is installed. **Decided by the user: the players reach their models only
  through these CLIs and the user's existing subscriptions. No paid API keys.** Subscription usage limits are a real risk: a finals is
  about 3,200 image-carrying calls per side over roughly 5 hours. The referee must tell a player that's down
  from one that's slow, and pause the match instead of letting one side lose to an outage (§7.6).
- Timing: the SNES runs at about 60 frames a second, so 12 frames is 0.2 s of game time.

## 7. How it works

### 7.1 Parts and repo layout

```
mk/
  rules/RULES.md          the only spec the players get: rules, protocol, facts, button names
  referee/                emulator host, match runner, logging, practice tools (built by Claude Code)
  players/claude/         Claude's player, written by a fresh Claude Code session that sees only rules/ and the practice tools
  players/chatgpt/        ChatGPT's player, written by Codex under the same restrictions
  screen/                 the match screen web page (live and replay)
  replay/                 re-runs a recorded game at full speed and renders it to video
  tapes/                  recordings (git-ignored), one folder per game
  docs/superpowers/specs/ this document
```

### 7.2 Emulator host (approach A)

The referee loads the Snes9x libretro core itself (for example through Python `ctypes`) and implements the frontend
side of the libretro API:

- environment callback: pixel format, system and save directories, logging
- video refresh: keep the latest frame (256×224 for this game) for screenshots and the screen
- audio batch: keep samples for replays
- input poll and state: return each player's buttons for the current frame
- `retro_get_memory_data(SYSTEM_RAM)`: the 128 KB of work RAM, for reading facts
- `retro_serialize` / `retro_unserialize`: savestates for game starts, practice and resuming

The game advances only when the referee calls `retro_run`, one frame at a time. Freezing the game is just not
calling it. Nothing runs in real time, and no window is needed.

Determinism check, required before anything else is built on top: from the same savestate, the same inputs must
give identical frame hashes on two runs.

### 7.3 Getting into a fight

The referee drives the menus with fixed, scripted inputs: title screen → two-player versus → Scorpion for P1 and
Sub-Zero for P2 (swapped in set 2) → fight. It saves a savestate when the first round's "FIGHT" starts, so every
game begins from a known state. Claude is always P1 and ChatGPT always P2, so each panel's side matches its
fighter's starting side. In set 2, P1 picks Sub-Zero and P2 picks Scorpion.

Terms: a *game* is one MK2 match (first to 2 rounds). A *set* is first to 3 games. The finals are 2 sets.

### 7.4 Facts from memory

The builder has to find these work-RAM addresses (at `7E:xxxx`). None are known yet:

- health for each player (the reference screen suggests a maximum of about 161, which needs checking)
- horizontal position for each player (and vertical, if it's easy, for jumps)
- rounds won in the current game, for each player
- round timer
- round phase: intro / fighting / "FINISH HIM" / round over / game over
- which character each player is (to sanity-check the menu script)

Build a small RAM-search dev tool in the referee: dump work RAM every frame while scripted actions run (take a
hit, walk right, win a round) and diff the dumps. Published Pro Action Replay codes for MK2 SNES (infinite
health and so on) can seed the health search. Check each address against what's on screen before trusting it.

### 7.5 The decision loop

Every 12 frames while the game accepts input:

1. Freeze. Capture the current frame as a PNG and read the facts.
2. Send both players the same message at the same moment: decision number, game/set/round, their own side (P1/P2)
   and character, the screenshot, and the facts for both fighters (health, positions, rounds won, timer, phase).
   Plain facts only. The referee adds no advice, distances it has interpreted, or suggestions.
3. Wait until both have answered or 20 s has passed for each. The game waits for the slower one.
4. Check each reply (§7.6). A valid reply is applied. A late or broken one becomes 12 frames of no buttons.
5. Run 12 frames, feeding each player's buttons frame by frame. Log everything.

During stretches where the game ignores input (round intros, victory poses, transitions), the referee runs ahead
without asking, and logs that it did. During "FINISH HIM", it keeps asking, because input matters then. *(My
call: the video's description doesn't say which it did.)*

### 7.6 Player protocol and reply format

Each player is a long-running process that the referee starts, talking over stdin/stdout in JSON lines.
Long-running matters because starting a model CLI for every decision costs seconds. *(Builder's call: transport
details, message field names and how the screenshot is passed: file path or base64.)*

A reply:

```json
{"decision": 6, "frames": [["down","BL"], ["down","BL"], ... 12 entries ...], "say": "One sentence about why."}
```

- Button names are the game's, not the SNES pad's: `up`, `down`, `left`, `right`, `HP`, `LP`, `HK`, `LK`,
  `BL`. Directions are raw pad directions, not "toward" and "away": a fighter facing left walks toward the other
  with `left`. The referee maps names to the SNES default layout: Y = HP, B = LP, X = HK, A = LK, L/R = BL.
- Valid means exactly 12 entries, known names only, no left+right or up+down together, and `say` is one sentence
  of up to 200 characters. Anything else is *broken*. No answer within 20 s is *late*. A late reply that arrives
  afterwards is logged and ignored.
- The reply's decision number must match the question's, so a stale reply can never be applied to a later decision.

Slow versus down. A slow, wrong or unparseable answer counts as late or broken, and the match goes on: that's
part of the contest. A player that looks *down* is different. Down means its process has exited, its CLI reports an
authentication or usage-limit error, or it has failed 10 decisions in a row. Then the referee pauses the whole match
and says which player is down and why. It rolls back to the last decision before the run of failures and waits to
be resumed. Decisions after that point stay in the log, marked void. On resume, both players are asked again from the
rollback point. *(My call.)*

Resuming: the referee saves a state after every decision, so a match can resume from any completed decision after a
crash, a pause or a usage limit, even days later. Players are restarted, so they must cope with losing their
in-memory history. They may keep history on disk in their own folder.

### 7.7 What a player may and may not do (goes into RULES.md)

The test: is the text the model sees chosen by code that looked at the current situation? If so, it's a tip, and
tips are banned. Fixed text is fine, whatever it says. *(My call. It draws the line where the video's rule fight
drew it.)*

- **Fixed prompt: allowed.** Any text written before the finals and sent the same way every time: instructions, a
  move list, general strategy, and even conditional advice such as "after your spear hits, walk in and
  uppercut". That's where training goes. The model still has to recognise the moment and pick the buttons.
- **Situation-picked text: banned.** Code that inspects the facts or the screenshot and adds, removes or picks advice,
  suggested moves, warnings or "you are in range" labels.
- **Facts: plain transforms only.** Player code may pass on the referee's facts and do plain arithmetic on them
  (distance between the fighters, which way each one faces) as numbers. It may not add interpretation ("close",
  "sweep range", "he's vulnerable").
- **Screenshot: resize or crop only.** No drawing, marking up, highlighting or annotating.
- **History: allowed.** The player may keep and send its own past messages, screenshots and replies. It may trim
  them to a fixed window, or have *the model itself* summarise them. Code-written summaries of the situation fall
  under the ban on situation-picked text.
- **Buttons come from the model.** Player code may convert the model's answer into the reply format, but may not
  add, drop, pad, reorder or fix buttons. If the model's answer is unusable, send it as it is and let the referee
  count it as broken.
- **Isolation.** Never read the other player's folder, memory or tapes with sentences in them. Only talk to the
  referee through the protocol.
- **Model route (decided by the user):** each side reaches its model only through its own CLI with the user's
  existing subscription: Claude through the `claude` CLI (Claude Code login) and ChatGPT through the `codex` CLI
  (ChatGPT login). No API keys. Any CLI mode is allowed, one call per decision or one long-running streaming session,
  as long as the model and effort are fixed.
- **Model and effort:** Claude uses claude-opus-5-5 on low effort. ChatGPT uses gpt-6.2-astra, as in the video, on
  low effort through Codex. Check at build time that both logins offer these models. If either doesn't, stop and ask.
- **No tools during a match:** when answering a decision, the model gets the message and answers. It doesn't run
  commands, read files or browse. The CLI's tools are switched off for match calls, which keeps the contest about
  the models rather than their tooling. Tools are fine while building and training. *(My call.)*

### 7.8 Logging (tapes)

One folder per game in `tapes/` containing:

- `meta.json`: ROM and core hashes, players and models, set/game numbers, start time
- `start.state`: the savestate at the first "FIGHT"
- `decisions.jsonl`: one line per decision with the facts, the screenshot's file name and hash, both players' raw
  and parsed replies, answer times, status (ok/late/broken) and the buttons applied on each frame
- `frames/`: the screenshots sent to the players
- per-round and per-game results

From `start.state` plus the applied buttons, the game can be re-run exactly (§7.10). A *training tape* is the same
thing with every `say` removed. It's what both sides get after the practice games.

### 7.9 Fairness process

1. Write RULES.md and the referee.
2. Codex reviews RULES.md and the referee code and lists problems. Fix them, then both the Codex side and the
   Claude side sign off in writing (in `rules/SIGNOFF.md`).
3. Each AI builds its player in its own copy of the repo. The copy contains `rules/` and the referee's practice tools,
   but not the other player's folder.
4. Two practice games that don't count.
5. Both get the same training tapes (sentences removed) and the same instruction to train as long as they want. Note
   how long each took.
6. A rule check on both players' code before the finals. Codex checks Claude's player and a Claude session checks
   ChatGPT's, against §7.7.
7. Finals. If a rule breach is found mid-finals, throw out the game in progress, fix the problem, get sign-off
   again and restart from 0-0, as in the video.

If the sets end 1-1, play a deciding game whose characters follow a coin flip drawn once (seats stay fixed); a
winnerless decider is replayed with the same flip. *(Controller ruling after the Stage 2 audit; it replaced "set 1's
characters".)*

### 7.9a Practice and training

The practice runner, which both sides get in their workspaces, supports:

- choosing the characters and the side (P1/P2)
- an opponent that is a dummy (stands still, presses random buttons, or replays one side of a recorded tape),
  or the player itself (self-play)
- unattended runs, with tapes written the same way as real games

During building and training, each side may make live model calls and run as many practice games as it wants. It
may never play the other side's player. There's no usage cap, but both sides get word-for-word the same
instructions, and each side's training time and number of practice games are recorded and reported. *(My call.)*

### 7.10 Replays and video

Replays re-run the game from `start.state` using the applied buttons in `decisions.jsonl`. They play at full
speed (60 fps) with the game's audio, and the screen shows each decision's sentence, answer time and plan as if
no time passed. Thinking times appear as numbers only.

To make a video, render the screen frame by frame (not a real-time screen recording) at 1920×1080 and mux it with
the game audio using ffmpeg. *(Builder's call: headless Chrome frame capture, or drawing the screen another way,
as long as the output matches the live screen.)* Each replay must check that the re-run frames hash the same as
the live run. A mismatch is a bug.

## 8. Approaches considered

### Running the game (picked: A)

- **A. Our own referee runs the Snes9x core directly. Picked.** It gives full control over freezing, frames,
  screenshots, memory and inputs, along with savestates and determinism, and it runs headless. The cost is writing
  the libretro glue ourselves.
- B. BizHawk under Wine. It's the video's exact setup, and Wine is installed, but BizHawk is a Windows .NET app with
  no Mac support. More time would go into making it run than into building the match.
- C. MAME's SNES driver with its Lua scripting. One tool could later cover the arcade games too, but MAME's SNES
  emulation gets less attention than Snes9x, and each arcade game needs its own memory map anyway.

### Match screen (picked: A, Broadcast, with controllers)

- **A. Broadcast. Picked.** The game is in the middle with a scorebug on top and a side panel for each AI. The newest
  sentence is the headline. Under the game, a tape shows both AIs' planned 12 frames.
- B. Cinematic: the game as big as possible, with sentences as speech bubbles that follow the fighters. Not picked.
- C. Analyst: a smaller game, both AIs stacked, and a whole-game timeline and stats table. Not picked.

The mockups are saved at `.superpowers/brainstorm/68205-1796420431/content/layout-v4.html` (direction A is the
first one on the page, with controllers). Their sentences and numbers are made up.

## 9. Match screen, direction A

A 16:9 page (designed at 1920×1080, and it should scale). Dark theme. Scorpion orange `#ff8a2a`, Sub-Zero blue
`#4ea8ff`. Colours follow the character, so in set 2 Claude's panel turns blue. Claude's panel is always on the
left and ChatGPT's on the right.

- **Scorebug (full width, top):** a character plate on each side in the character's colour, with the character
  name and pips for games won in this set (first to 3). In the middle: fight time on the left, "FINALS · SET 1 ·
  GAME 2 · FIRST TO 3" over the games score on the right in big type, and real time on the far right.
- **Game (centre):** the live frame, upscaled with nearest-neighbour scaling so the pixels stay crisp. The game's
  own health bars, timer and win counts are the health and rounds display. The side panels don't repeat them.
  *(Builder's call: exact aspect, square pixels or 4:3.)*
- **Side panel, top to bottom:**
  1. AI name (big), then "plays Scorpion · claude-opus-5-5 · low effort".
  2. The *current sentence* card: "DECISION n · SAYS", the answer time, and the sentence in large type, framed in the
     character colour.
  3. The previous two sentences, smaller and fading, each with its decision number and answer time.
  4. **Controller:** an SNES-style pad (L/R shoulders labelled BLOCK, d-pad, face buttons labelled HK top, HP left,
     LK right, LP bottom). The buttons held on the *current frame* light up in the character colour with a glow.
     Below it: "HOLDING ↓ + BLOCK" or "(nothing)".
  5. Thinking time for the last 36 decisions as a bar sparkline. Its scale must make 1–5 s answers readable, so
     don't scale it to 20 s. Mark the 20 s limit only if a bar gets near it.
  6. Stats row: answered (ok/total this game), median answer time, late · broken.
- **Tape (under the game):** "NEXT 12 FRAMES · AS EACH AI PLANNED THEM". One row per AI, with the 12 frames as
  columns. Runs of the same buttons merge into one labelled segment ("↓ + BLOCK", "↓ + HIGH PUNCH"). Frames already
  played are dimmed, and the current frame has a bright box that moves across both rows. Late or broken replies show
  as a dashed "stood still: late" segment.
- **Live:** the referee pushes state to the page (WebSocket or server-sent events). While the game is frozen
  waiting for answers, the page should say whose answer is still pending and show a live count-up of that player's
  thinking time. The video's screen doesn't do this, and it's the most interesting part of watching live.
  *(My call.)*
- **Replay:** the same page driven by the replay at 60 fps (§7.10).

## 10. Decided so far

By the user:
- Recreate the video's match with the user's SNES MK2 v1.1 ROM: Claude against ChatGPT through Codex, the same
  rules, and each AI writing its own player.
- Run the game with approach A (Snes9x core driven directly).
- The players use the user's existing subscriptions through the `claude` and `codex` CLIs. No paid API keys.
- Match screen: direction A (Broadcast), with each AI's controller on screen. It should look different from and
  better than the video's.

My calls (the user can override any of them):
- Python for the referee, managed with uv. A local web page for the screen.
- Videos come from replays re-run from the logs, not from screen-recording a live match.
- Claude's player is written by a fresh Claude Code session that only sees the rules, not by the session that
  built the referee. Codex audits the referee.
- Claude is always P1.
- No decisions while the game ignores input. Decisions continue during "FINISH HIM".
- Button names and the reply format in §7.6. Resuming after crashes.
- A 1-1 tie in sets is decided by one deciding game.
- The live "waiting for…" indicator on the screen.
- Slow or bad answers count against a player, but a player that's down pauses the match, which rolls back and resumes later.
- Where the "no tips" line falls (§7.7). No CLI tools during match calls.
- Practice and training rules (§7.9a): dummy opponents and self-play, never against the other side, no cap,
  identical instructions, training time recorded.
- Stage 1 stops at a full dummy-vs-dummy game, live and replayed to video. Every step that uses the AIs waits for
  the user's go-ahead (§10a).

## 10a. Build stages

Stage 1 is this plan. It builds the referee, RULES.md, the player workspaces, the practice runner, the screen and
replay-to-video. It ends with a smoke match between two scripted dummy players (no models) that runs a full game end
to end, live on the screen, then replays it to a video whose frames hash the same as the live run.

The steps that use the AIs come after Stage 1. Each one starts only when the user says go, because they spend
subscription time and some take hours. They are: the Codex audit and sign-off, the two player builds, practice,
training, the code checks, the finals and the video renders. Stage 1 writes the briefs for them (identical for both
sides wherever the steps are symmetric) and a runbook listing the exact commands for launching each session: `codex
exec` in ChatGPT's workspace and a fresh `claude` session in Claude's. *(My call.)*

## 11. Left to the builder

The libretro binding details, the menu-navigation script, finding the RAM addresses, transport details for the
player protocol, the screen's tech (plain HTML/JS is fine) and how it receives updates, the frame-capture method for
video, how the separate player workspaces are set up, and the dev tools (RAM search, practice runner, screenshot
dumps).
