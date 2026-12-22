#!/usr/bin/env bash
DOCS_DIR="/home/vigneswaran-m/agent-workspace/studio-docs"
if command -v code >/dev/null 2>&1; then
  exec code --new-window "$DOCS_DIR" "$DOCS_DIR/STUDIO_STATE.md"
else
  exec xdg-open "$DOCS_DIR"
fi
