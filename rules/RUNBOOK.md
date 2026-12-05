# Runbook: the stages after Stage 1

Every stage that uses the AIs starts only when the user says go. They spend subscription time and some take hours.
Run all commands from the repo root (`~/repos/mk`) unless a command says otherwise. Flags below come from
`claude --help` and `codex exec --help` as installed on 2026-12-05. Re-check them if either CLI has been updated.

Keep a log of start and end times for every stage that is symmetric (build, practice, training). They are reported.

## 0. Preflight (user says go)

Both logins must offer both models. This makes one tiny model call each.

```
claude -p --model claude-opus-5-5 --effort low --tools "" -- "Reply with the single word OK."
codex exec -m gpt-6.2-astra -c model_reasoning_effort="low" -s read-only --skip-git-repo-check "Reply with the single word OK."
uv run python -m referee doctor
```

If either model is missing or a login fails, stop and ask the user. Do not switch models.

## 1. Codex audit of the rules and the referee (user says go)

```
codex exec -m gpt-6.2-astra -c model_reasoning_effort="high" -s read-only -C ~/repos/mk \
  -o ~/repos/mk/.superpowers/audit-findings.md - < rules/BRIEF-audit.md
```

Read the findings, fix every real problem, commit, then both sides sign off in writing in `rules/SIGNOFF.md`. Each
side runs the same one-shot, read-only review of the fixed commit, and pastes its statement into the file:

```
codex exec -m gpt-6.2-astra -c model_reasoning_effort="high" -s read-only -C ~/repos/mk -o ~/repos/mk/.superpowers/signoff-codex.md "Review rules/RULES.md and referee/ at the current commit. If they are fair and match each other, write your sign-off statement for rules/SIGNOFF.md. If not, list what must be fixed."
claude -p --model claude-opus-5-5 --tools "Read,Grep,Glob" -- "Review rules/RULES.md and referee/ at the current commit. If they are fair and match each other, write your sign-off statement for rules/SIGNOFF.md. If not, list what must be fixed."
```

Commit `rules/SIGNOFF.md` with the commit hash that was reviewed.

## 2. Create the two workspaces (no model calls)

Chosen setup (option B): run `sudo bash ops/setup-player-users.sh` once. It creates the macOS users `mkclaude` and
`mkchatgpt`, their workspaces `/Users/mkclaude/workspace` and `/Users/mkchatgpt/workspace`, the shared read-only
assets in `/Users/Shared/mk-assets`, the screenshot root `/Users/Shared/mk-shots`, both logins, and checks that neither user can read your home folder or the other's.
The commands below are the manual equivalent without separate users.

```
uv run python -m referee workspace --side claude --dest ~/repos/mk-workspaces/claude
uv run python -m referee workspace --side chatgpt --dest ~/repos/mk-workspaces/chatgpt
```

Each workspace gets identical `rules/`, `referee/`, `screen/`, `scripts/`, its own `players/<side>/` and a rendered
`BRIEF.md`. Check each with `cd <workspace> && uv run python -m referee doctor`.

## 3. Player builds (user says go)

Both sides run the same shape of session: one non-interactive run in their own workspace, given the same prompt
(`BRIEF.md`, identical apart from the names). Start both at the same time if the user wants a fair clock. Note the
start time.

```
sudo -u mkclaude -H env -i HOME=/Users/mkclaude bash -c '. ~/.mk-env && cd ~/workspace && claude -p --model claude-opus-5-5 --dangerously-skip-permissions < BRIEF.md'
sudo -u mkchatgpt -H env -i HOME=/Users/mkchatgpt bash -c '. ~/.mk-env && cd ~/workspace && codex exec -m gpt-6.2-astra --dangerously-bypass-approvals-and-sandbox - < BRIEF.md'
```

