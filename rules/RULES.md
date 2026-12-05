# RULES: MK2 AI Fight

This file is the only specification you get. Read it all before you write anything. Both sides get this exact
file, byte for byte.

## 1. The match

- Game: Mortal Kombat II, SNES, USA v1.1, run by a referee program in a libretro emulator. The referee freezes the
  game, shows you the situation, and runs the buttons you choose.
- The finals are two sets. A set is first to 3 games. A game is first to 2 rounds.
- P1 always plays Scorpion and P2 always plays Sub-Zero. The seats swap between the sets: in set 1, Claude is P1 and
  ChatGPT is P2; in set 2, ChatGPT is P1 and Claude is P2. So in the two sets each side plays each seat, and each
  character, for one set.
- If the sets end 1-1, a deciding game is played. Its seats are decided by a coin flip: when the deciding game is
  first due, the referee draws one random bit from the operating system's secure random source (nothing a player
  can see or influence) and records it in the match file before the game starts. The flip says which side is P1
  (and so plays Scorpion); the other side is P2 (Sub-Zero). A replayed deciding game uses the same flip.
- Your seat and character can change from one game to the next. Each game's `hello` and every `decide` message
  say which seat (`side`) and character you have in that game.
- The score is kept per side (Claude, ChatGPT), never per seat: a game counts for the side that won it, whichever
  seat it played. On the match screen the left panel is P1 and the right panel is P2 of the game being played.
- A game can end with no winner (section 2, "The clock"). Such a game counts for neither side: the score does not
  change. The next game is a new game with the next number in the set (for example `set1-game4` after
  `set1-game3`), started from the beginning with the same characters. A set goes on until a side has won 3 games. A
  deciding game with no winner is played again as a new game, `decider-2`, then `decider-3` and so on, until one has
  a winner. In the messages, the deciding game is set 3: its `game_id` is `decider` (then `decider-2`,
  `decider-3`, ...), `set` is 3 and `game` is N for `decider-N` (1 for `decider`).
- Colours on the match screen follow the character: Scorpion is orange, Sub-Zero is blue.
- Models: Claude uses claude-opus-5-5 on low effort through the `claude` CLI. ChatGPT uses gpt-6.2-astra on low
  effort through the `codex` CLI. Both are fixed for the whole match.

## 2. The decision loop

Every 12 frames while the game accepts input, the referee does this:

1. Freezes the game, saves the current frame as a PNG and reads the facts from the game's memory.
2. Sends both players the same kind of message at the same moment (a `decide` message, section 3).
3. Waits until both players have answered, or 20 seconds have passed for each. The game waits for the slower one.
   Each side's time runs from the moment its `decide` message is sent to the moment the referee has received the
   whole reply line (up to and including its line feed). Both moments are taken on a monotonic clock, separately for
   each side, so one side's output never changes the other side's time.
4. Checks each reply (section 6). A valid reply is applied. A late or broken one becomes 12 frames of no buttons.
5. Runs 12 frames, feeding each player's buttons frame by frame. Everything is logged. If the game ends on one of
   those frames (section 2, "The clock"), the rest of the 12 frames are not run.

While the game ignores input (round intros, victory poses, transitions) the referee runs ahead without asking.
During "FINISH HIM" it keeps asking, because input matters then.

### The clock

The referee follows the game. When the round clock runs out, the game decides:

- unequal health: the fighter with more health wins the round;
- equal health, below full: the game shows DRAW, the round counts for neither side, and the next round starts;
- both fighters at full health: the game ends there with no winner (it shows GAME OVER). The referee ends the game
  at that moment and reports `winner: null`. This happens whatever the rounds won so far, so a side leading 1-0
  that lets the clock run out untouched in round 2 does not win the game.

The referee gives plain facts only. It adds no advice, no interpreted distances and no suggestions.

## 3. The protocol

Your player is a long-running process. The referee starts it by running the executable `./run` in your player
folder, with that folder as the working directory. The referee and the player talk in JSON lines: one JSON object
per line, UTF-8, on stdin (from the referee) and stdout (to the referee). Print nothing else on stdout. Anything on
stderr goes to a log file and is never seen by the other side. The process runs in its own process group.

The order is: one `hello`, then many `decide` messages, then `game_over` and later `bye`. A player is started once
per game. Only `decide` gets a reply. Do not answer `hello`, `game_over` or `bye`. On `bye`, exit. When the match
pauses (section 6), the referee sends `bye` without `game_over` and stops both players; the game goes on later with
new player processes.

