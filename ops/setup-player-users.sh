#!/usr/bin/env bash
# One-time setup for runbook option B: each AI builds and runs as its own macOS user.
#   mkclaude   -> /Users/mkclaude/workspace   (Claude's workspace, claude CLI)
#   mkchatgpt  -> /Users/mkchatgpt/workspace  (ChatGPT's workspace, codex CLI)
# Neither user can read your home folder or the other's. Both read only /Users/Shared/mk-assets
# (ROM, emulator core, start states, claude binary) and /Users/Shared/mk-shots (the screenshots the referee
# gives them during practice and finals runs, written by you). Both have network access.
#
# Run it yourself in a terminal (it asks for your password, a Claude token and a Codex browser login):
#   sudo bash ~/repos/mk/ops/setup-player-users.sh
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
OP="${SUDO_USER:?run with sudo from your own account}"
OP_HOME="$(dscl . -read /Users/"$OP" NFSHomeDirectory | awk '{print $2}')"
REPO="$OP_HOME/repos/mk"
ASSETS=/Users/Shared/mk-assets
ROM_SRC="$OP_HOME/Downloads/Mortal Kombat II (U) (V1.1).zip"
CORE_SRC="$REPO/cores/snes9x_libretro.dylib"
CLAUDE_SRC="$(readlink -f "$OP_HOME/.local/bin/claude")"
CODEX=/opt/homebrew/bin/codex
SHOTS=/Users/Shared/mk-shots
SAFE_PATH="$ASSETS/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

echo "== 1. shared read-only assets in $ASSETS"
mkdir -p "$ASSETS/bin" "$ASSETS/states"
cp "$ROM_SRC" "$ASSETS/"
cp "$CORE_SRC" "$ASSETS/"
cp "$REPO"/states/start-*.state "$ASSETS/states/"
cp "$CLAUDE_SRC" "$ASSETS/bin/claude"
chown -R root:wheel "$ASSETS"
chmod -R a+rX,go-w "$ASSETS"

echo "== 1b. the players' screenshot root, yours, readable by them: $SHOTS"
mkdir -p "$SHOTS"
chown "$OP" "$SHOTS"
chmod 755 "$SHOTS"

echo "== 2. group mkplayers and the two users"
if ! dscl . -read /Groups/mkplayers >/dev/null 2>&1; then
  dseditgroup -o create -r "MK players" mkplayers
fi
GID="$(dscl . -read /Groups/mkplayers PrimaryGroupID | awk '{print $2}')"
for U in mkclaude mkchatgpt; do
  if ! id "$U" >/dev/null 2>&1; then
    sysadminctl -addUser "$U" -fullName "MK $U" -password "$(openssl rand -base64 24)" -home "/Users/$U"
    createhomedir -c -u "$U" >/dev/null
  fi
  dscl . -create /Users/"$U" PrimaryGroupID "$GID"     # not in group staff, so your home (drwxr-x--- staff) is closed to it
  dscl . -create /Users/"$U" IsHidden 1                 # not on the login window
  dseditgroup -o edit -d "$U" -t user staff 2>/dev/null || true
  chown -R "$U":mkplayers "/Users/$U"
  chmod 700 "/Users/$U"
  # the only environment the AI session gets (sudo resets everything else)
  cat > "/Users/$U/.mk-env" <<EOF
export PATH="$SAFE_PATH"
export DISABLE_AUTOUPDATER=1
EOF
  chown "$U":mkplayers "/Users/$U/.mk-env"; chmod 600 "/Users/$U/.mk-env"
done

echo "== 3. let $OP start commands as the two users without a password (only as them)"
# use_pty stays on (the default): an unsandboxed AI session started with sudo never gets your terminal. The referee
# cleans up a run_as player with: sudo -n -u <user> /usr/bin/pkill -KILL -u <user>
# Written to a temp file and checked there; only a rule that passes visudo is installed (mode 440).
RULE_TMP="$(mktemp /private/tmp/mk-players.sudoers.XXXXXX)"
printf '%s ALL=(mkclaude,mkchatgpt) NOPASSWD: ALL\n' "$OP" > "$RULE_TMP"
if ! visudo -cf "$RULE_TMP"; then rm -f "$RULE_TMP"; echo "sudoers rule failed visudo; nothing installed" >&2; exit 1; fi
install -o root -g wheel -m 440 "$RULE_TMP" /etc/sudoers.d/mk-players
rm -f "$RULE_TMP"

