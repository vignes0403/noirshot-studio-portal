#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"

case "${1:-status}" in
  status)
    echo "=== DOC LOCATIONS ==="
    echo "Resume Ptr   : $REPO_DIR/RESUME.md"
    echo "Master Index : $REPO_DIR/STUDIO_STATE.md"
    echo "Rulebook     : $REPO_DIR/AGENTS.md"
    echo "Branches     :"
    ls -1 "$REPO_DIR/branches/"*.md | sed 's/^/  - /'
    echo ""
    echo "=== UNCOMMITTED CHANGES (if edited by agy/manual) ==="
    git -C "$REPO_DIR" status -s -- RESUME.md STUDIO_STATE.md branches/ || true
    echo ""
    echo "=== LAST 10 AUDIT ENTRIES ==="
    git -C "$REPO_DIR" log -n 10 --pretty=format:"%C(yellow)%h%Creset %ad | %s" --date=short
    echo ""
    ;;
  diff)
    git -C "$REPO_DIR" log -p -n "${2:-2}" -- RESUME.md STUDIO_STATE.md branches/
    ;;
  sync)
    MSG="${2:-manual/agy doc sync}"
    if [ -z "$(git -C "$REPO_DIR" status --porcelain -- RESUME.md STUDIO_STATE.md branches/)" ]; then
      echo "No doc changes to commit."
      exit 0
    fi
    git -C "$REPO_DIR" add RESUME.md STUDIO_STATE.md branches/
    git -C "$REPO_DIR" commit -m "sync [$(date '+%Y-%m-%d %H:%M:%S')]: $MSG"
    echo "Committed doc snapshot cleanly."
    ;;
  *)
    echo "Usage: ./audit.sh [status | diff [N] | sync \"note\"]"
    ;;
esac
