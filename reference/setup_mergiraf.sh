#!/usr/bin/env bash
# Install/register mergiraf (tree-sitter syntax-aware 3-way merge driver) globally
# and wire common source file extensions into each target Git repo's local
# .git/info/attributes without dirtying tracked files.
#
# Usage:
#   ./setup_mergiraf.sh /path/to/repo1 [/path/to/repo2 ...]
set -euo pipefail

BIN="${MERGIRAF_BIN:-$(command -v mergiraf || true)}"
if [ -z "$BIN" ]; then
  for p in /opt/homebrew/bin/mergiraf "$HOME/.local/bin/mergiraf" /usr/local/bin/mergiraf; do
    if [ -x "$p" ]; then BIN="$p"; break; fi
  done
fi
if [ -z "$BIN" ]; then
  echo "mergiraf not found; install via 'brew install mergiraf' or 'cargo install mergiraf'" >&2
  exit 1
fi

git config --global merge.mergiraf.name "mergiraf syntax-aware merge"
git config --global merge.mergiraf.driver "$BIN merge --git %O %A %B -s %S -x %X -y %Y -p %P -l %L"
git config --global merge.conflictStyle diff3

ATTRS='*.rs merge=mergiraf
*.ts merge=mergiraf
*.tsx merge=mergiraf
*.js merge=mergiraf
*.jsx merge=mergiraf
*.mjs merge=mergiraf
*.py merge=mergiraf
*.rb merge=mergiraf
*.go merge=mergiraf
*.json merge=mergiraf
*.toml merge=mergiraf
*.yml merge=mergiraf
*.yaml merge=mergiraf'

for repo in "$@"; do
  [ -d "$repo" ] || continue
  common="$(git -C "$repo" rev-parse --git-common-dir 2>/dev/null || true)"
  [ -n "$common" ] || continue
  case "$common" in /*) ;; *) common="$repo/$common" ;; esac
  mkdir -p "$common/info"
  f="$common/info/attributes"
  touch "$f"
  if ! grep -q "merge=mergiraf" "$f"; then
    printf '\n# mergiraf syntax-aware merge\n%s\n' "$ATTRS" >> "$f"
  fi
  echo "WIRED: $f"
done

echo "MERGIRAF_READY: $($BIN --version)"