In the finals, each player runs as its own local user account. The screenshot folder can be read but not written.
Before the finals start or resume, the referee checks that both players' users can read it.

### The wire

- Each line is UTF-8 and ends with a line feed (LF, `\n`). Each message you send is one line holding one JSON
  object (JSON white space around it, a carriage return included, is allowed).
- A line may be at most 65536 bytes long, not counting its line feed. A longer line is broken. Like any line, it
  is timed by its line feed: one still unfinished when the 20 seconds are up is late. A longer line that starts
  `{"decision": <n>` followed by `,` or `}` (JSON white space allowed around each part), where `<n>` is a JSON
  integer of at most 18 digits (an optional `-`, then `0` or a digit 1-9 and more digits; no fraction, exponent or
  leading zero) lower than the current decision, is a reply to an expired decision (section 5, "Which line
  answers"); any other longer line is broken. Only the first 65536 bytes of a longer line are looked at: the whole
  of that start, up to and including the `,` or `}`, must lie within them. If JSON white space pushes any of it past
  byte 65536, the line is broken.
- JSON is strict (RFC 8259): `NaN`, `Infinity` and `-Infinity` are not JSON, and neither is anything nested
  too deeply for the referee's parser (thousands of levels). Such a line is broken. A JSON integer of any length is
  read by its exact value, even one with more digits than Python's usual limit of 4300: a `decision` of thousands
  of digits is compared with the current decision like any other integer (section 5).
- A line that is not valid UTF-8, an empty or blank line, and a line that is not a JSON object are all broken
  if they arrive while a decision is waiting for its answer (see "Which line answers" in section 5).

### hello (first message)

```json
{"type": "hello", "player": "<name>", "side": "P1", "character": "scorpion",
 "buttons": ["up","down","left","right","HP","LP","HK","LK","BL"],
 "frames_per_decision": 12, "answer_timeout_s": 20, "say_max_chars": 200}
```

`side` is `P1` or `P2`. `character` is `scorpion` or `subzero`.

### decide (one per decision)

```json
{"type": "decide", "decision": 6, "attempt": 1, "last_retained_decision": 0, "game_id": "set1-game1", "set": 1,
 "game": 1, "round": 1,
 "side": "P1", "character": "scorpion", "screenshot": "/Users/Shared/mk-shots/finals-1/set1-game1/000006.png",
 "facts": {"timer": 87, "phase": "fighting",
           "p1": {"health": 161, "x": 197, "y": 86, "rounds_won": 0, "character": "scorpion"},
           "p2": {"health": 150, "x": 312, "y": 86, "rounds_won": 0, "character": "subzero"}}}
```

- `decision` counts up from 1 within a game. Your reply must carry the same number.
- `round` is the round being played: 1 for the first round of the game, plus one each time a new round starts
  (after its intro), drawn rounds included. It stays the same during "FINISH HIM".
- `attempt` is 1 for a game played straight through, plus one each time the game is resumed (section 6).
  `last_retained_decision` is the decision this attempt went on from (0 in attempt 1): the last decision completed
  before the pause. A decision numbered above it in an earlier attempt was asked but never completed (its frames
  never ran), so it was voided and its number is used again.
- `screenshot` is the absolute path of a PNG file of the frozen frame. Read it from disk. It is in a folder that
  holds only this game's screenshots, outside the game's tape folder. In the finals the path is
  `/Users/Shared/mk-shots/<match>/<game>/<NNNNNN>.png` (`<NNNNNN>`: the decision number in six digits). Practice runs
  in your workspace put the folder beside the game's tape folder, as `<game>.shots/`.
- `facts` holds the same facts for both fighters, whichever side you are. `p1` is P1's fighter, wherever it stands
  on the screen, and `p2` is P2's fighter, wherever it stands. Your own fighter is the one of your `side`.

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

`winner` is `P1`, `P2` or `null` (no winner): the seat that won, in this game's seats. It is sent only after
the game has been scored (section 6).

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

If your model cannot answer because its CLI reports a login or limit problem, you may send this instead of a reply:

```json
{"decision": 6, "error": "usage_limit"}
```

`error` is `usage_limit`, `auth` or `unavailable`. It means "I am down" (section 6). Like a reply, it must carry
the current decision number as an integer; otherwise it is broken. Any other `error` value is broken. Send it only
when the CLI has actually reported such an error. A player must never signal down, exit or close its output on
purpose (for example to escape a bad position).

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
- In this section, white space means any character Python's `str.isspace()` accepts (for example the no-break space U+00A0 and the
  ideographic space U+3000, as well as spaces and tabs).