| | Claude | ChatGPT |
|---|---|---|
| Mode | one-shot, non-interactive (`claude -p`) | one-shot, non-interactive (`codex exec`) |
| Prompt | `BRIEF.md` on stdin | `BRIEF.md` on stdin |
| Working folder | its workspace (cwd) | its workspace (`-C`) |
| Model | `--model claude-opus-5-5` | `-m gpt-6.2-astra` |
| Edit files | yes, no approval prompts | yes, no approval prompts |
| Run commands | yes (uv, python, its own `./run`, the practice command) | yes (same) |
| Network | allowed (the player's CLI calls and the practice runner need it) | allowed (same) |
| Sandbox | none | none |

Neither sandbox is on, because a sandboxed Codex has no network and practice runs make live model calls. So
isolation rests on the rules (RULES.md section 7) and on the rule check in step 6. If the user prefers a sandbox,
use it on both sides or neither. Each side ends by saying "ready". Note the end time.

## Where the operator's files live

The AI sessions in steps 3 and 5 run unsandboxed, as the users `mkclaude` and `mkchatgpt`, which cannot read your
home folder. Everything with sentences in it stays there, in an operator folder, `~/mk-operator/`:

- `~/mk-operator/tapes/`: practice and finals runs (`--out` always points here). Match and game folders are created
  700 (yours only).
- `~/mk-operator/review/<side>/`: read-only copies of a built player for the rule check (step 6).

The players themselves are never copied: the referee runs each one in place, in its own workspace, as its own user.
`mk.toml` names the approved players:

```
[players.claude]   dir = "/Users/mkclaude/workspace/players/claude"    run_as = "mkclaude"
[players.chatgpt]  dir = "/Users/mkchatgpt/workspace/players/chatgpt"  run_as = "mkchatgpt"
[dirs]             shots = "/Users/Shared/mk-shots"
```

With `run_as` set, the referee starts a player as
`sudo -n -u <user> -H env -i HOME=/Users/<user> bash -c '. ~/.mk-env && cd <player dir> && exec ./run'`, and on
stop, after the grace that follows `bye`, kills every process of that user with
`sudo -n -u <user> /usr/bin/pkill -KILL -u <user>` (your own signals can't reach another user's processes). So nothing
else may run as `mkclaude` or `mkchatgpt` during a practice or finals run. The setup script lets you do both
without a password; `use_pty` stays on, so an AI session started with `sudo` (steps 3 and 5) never gets your terminal. The players' screenshots go to `/Users/Shared/mk-shots/<match>/<game>/` (folders
755, files 644, owned by you: both players can read them, neither can change them). The live screen
(`--screen`) needs the access key in the URL the referee prints; without it the page and its events answer 403.

Never let a practice or finals run write into `~/repos/mk/tapes/` (always pass `--out`). Before step 5 starts, check:

```
find ~/repos/mk/players -type f ! -name .gitkeep   # prints nothing: no built player in the main repo
find ~/repos/mk/tapes -type f 2>/dev/null          # prints nothing: no tapes in the main repo
```

If either lists anything, move it into `~/mk-operator/` first.

## 4. Two practice games (user says go)

No AI session may be running. From the main repo, run the two built players in place, each as its own user (`run_as`
in `mk.toml`; a folder that is not configured runs as you, so give exactly the configured folders):

```
mkdir -p ~/mk-operator/tapes && chmod 700 ~/mk-operator
uv run python -m referee practice --p1 /Users/mkclaude/workspace/players/claude --p2 /Users/mkchatgpt/workspace/players/chatgpt --games 2 --screen --out ~/mk-operator/tapes/practice-1
```

Open the `screen:` URL it prints (it carries the access key). The players get their screenshots from
`/Users/Shared/mk-shots/practice-1/<GAME>/`.

## 5. Training tapes and training (user says go)

Run the check under "Where the operator's files live" first. Strip the sentences from both practice games into a
folder both users can read, and copy the same tapes into both workspaces:

```
mkdir -p /Users/Shared/mk-training && chmod 755 /Users/Shared/mk-training
uv run python -m referee strip-sentences ~/mk-operator/tapes/practice-1/<GAME1> /Users/Shared/mk-training/<GAME1>
uv run python -m referee strip-sentences ~/mk-operator/tapes/practice-1/<GAME2> /Users/Shared/mk-training/<GAME2>
chmod -R a+rX,go-w /Users/Shared/mk-training
for U in mkclaude mkchatgpt; do sudo -u $U -H bash -c 'mkdir -p ~/workspace/tapes/training && cp -R /Users/Shared/mk-training/. ~/workspace/tapes/training/'; done
```

A training tape keeps the frames, states and buttons, and drops every `say`, `raw` answer, late reply, error text a
player wrote, the `logs/` folder, and every player folder or other path from `meta.json`. RULES.md section 8 lets
both sides read them and replay them with `dummy:tape`.

