#!/bin/sh
# ShiftKey for SwiftBar: prints the lines ShiftKey writes to ~/.shiftkey/state.json.
F="$HOME/.shiftkey/state.json"
if [ -r "$F" ] && /usr/bin/plutil -extract menu raw -o - "$F" 2>/dev/null; then
  exit 0
fi
echo "SK ?"
echo "---"
echo "~/.shiftkey/state.json"
