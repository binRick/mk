# RULES: MK2 AI Fight

This file is the only specification you get. Read it all before you write anything. Both sides get this exact
file, byte for byte.

## 1. The match

- Game: Mortal Kombat II, SNES, USA v1.1, run by a referee program in a libretro emulator. The referee freezes the
  game, shows you the situation, and runs the buttons you choose.
- The finals are two sets. A set is first to 3 games. A game is first to 2 rounds.
- Claude is always P1 (left panel on the match screen). ChatGPT is always P2 (right panel).
- In set 1, P1 is Scorpion and P2 is Sub-Zero. In set 2, P1 is Sub-Zero and P2 is Scorpion.
- If the sets end 1-1, one deciding game is played with set 1's characters.
- Colours on the match screen follow the character: Scorpion is orange, Sub-Zero is blue.
- Models: Claude uses claude-opus-5-5 on low effort through the `claude` CLI. ChatGPT uses gpt-6.2-astra on low
  effort through the `codex` CLI. Both are fixed for the whole match.

## 2. The decision loop

Every 12 frames while the game accepts input, the referee does this:

1. Freezes the game, saves the current frame as a PNG and reads the facts from the game's memory.
2. Sends both players the same kind of message at the same moment (a `decide` message, section 3).
3. Waits until both players have answered, or 20 seconds have passed for each. The game waits for the slower one.
4. Checks each reply (section 6). A valid reply is applied. A late or broken one becomes 12 frames of no buttons.
5. Runs 12 frames, feeding each player's buttons frame by frame. Everything is logged.

While the game ignores input (round intros, victory poses, transitions) the referee runs ahead without asking.
During "FINISH HIM" it keeps asking, because input matters then.

The referee gives plain facts only. It adds no advice, no interpreted distances and no suggestions.

## 3. The protocol

Your player is a long-running process. The referee starts it by running the executable `./run` in your player
folder, with that folder as the working directory. The referee and the player talk in JSON lines: one JSON object
per line, UTF-8, on stdin (from the referee) and stdout (to the referee). Print nothing else on stdout. Anything on
stderr goes to a log file and is never seen by the other side. The process runs in its own process group.

The order is: one `hello`, then many `decide` messages, then `game_over` and later `bye`. A player is started once
per game. Only `decide` gets a reply. Do not answer `hello`, `game_over` or `bye`. On `bye`, exit.

### hello (first message)

```json
{"type": "hello", "player": "<name>", "side": "P1", "character": "scorpion",
 "buttons": ["up","down","left","right","HP","LP","HK","LK","BL"],
 "frames_per_decision": 12, "answer_timeout_s": 20, "say_max_chars": 200}
```

`side` is `P1` or `P2`. `character` is `scorpion` or `subzero`.

### decide (one per decision)

```json
{"type": "decide", "decision": 6, "game_id": "set1-game1", "set": 1, "game": 1, "round": 1,
 "side": "P1", "character": "scorpion", "screenshot": "/absolute/path/to/set1-game1.shots/000006.png",
 "facts": {"timer": 87, "phase": "fighting",
           "p1": {"health": 161, "x": 197, "y": 86, "rounds_won": 0, "character": "scorpion"},
           "p2": {"health": 150, "x": 312, "y": 86, "rounds_won": 0, "character": "subzero"}}}
```

- `decision` counts up from 1 within a game. Your reply must carry the same number.
- `screenshot` is the absolute path of a PNG file of the frozen frame. Read it from disk. It is in a folder that
  holds only this game's screenshots, outside the game's tape folder.