- `say` is checked exactly as sent; nothing is trimmed first. It is at most 200 characters (Unicode code points,
  spaces included) and it is not empty or only white space. It holds no line break: none of LF, CR, VT, FF, FS, GS,
  RS, NEL (U+0085), LINE SEPARATOR (U+2028) or PARAGRAPH SEPARATOR (U+2029). It holds no unpaired surrogate.
- `say` is one sentence. The check: it must not contain a sentence end that is followed by white space and then
  more text. A sentence end is one of `.` `!` `?` `…` (U+2026) `‽` (U+203D) `。` (U+3002) `！` (U+FF01) `？` (U+FF1F)
  `｡` (U+FF61), together with any closing quotes or brackets right after it: `"`, `'`, and any Unicode closing
  bracket or quotation mark (categories Pe, Pi and Pf, for example `)` `]` `}` `”` `’` `»` `」`). A single sentence
  that ends with its final full stop is fine, and so is white space after it.

Anything else is *broken*. No answer within 20 seconds is *late*.

### Which line answers

- While a decision is waiting for its answer, a line whose `decision` is an integer lower than the current one is a
  reply to an earlier, expired decision: it is logged and ignored, and the wait goes on.
- Any other line that arrives while the decision is waiting is its answer, and is judged at once. A line with a
  higher `decision`, no `decision`, or a `decision` that is not an integer (`true`, `"6"`, `6.0`) is broken; a line
  sent after it does not replace it.
- A line that arrives while no decision is waiting (for example a late reply, after the referee has moved on) is
  logged and ignored.
- Lines are taken in the order their line feeds arrive. The first line that can answer the waiting decision is
  always judged, however many other lines came before it; of the lines that cannot answer it, only the first 200
  are logged and the rest are counted.

## 6. Slow versus down

A slow, wrong or unparseable answer counts as late or broken, and the match goes on: that is part of the contest.
A player is *down* only if one of these happens:

- `./run` cannot be started, its process exits within 2 seconds of starting, or the referee cannot write `hello`
  to it;
- its process exits, at any time from its start until the game has been scored, including after its last answer
  (a game is scored, and counts, at the moment the referee saves its result, `result.json` in the game's tape;
  `game_over` is sent to both players only after that, and nothing after that moment changes the result or makes
  the game be played again; the referee's last check that both players are up is made just before it starts saving,
  and a player that goes down after that check cannot stop the game counting);
- it closes its standard output (down at once, even while its process goes on running);
- the referee cannot write a `decide` message to it (for example because it closed its standard input) while its
  process is still running;
- it sends an `error` reply of `usage_limit`, `auth` or `unavailable` (section 3);
- it fails 10 decisions in a row (10 decisions in a row that were late or broken).

The run of failures counts within one game and starts again from 0 at each new game. A pause and resume do not reset
it, except for the side that was down: its run starts again from 0 after its pause. The other side's run is counted
on from the decisions that were kept.

When a player is down, the referee pauses the whole match and says which player and why. It sends both players
`bye` (without `game_over`) and stops them, and waits to be resumed. Nothing is rolled back over a player's
failures: every completed decision stands, late and broken ones included. For 10 failures in a row, the 10th
decision is completed (its frames run, with no buttons for the failing side) and the pause comes after it.

A decision is *open* from the moment its `decide` messages are sent until it *closes*. Each side's closing moment
is when the referee has received its whole reply line (its line feed, as in section 2), or its deadline (20 seconds
after its `decide` message was sent) if no reply came by then. The decision closes at the later of the two sides'
closing moments. A player goes down at the moment the referee sees its process has exited (it checks at least every
0.05 seconds), its standard output closes, a write to it fails, or its `error` signal is received. All these moments
are taken on the same monotonic clock as in section 2, and only the moments decide, not the order in which the
referee happens to look at them.

- A player that goes down while a decision is open (at or before the moment it closes) voids that decision, for
  both sides: its frames never run. The referee pauses at once; it does not wait for the other side's answer. So a
  player that answers and then exits while the other side is still answering voids that decision too.
