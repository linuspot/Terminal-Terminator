#!/bin/bash
# Pi Battle Royale - remove the game from a Pi. On the Pi, in a terminal:
#
#     curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_uninstall.sh | sudo bash
#
# Stops the agent (the screen and keyboard go back to normal), removes the
# service, the client window at startup and ~/battle (with the player).
# pygame and wlr-randr stay installed.
set -e

main() {

if [ "$(id -u)" != "0" ]; then
    echo "Run this with sudo."
    exit 1
fi
PLAYER_USER="${SUDO_USER:-}"
if [ -z "$PLAYER_USER" ] || [ "$PLAYER_USER" = "root" ]; then
    PLAYER_USER="$(getent passwd 1000 | cut -d: -f1)"
fi
HOME_DIR="$(getent passwd "$PLAYER_USER" | cut -d: -f6)"
GAME_DIR="$HOME_DIR/battle"
echo "== Removing Pi Battle Royale for user $PLAYER_USER"

# the agent: stopping it undoes any attack that is still active
if [ -f /etc/systemd/system/battle-agent.service ]; then
    systemctl disable --now battle-agent.service || true
    rm -f /etc/systemd/system/battle-agent.service
    systemctl daemon-reload
fi
pkill -f "$GAME_DIR/battle_" 2>/dev/null || true          # client window, task windows
pkill -f "python3 battle_client.py" 2>/dev/null || true
systemctl start lightdm 2>/dev/null || true               # in case the screen was still off

rm -f "$HOME_DIR/.config/autostart/terminal-terminator.desktop"
rm -f "$HOME_DIR/Desktop/Cheat_sheet.txt" "$HOME_DIR/Desktop/SCRAMBLED_KEYBOARD.txt"
if [ -f "$GAME_DIR/battle_agent.py" ] || [ -f "$GAME_DIR/battle_update.py" ]; then
    rm -rf "$GAME_DIR"
fi
rm -rf /etc/battle-royale                                  # left by older versions

echo "== Done. Pi Battle Royale is removed from this Pi."
}

main "$@" < /dev/null
