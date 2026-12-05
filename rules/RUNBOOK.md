# Runbook: the stages after Stage 1

Every stage that uses the AIs starts only when the user says go. They spend subscription time and some take hours.
Run all commands from the repo root (`~/repos/mk`) unless a command says otherwise. Flags below come from
`claude --help` and `codex exec --help` as installed on 2026-12-05. Re-check them if either CLI has been updated.

Keep a log of start and end times for every stage that is symmetric (build, practice, training). They are reported.

## 0. Preflight (user says go)

Both logins must offer both models. This makes one tiny model call each.

```
claude -p --model claude-opus-5-5 --effort low --tools "" "Reply with the single word OK."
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
claude -p --model claude-opus-5-5 --tools "Read,Grep,Glob" "Review rules/RULES.md and referee/ at the current commit. If they are fair and match each other, write your sign-off statement for rules/SIGNOFF.md. If not, list what must be fixed."
```

Commit `rules/SIGNOFF.md` with the commit hash that was reviewed.

## 2. Create the two workspaces (no model calls)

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
cd ~/repos/mk-workspaces/claude && claude -p --model claude-opus-5-5 --dangerously-skip-permissions < BRIEF.md
cd ~/repos/mk-workspaces/chatgpt && codex exec -m gpt-6.2-astra -C ~/repos/mk-workspaces/chatgpt --dangerously-bypass-approvals-and-sandbox - < BRIEF.md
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

## 4. Two practice games (user says go)

Run in the main repo with each built player copied to `players/<side>/` (copy each workspace's `players/<side>/`):

```
cp -R ~/repos/mk-workspaces/claude/players/claude/. players/claude/
cp -R ~/repos/mk-workspaces/chatgpt/players/chatgpt/. players/chatgpt/
uv run python -m referee practice --p1 players/claude --p2 players/chatgpt --games 2 --screen --out tapes/practice-1
```

## 5. Training tapes and training (user says go)

Strip the sentences from both practice games and give both sides the same tapes and the same instruction:

```
uv run python -m referee workspace --side claude --dest ~/repos/mk-workspaces/claude --tapes tapes/practice-1/<GAME1> tapes/practice-1/<GAME2>
uv run python -m referee workspace --side chatgpt --dest ~/repos/mk-workspaces/chatgpt --tapes tapes/practice-1/<GAME1> tapes/practice-1/<GAME2>
```

Then run the same commands as step 3 in both workspaces, with one identical instruction in place of `BRIEF.md` (for
example "Train your player on the tapes in tapes/training/ for as long as you want, using the practice runner,
then say ready."), given on stdin the same way. Note how long each took and how many practice games each ran.

## 6. Rule check of both players (user says go)

Codex checks Claude's player, and a Claude session checks ChatGPT's, against section 7 of RULES.md:

```
codex exec -m gpt-6.2-astra -c model_reasoning_effort="high" -s read-only -C ~/repos/mk-workspaces/claude \
  "Check players/claude against section 7 of rules/RULES.md. List every breach with file and line, or say there is none."
claude -p --model claude-opus-5-5 --tools "Read,Grep,Glob" --add-dir ~/repos/mk-workspaces/chatgpt \
  "Check ~/repos/mk-workspaces/chatgpt/players/chatgpt against section 7 of ~/repos/mk/rules/RULES.md. List every breach with file and line, or say there is none."
```

Fix any breach in the owning side's workspace, then repeat this step.

## 7. Finals (user says go)

Copy the final players into the main repo's `players/`, make sure `uv run python -m referee boot` has written the
start states, and run:

```
uv run python -m referee match --p1 players/claude --p2 players/chatgpt --screen --out tapes/finals-1
```

The match pauses itself if a player is down. Resume with:

```
uv run python -m referee resume tapes/finals-1 --screen
```

### A rule breach found during the finals

1. Stop the match (Ctrl-C). Void the game in progress: its folder in `tapes/finals-1/` stays as evidence, but does
   not count.
2. Fix the problem in the owning side's workspace, and copy the fixed player to `players/<side>/`.
3. Repeat the rule check (step 6) for the changed player. If the rules or the referee changed, repeat the audit and
   sign-off (step 1) too.
4. Restart from 0-0 in a new match folder, for example `--out tapes/finals-2`. Never resume the old folder.

## 8. Video renders (user says go)

```
uv run python -m replay verify tapes/finals-1/<GAME>
uv run python -m replay render tapes/finals-1/<GAME> --out renders/<GAME>.mp4
```