echo "== 4. workspaces"
for SIDE in claude chatgpt; do
  U="mk$SIDE"; DEST="/Users/$U/workspace"
  if [ -e "$DEST" ]; then echo "$DEST exists, leaving it"; continue; fi
  STAGE="$(mktemp -d /private/tmp/mk-stage.XXXXXX)/ws"; chown "$OP" "$(dirname "$STAGE")"
  sudo -u "$OP" -H bash -c "cd '$REPO' && /opt/homebrew/bin/uv run python -m referee workspace --side $SIDE --dest '$STAGE'"
  # point mk.toml at the shared assets instead of your home folder (boot writes to the workspace's own states/)
  sudo -u "$OP" /usr/bin/python3 - "$STAGE/mk.toml" "$ASSETS" <<'PY'
import re, sys
p, assets = sys.argv[1], sys.argv[2]
s = open(p).read()
s = re.sub(r'(\[rom\][^\[]*?path = )"[^"]*"', lambda m: m.group(1) + '"' + assets + '/Mortal Kombat II (U) (V1.1).zip"', s, flags=re.S)
s = re.sub(r'(\[core\][^\[]*?path = )"[^"]*"', lambda m: m.group(1) + '"' + assets + '/snes9x_libretro.dylib"', s, flags=re.S)
s = re.sub(r'(?m)^start_states = "[^"]*"', 'start_states = "' + assets + '/states"', s)
open(p, "w").write(s)
PY
  if grep -q "$OP_HOME" "$STAGE/mk.toml"; then echo "mk.toml still names $OP_HOME" >&2; exit 1; fi
  mv "$STAGE" "$DEST"
  chown -R "$U":mkplayers "$DEST"
done

echo "== 5. logins"
echo "Claude: in ANOTHER terminal, as yourself, run:  claude setup-token"
echo "then paste the token here (hidden) and press Enter:"
read -rs TOKEN; echo
# keep only the token itself: stray keystrokes (an arrow key, a newline) would break it silently
TOKEN="$(printf '%s' "$TOKEN" | grep -oE 'sk-ant-oat01-[A-Za-z0-9_-]+' | head -1 || true)"
[ -n "$TOKEN" ] || { echo "no token found in what was pasted" >&2; exit 1; }
printf 'export CLAUDE_CODE_OAUTH_TOKEN=%q\n' "$TOKEN" >> /Users/mkclaude/.mk-env
unset TOKEN
echo "ChatGPT: a Codex login for mkchatgpt starts now; open the URL it prints and sign in."
sudo -u mkchatgpt -H env -i HOME=/Users/mkchatgpt bash -c ". ~/.mk-env && cd ~/workspace && $CODEX login"

echo "== 6. checks"
fail=0
as() { sudo -u "$1" -H env -i HOME="/Users/$1" bash -c ". ~/.mk-env && cd ~/workspace && $2"; }
for U in mkclaude mkchatgpt; do
  OTHER=$([ $U = mkclaude ] && echo mkchatgpt || echo mkclaude)
  if as $U "ls '$OP_HOME' >/dev/null 2>&1"; then echo "FAIL $U can read $OP_HOME"; fail=1; else echo "ok   $U cannot read $OP_HOME"; fi
  if as $U "ls /Users/$OTHER >/dev/null 2>&1"; then echo "FAIL $U can read /Users/$OTHER"; fail=1; else echo "ok   $U cannot read /Users/$OTHER"; fi
  as $U "/opt/homebrew/bin/uv run python -m referee doctor" || { echo "FAIL doctor as $U"; fail=1; }
done
as mkclaude 'claude -p --model claude-opus-5-5 --effort low --tools "" -- "Reply with the single word OK."' || { echo "FAIL claude login"; fail=1; }
as mkchatgpt 'codex exec -m gpt-6.2-astra -c model_reasoning_effort="low" -s read-only "Reply with the single word OK."' || { echo "FAIL codex login"; fail=1; }
[ $fail = 0 ] && echo "ALL CHECKS PASSED" || { echo "SOME CHECKS FAILED"; exit 1; }