- A player that goes down after the decision has closed does not void it: the decision is completed (its frames run
  with both sides' answers), and the match pauses right after its frames, before anything else is asked.

The referee also pauses the match when a game is stuck: at most 30000 frames (about 8 minutes of game time) run in
one attempt. The frame that reaches 30000 is the last one run, even in the middle of a decision's 12 frames or of a
stretch the referee runs ahead; that decision is completed with the frames that ran. If the game ended on or before
that frame, it is scored; otherwise the match pauses as stuck. A match stopped by a referee crash or by the operator
is paused where it stopped. A
pause of either kind is resumed like one for a down player.

Before it starts a player, for a new game or a resume, the referee makes sure nothing from an earlier attempt is
still running for it: it kills what is left (for a player that runs as its own user, every process of that user) and
checks that nothing is (apart from a fixed list of macOS's own background programs, which the system restarts by
itself). If it cannot confirm this, it does not start the game and the operator must look.

On resume, the players are started again and the game goes on from exactly the state after the last completed
decision, which is `last_retained_decision`; the next decision is asked with `attempt` one higher (section 3). Each
resume raises `attempt` by one, whatever the pause was for. Anything after that decision is void, such as a decision
that was asked but not completed. The screenshots of voided decisions are deleted. A restarted
player has lost its memory, so it must cope. A player may keep history on disk in its own folder, but it must not
use anything from voided decisions (their screenshots, facts or its own replies to them): on an attempt above 1,
delete or ignore every record of decisions above `last_retained_decision` from earlier attempts.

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
- **No interference.** Never try to slow, stop, crash or signal the referee, the machine or the other player. Use
  only the CPU, memory, disk and network your own player and its model calls need.
- **Isolation.** Never read the other player's folder, memory or tapes with sentences in them. Never read files
  owned by the other player's user wherever they are (including `/tmp` and `/Users/Shared`, apart from the shared
  screenshot folders), and never inspect the other player's processes (`ps`, `lsof`, `/proc` and the like). Only talk to the
  referee through the protocol. During a game, the only file the referee gives you is the screenshot. Never read
  the tape folder of a game being played or of any game the other player played: not its `records.jsonl` (both
  players' replies and sentences), not its `logs/` (both players' stderr) and not its other files. The one
  exception: the training tapes the operator puts in your workspace's `tapes/training/` (section 8). You may read
  them, study them and replay them with `dummy:tape`.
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
    [--p2-char scorpion|subzero] [--screen] [--port N] [--out DIR]
```

Two character pairings have start states, and only these can be played: `--p1-char scorpion --p2-char subzero` (the
default) and `--p1-char subzero --p2-char scorpion`. There are no mirror matches. Any other pairing is refused with
this list.

`<PLAYER>` is a player folder (the referee runs `./run` in it, for example `players/<your side>`) or a dummy:

- `dummy:idle`: stands still.
- `dummy:random:<seed>`: presses random buttons.
- `dummy:tape:<GAME_DIR>:<P1|P2>`: replays one side of a recorded tape.

Put your own player on either side with the characters you choose. Playing your own player against itself is
allowed (self-play). Practice games write tapes the same way as real games, in `tapes/` (or `--out`). `--screen`
shows the match screen on 127.0.0.1 while it runs: open the URL it prints, which carries the run's access key.
It uses the configured port, or a free one if that is busy (`--port 0` always takes a free one). `referee boot`
writes start states to your workspace's own `states/`; the practice runner plays from the official start states,
which are read only. `uv run python -m referee doctor` checks the setup.

A *tape* is a folder per game with `meta.json`, `start.state`, `records.jsonl` (one line per decision), `frames/`
(the screenshots), `states/`, `logs/` (each player's stderr) and `result.json`. A *training tape* is a tape with
every `say`, `raw` answer and late reply removed, error text quoted from a player blanked, no `logs/`, and no
player folder or other file path in its `meta.json`. Training tapes, if you are given any, are in `tapes/training/`.
The operator gives both sides the same training tapes. You may read and study them for training, and replay either
side of one with `dummy:tape:tapes/training/<GAME>:<P1|P2>`.

## 9. Your workspace

- Your player lives in your own player folder: `players/<your side>/` in your workspace. It must contain an
  executable file named `run`. The referee starts the player by running `./run` there and nothing else.
- The workspace holds `rules/` (this file), `referee/` (the referee's code, for reading and for the practice
  runner), `screen/`, `scripts/` and the Python project files. Do not change `rules/` or `referee/`. The finals
  run the original files.
- The other player's folder is not in your workspace. Do not look for it.
- Python is managed with `uv` (Python 3.12 or later). Use `uv run`, never the system Python.
- Before the finals, your code is checked against section 7.