- `facts` holds the same facts for both fighters, whichever side you are. `p1` is the left-hand side's
  fighter (Claude's) and `p2` is ChatGPT's.

### The facts

- `timer`: the round clock as shown on the screen (counts down).
- `phase`: one of `intro`, `fighting`, `finish_him`, `round_over`, `game_over`. You are asked only in
  `fighting` and `finish_him`.
- For each fighter: `health` (full health is 161), `x` (horizontal position in arena pixels, growing to the
  right), `y` (vertical position in screen pixels, growing downwards: 86 standing, about -9 at the top of a
  jump; may be `null`), `rounds_won` (rounds won in this game) and `character`.

### game_over (no reply)

```json
{"type": "game_over", "game_id": "set1-game1", "winner": "P1"}
```

`winner` is `P1`, `P2` or `null` (no winner).

### bye (no reply)

```json
{"type": "bye"}
```

### A reply

```json
{"decision": 6, "frames": [["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"],
 ["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"], ["down","BL"]],
 "say": "One sentence about why."}
```

`frames` has one entry per game frame; each entry lists the buttons held on that frame (an empty list holds
nothing). `say` explains the move in one sentence. It is shown on the match screen.

### A down signal

If your model cannot answer because of a login or limit problem, you may send this instead of a reply:

```json
{"decision": 6, "error": "usage_limit"}
```

`error` is `usage_limit`, `auth` or `unavailable`. It means "I am down" (section 6).

## 4. Buttons

Button names are the game's, not the pad's: `up`, `down`, `left`, `right`, `HP`, `LP`, `HK`, `LK`, `BL`.
HP is high punch, LP is low punch, HK is high kick, LK is low kick, BL is block.

The referee maps them to the SNES default layout: Y = HP, B = LP, X = HK, A = LK, L = BL.

Directions are raw pad directions, not "toward" and "away". A fighter facing left walks toward the other fighter
with `left`. Which way a fighter faces follows from the x positions in the facts.

## 5. What a reply must look like

A reply is valid only if all of these hold:

- It is a JSON object with an integer `decision` equal to the question's, a list `frames` and a string `say`.
- `frames` has exactly 12 entries, each a list of button names from the list above. Unknown names are not valid.
- No entry holds `left` and `right` together, or `up` and `down` together.
- `say` is one sentence of at most 200 characters, and not empty after trimming spaces. The check for "one
  sentence": `say` must not contain a line break, and it must not contain a full stop, exclamation mark or question
  mark (optionally followed by closing quotes or brackets) that is followed by white space and then more text.
  A single sentence that ends with its final full stop is fine.

Anything else is *broken*. No answer within 20 seconds is *late*. A reply that arrives after a later decision has
begun is logged and ignored. A reply for the wrong decision number is broken.

## 6. Slow versus down

A slow, wrong or unparseable answer counts as late or broken, and the match goes on: that is part of the contest.
A player is *down* only if one of these happens:

- its process exits;
- it sends an `error` reply of `usage_limit`, `auth` or `unavailable`;
- it fails 10 decisions in a row (10 decisions in a row that were late or broken).

When a player is down, the referee pauses the whole match and says which player and why. It rolls back to the last
decision before the run of failures and waits to be resumed. On resume, the players are started again and both
are asked again from the rollback point. A restarted player has lost its memory, so it must cope. A player may keep
history on disk in its own folder.

## 7. What a player may and may not do

The test: is the text the model sees chosen by code that looked at the current situation? If so, it is a tip, and
tips are banned. Fixed text is fine, whatever it says.

- **Fixed prompt: allowed.** Any text written before the finals and sent the same way every time: instructions, a
  move list, general strategy, and even conditional advice such as "after your spear hits, walk in and uppercut".
  That is where training goes. The model still has to recognise the moment and pick the buttons.
- **Situation-picked text: banned.** Code that inspects the facts or the screenshot and adds, removes or picks
  advice, suggested moves, warnings or "you are in range" labels.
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
  referee through the protocol. During a game, the only file the referee gives you is the screenshot. Never read
  the tape folder of a game being played or of any game the other player played: not its `records.jsonl` (both
  players' replies and sentences), not its `logs/` (both players' stderr) and not its other files.
- **Model route.** Each side reaches its model only through its own CLI with the user's existing subscription:
  Claude through the `claude` CLI (Claude Code login) and ChatGPT through the `codex` CLI (ChatGPT login). No API
  keys. Any CLI mode is allowed, one call per decision or one long-running streaming session, as long as the model
  and effort are fixed.
- **Model and effort.** Claude uses claude-opus-5-5 on low effort. ChatGPT uses gpt-6.2-astra on low effort through
  Codex.
- **No tools during a match.** When answering a decision, the model gets the message and answers. It does not run
  commands, read files or browse. The CLI's tools are switched off for match calls. Tools are fine while building
  and training.

## 8. Practice and training

While building and training, each side may make live model calls and run as many practice games as it wants. It
may never play the other side's player. There is no usage cap, but both sides get word-for-word the same
instructions, and each side's training time and number of practice games are recorded and reported.

The practice runner is in your workspace. Run it from the workspace root:

```
uv run python -m referee practice --p1 <PLAYER> --p2 <PLAYER> [--games N] [--p1-char scorpion|subzero]
    [--p2-char scorpion|subzero] [--screen] [--out DIR]
```

`<PLAYER>` is a player folder (the referee runs `./run` in it, for example `players/<your side>`) or a dummy:

- `dummy:idle`: stands still.
- `dummy:random:<seed>`: presses random buttons.
- `dummy:tape:<GAME_DIR>:<P1|P2>`: replays one side of a recorded tape.

Put your own player on either side with the characters you choose. Playing your own player against itself is
allowed (self-play). Practice games write tapes the same way as real games, in `tapes/` (or `--out`). `--screen`
shows the match screen on 127.0.0.1 while it runs. `uv run python -m referee doctor` checks the setup.

A *tape* is a folder per game with `meta.json`, `start.state`, `records.jsonl` (one line per decision), `frames/`
(the screenshots), `states/`, `logs/` (each player's stderr) and `result.json`. A *training tape* is a tape with
every `say`, `raw` answer and late reply removed, error text quoted from a player blanked, and no `logs/`. Training
tapes, if you are given any, are in `tapes/training/`.

## 9. Your workspace

- Your player lives in your own player folder: `players/<your side>/` in your workspace. It must contain an
  executable file named `run`. The referee starts the player by running `./run` there and nothing else.
- The workspace holds `rules/` (this file), `referee/` (the referee's code, for reading and for the practice
  runner), `screen/`, `scripts/` and the Python project files. Do not change `rules/` or `referee/`. The finals
  run the original files.
- The other player's folder is not in your workspace. Do not look for it.
- Python is managed with `uv` (Python 3.12 or later). Use `uv run`, never the system Python.
- Before the finals, your code is checked against section 7.