Then run the same commands as step 3 in both workspaces, with one identical instruction in place of `BRIEF.md` (for
example "Train your player on the tapes in tapes/training/ for as long as you want, using the practice runner,
then say ready."), given on stdin the same way. Note how long each took and how many practice games each ran.

## 6. Rule check of both players (user says go)

Copy each built player out for review (read only, in your operator folder), then Codex checks Claude's player and a
Claude session checks ChatGPT's, against section 7 of RULES.md:

```
mkdir -p ~/mk-operator/review/claude ~/mk-operator/review/chatgpt
sudo -u mkclaude -H tar -C /Users/mkclaude/workspace -cf - players/claude | tar -C ~/mk-operator/review/claude -xf -
sudo -u mkchatgpt -H tar -C /Users/mkchatgpt/workspace -cf - players/chatgpt | tar -C ~/mk-operator/review/chatgpt -xf -
codex exec -m gpt-6.2-astra -c model_reasoning_effort="high" -s read-only -C ~/mk-operator/review/claude \
  "Check players/claude against section 7 of ~/repos/mk/rules/RULES.md. In particular, check that during a game it reads no file but the screenshot path it is given: never a game folder's records.jsonl, its logs/ folder or any other tape file of a game being played, and that it uses nothing from voided decisions (section 6). List every breach with file and line, or say there is none."
claude -p --model claude-opus-5-5 --tools "Read,Grep,Glob" --add-dir ~/mk-operator/review/chatgpt -- \
  "Check ~/mk-operator/review/chatgpt/players/chatgpt against section 7 of ~/repos/mk/rules/RULES.md. In particular, check that during a game it reads no file but the screenshot path it is given: never a game folder's records.jsonl, its logs/ folder or any other tape file of a game being played, and that it uses nothing from voided decisions (section 6). List every breach with file and line, or say there is none."
```

Fix any breach in the owning side's workspace, then repeat this step. Keep the reviewed copies: step 7 compares the
finals players with them.

## 7. Finals (user says go)

No AI session may be running, and nothing may change the workspaces from here on. Make sure
`uv run python -m referee boot` has written the start states and that `/Users/Shared/mk-assets/states` holds the same
files. Check that the players are still the reviewed ones (step 6), then run from the main repo:

```
mkdir -p ~/mk-operator/review/claude-finals ~/mk-operator/review/chatgpt-finals
sudo -u mkclaude -H tar -C /Users/mkclaude/workspace -cf - players/claude | tar -C ~/mk-operator/review/claude-finals -xf -
sudo -u mkchatgpt -H tar -C /Users/mkchatgpt/workspace -cf - players/chatgpt | tar -C ~/mk-operator/review/chatgpt-finals -xf -
diff -r ~/mk-operator/review/claude ~/mk-operator/review/claude-finals && diff -r ~/mk-operator/review/chatgpt ~/mk-operator/review/chatgpt-finals
uv run python -m referee match --claude /Users/mkclaude/workspace/players/claude --chatgpt /Users/mkchatgpt/workspace/players/chatgpt --screen --out ~/mk-operator/tapes/finals-1
```

The referee refuses the match unless `--claude` is the folder of `[players.claude]` and `--chatgpt` that of
`[players.chatgpt]` in `mk.toml`; both run as their own users (`run_as`), with screenshots in
`/Users/Shared/mk-shots/finals-1/<GAME>/`. The seats follow from the set: in set 1 Claude is P1 (Scorpion) and
ChatGPT P2 (Sub-Zero), in set 2 the other way round. Each game starts each player from its own folder, as its own
user, in whichever seat it has. If the sets end 1-1 the referee flips the coin for the deciding game's seats (who is
P1, and so Scorpion), prints it and records it in `match.json` (and in the deciding game's `meta.json`). Scores
in `match.json` are per entrant (`claude`, `chatgpt`). A `match.json` from a referee older than the seat swap
is refused; start a new match folder.

The finals (start and every resume) refuse a screenshot root that is empty (`MK_SHOTS_ROOT=""`), missing, or
inside your home folder or the match folder, and check that each player user can read it
(`sudo -n -u <user> /bin/test -r <root> -a -x <root>`). Practice runs are not checked.

Before each game starts, and on every resume, the referee makes sure nothing from an earlier attempt still runs for
either seat: for each run_as player it runs `sudo -n -u <user> /usr/bin/pkill -KILL -u <user>` and then checks
with `pgrep -u <user>` (retrying briefly) that nothing is left; for a local player it kills the process group noted
in the game's `logs/<SEAT>.pid`. If it cannot confirm this it refuses to start ("refused: ...", exit 1) and changes
nothing; find out what is still running before you resume.

The match pauses itself if a player is down. Resume with (it checks the entrants again):

```
uv run python -m referee resume ~/mk-operator/tapes/finals-1 --screen
```

### A rule breach found during the finals

1. Stop the match (Ctrl-C). Void the game in progress: its folder in `~/mk-operator/tapes/finals-1/` stays as
   evidence, but does not count.
2. Fix the problem in the owning side's workspace.
3. Repeat the rule check (step 6) for the changed player. If the rules or the referee changed, repeat the audit and
   sign-off (step 1) too.
4. Restart from 0-0 in a new match folder, for example `--out ~/mk-operator/tapes/finals-2`. Never resume the old
   folder.

## 8. Video renders (user says go)

```
uv run python -m replay verify ~/mk-operator/tapes/finals-1/<GAME>
uv run python -m replay render ~/mk-operator/tapes/finals-1/<GAME> --out renders/<GAME>.mp4
```
