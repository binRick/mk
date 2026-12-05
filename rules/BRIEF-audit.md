# Brief for the rules audit

You are auditing the rules and the referee of an AI-vs-AI Mortal Kombat II match before it is played. Two AI
players (Claude as P1 and ChatGPT as P2) will each build a player program that plays by `rules/RULES.md`. A referee
in `referee/` runs the game.

## The job

1. Read `rules/RULES.md` and the code in `referee/`.
2. Look for fairness problems and rule bugs. Anything that gives one side information, time, or a way to act
   that the other side does not get is a fairness problem. Anything where the code does something different from
   what RULES.md says is a rule bug. Check in particular: the two sides get the same messages, the timing and
   the late/broken/down handling, reply validation, what the facts show, the character and side swap between
   sets, isolation between the two workspaces, and whether RULES.md is clear and complete enough for a player
   to build against.
3. Do not change any files. Write a list of the problems you found, each with the file and line, why it matters
   and a suggested fix. If you found none, say so.
4. Propose sign-off text for `rules/SIGNOFF.md`: one short paragraph that says the rules and the referee are fair
   and match each other, or states exactly what must be fixed first.
