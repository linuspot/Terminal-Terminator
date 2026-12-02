#!/bin/bash
# Opens the Pi Battle Royale client in a terminal window.
# Started automatically when the desktop starts (set up by pi_install.sh).
DIR="$(cd "$(dirname "$0")" && pwd)"

if [ "$1" != "--inside" ]; then
    # find a terminal program and run this script again inside it
    if command -v lxterminal >/dev/null; then
        exec lxterminal --title="Terminal Terminator" -e "$DIR/battle_start_client.sh --inside"
    elif command -v foot >/dev/null; then
        exec foot --title "Terminal Terminator" "$DIR/battle_start_client.sh" --inside
    elif command -v x-terminal-emulator >/dev/null; then
        exec x-terminal-emulator -e "$DIR/battle_start_client.sh" --inside
    fi
    echo "No terminal program found." >&2
    exit 1
fi

cd "$DIR"
if systemctl cat battle-agent >/dev/null 2>&1; then
    # wait until the Pi has downloaded the newest game and the agent runs
    if ! systemctl is-active --quiet battle-agent; then
        echo "Getting the newest game from the referee..."
        for _ in $(seq 1 120); do
            systemctl is-active --quiet battle-agent && break
            sleep 1
        done
    fi
fi
while true; do
    python3 battle_client.py
    echo
    read -r -p "The client stopped. Press Enter to start it again... " _
done
