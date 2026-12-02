#!/bin/bash
# Pi Battle Royale - set up a Pi (new, reflashed, or someone's own). On the Pi, in a terminal:
#
#     curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_install.sh | sudo bash
#
# What it does:
#   - installs pygame and wlr-randr if they are missing
#   - downloads the game from GitHub into ~/battle
#   - installs the agent as a system service: it starts at boot, after
#     downloading the newest game from GitHub
#   - opens the client in a terminal window whenever the desktop starts
# Undo all of it with pi_uninstall.sh (same line, pi_uninstall.sh at the end).
set -e

# Everything is inside main(), so bash has read the whole script before running any of it
# (it arrives through a pipe).
main() {

GITHUB_REPO="linuspot/Terminal-Terminator"
RAW="https://raw.githubusercontent.com/$GITHUB_REPO/main"

if [ "$(id -u)" != "0" ]; then
    echo "Run this with sudo:  curl -sL $RAW/pi_install.sh | sudo bash"
    exit 1
fi
PLAYER_USER="${SUDO_USER:-}"
if [ -z "$PLAYER_USER" ] || [ "$PLAYER_USER" = "root" ]; then
    PLAYER_USER="$(getent passwd 1000 | cut -d: -f1)"
fi
HOME_DIR="$(getent passwd "$PLAYER_USER" | cut -d: -f6)"
GAME_DIR="$HOME_DIR/battle"
echo "== Setting up Pi Battle Royale for user $PLAYER_USER in $GAME_DIR"

# 1. what the game needs
if ! python3 -c "import pygame" 2>/dev/null || ! command -v wlr-randr >/dev/null; then
    echo "== Installing pygame and wlr-randr"
    apt-get install -y python3-pygame wlr-randr || {
        apt-get update && apt-get install -y python3-pygame wlr-randr
    } || echo "!! Could not install them: the tasks and screen attacks need them."
fi

# 2. the game
sudo -u "$PLAYER_USER" mkdir -p "$GAME_DIR"
curl -fsSL -o "$GAME_DIR/battle_update.py" "$RAW/battle_update.py"
chown "$PLAYER_USER": "$GAME_DIR/battle_update.py"
python3 "$GAME_DIR/battle_update.py"
if [ ! -f "$GAME_DIR/battle_agent.py" ]; then
    echo "!! The game did not download. Is there internet? Try again."
    exit 1
fi

# 3. the agent as a service: update first, then start; restarts if it crashes
cat > /etc/systemd/system/battle-agent.service <<EOF
[Unit]
Description=Pi Battle Royale agent (updates the game from GitHub first)
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$GAME_DIR
ExecStartPre=-/usr/bin/python3 -u $GAME_DIR/battle_update.py
ExecStart=/usr/bin/python3 -u $GAME_DIR/battle_agent.py
Restart=always
RestartSec=3
TimeoutStartSec=120

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable battle-agent.service
systemctl restart battle-agent.service

# 4. the client opens in a terminal window when the desktop starts
AUTOSTART="$HOME_DIR/.config/autostart"
sudo -u "$PLAYER_USER" mkdir -p "$AUTOSTART"
cat > "$AUTOSTART/terminal-terminator.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Terminal Terminator
Comment=Pi Battle Royale client
Exec=$GAME_DIR/battle_start_client.sh
Terminal=false
EOF
chown "$PLAYER_USER": "$AUTOSTART/terminal-terminator.desktop"

echo
echo "== Done. Reboot to start playing:  sudo reboot"
echo "   Remove it all again later with:"
echo "   curl -sL $RAW/pi_uninstall.sh | sudo bash"
}

main "$@" < /dev/null
