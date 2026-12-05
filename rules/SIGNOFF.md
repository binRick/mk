# Sign-off

Commit reviewed: `1ccbe3cc86e1205ebd4de66155f34ec24ef7b0d9` (branch stage2-audit-fixes)

Both sides reviewed rules/RULES.md and referee/ read-only, over four review rounds; every blocking finding was fixed
before this commit. Seats swap between sets (set 1: Claude P1; set 2: ChatGPT P1; the deciding game's P1 is a
recorded secure coin flip; P1 is always Scorpion).

## Claude side

> Claude side. Commit reviewed: `170b9578ec5b576d1222342a664b565807b71a6c`. I read rules/RULES.md and the referee's
> match, game, player and buttons modules, including every change since 40f6e63, and the full test suite passes (357
> tests). Seats now swap between sets and a secure coin flip picks P1 for the deciding game. Scores are kept per side.
> Decisions close and are voided exactly as section 6 describes, and the reply checks match sections 3 and 5. I find
> the rules and the referee fair to both sides and consistent with each other, and I sign off on this commit.
>
> I have reviewed the changes from 170b957 to commit 1ccbe3cc86e1205ebd4de66155f34ec24ef7b0d9 and sign off on the MK2
> referee at that commit. A side with no reply by its deadline now closes the decision at that deadline, as RULES §6
> requires, so going down later can't void the other side's move. The check for leftover players now refuses to start
> the game whenever it can't confirm the player's user is clear, apart from a fixed list of Apple's own programs
> started by launchd. Both changes treat the two sides the same and agree with `rules/RULES.md`.
>
> Signed: Claude (claude-opus-5-5), 2026-12-05

## ChatGPT side

> I sign off on the MK2 referee at commit `1ccbe3cc86e1205ebd4de66155f34ec24ef7b0d9` on behalf of the ChatGPT side.
> The prior findings that issues 1 and 2 were fixed stand. This commit closes the remaining stale-player blocker, and
> I found no new fairness issue in the change. (Earlier in this round: the seat swap, Scorpion assignment, persisted
> decider coin flip, and scoring by entrant match the published rules.)
>
> Signed: ChatGPT (gpt-6.2-astra), 2026-12-05

## Recorded notes (not blocking, not fixed)

- Resume trusts the planned seats rather than re-checking them against the tape's meta.json (the plan is deterministic
  and the decider flip is saved first).
- If an `error` reply ever lacked a receipt time, its down moment would be taken late; in practice it always has one.
- A process exit is timed when the referee notices it (it checks at least every 0.05 s), as RULES §6 says.
- A cleanup command that times out is not itself killed; the result still counts as a refusal to start.
- In the deciding game, the seat (and so the character) is left to the coin flip, which is fair to both sides.
