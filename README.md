# Terminal-Terminator

Terminal battle royale made for raspberry pi's. only works on pi's model 3 or higher.

**Put it on a Pi** (Raspberry Pi OS with desktop, internet), in a terminal:

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_install.sh | sudo bash
```

| File | Runs on | What it does |
|---|---|---|
| `battle_agent.py` (v0.9) | every player Pi, as root (service `battle-agent`) | Receives attacks, opens the defence task or duel, runs the screen, keyboard and mouse effects, talks to the referee |
| `battle_client.py` (v0.9) | every player Pi, opens by itself on the desktop | The command prompt players type attacks into; shows your points; runs your side of a duel; asks a new player's name |
| `battle_games.py` | every player Pi | The task windows and duels (pygame) and the virus overlay. Started by the agent and client |
| `battle_update.py` | every player Pi, at boot | Downloads the newest game from GitHub before the agent starts |
| `battle_start_client.sh` | every player Pi, at login | Opens the client in a terminal window |
| `referee.py` (v0.9) | its **own** machine (spare Pi or laptop) | Game mode, players, points, deaths, virus, plant / winner, ledger |
| `pi_install.sh` / `pi_uninstall.sh` | run from GitHub on a Pi | Put the game on a Pi / remove it again |

**The game lives on GitHub.** You change the files on the laptop and push them; the Pis download the newest version every time they start. No SSH, no copying files.

## Putting the game on a Pi

Any Pi with Raspberry Pi OS (desktop) and internet, also one someone brings along. On the Pi, open a terminal and paste:

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_install.sh | sudo bash
```

Then `sudo reboot`. The client window opens on the desktop and asks for a player name. (The referee shows this line too: type `setup`.)

The installer installs pygame and wlr-randr if they're missing, downloads the game into `~/battle`, makes the agent a system service that starts at boot, and makes the client open on the desktop. After a reflash, run the line again.

**Removing it** (the screen and keyboard go back to normal; `~/battle` with the player is deleted):

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_uninstall.sh | sudo bash
```

## Updating the game

Push the changes to GitHub and **restart the Pis** (or, without a reboot: `sudo systemctl restart battle-agent`, then restart the client). At every start the Pi downloads the game and replaces only the files that changed. Without internet it tries for 30 seconds, then starts with the files it has.

What a Pi takes from GitHub: `battle_agent.py`, `battle_client.py`, `battle_games.py`, `battle_update.py`, `battle_start_client.sh` and the `assets` folder. Never a Pi's `battle_config.json` (its player). `.gitignore` keeps your own `battle_config.json`, the ledger and logs off GitHub.

## Starting a game

1. On the referee machine (put the ledger on a USB stick if you can):

   ```bash
   python3 referee.py --ledger /media/usb/ledger.jsonl
   ```

   On Windows, use `py` instead of `python3`. A brand-new referee starts in versus; `new game` (or `new game coop`) starts a fresh game.
2. Switch on the Pis. Each one updates itself, starts the agent, and opens the client window on the desktop.

   If this Pi was used before and not reflashed, the same player continues. After a reflash (and the install line), the client window asks the new person for a name: they become a new player.
3. In the referee, set the seating order, going around the table so that **each next name sits to the right of the one before** (the bomb is passed left and right by this order; `status` shows everyone's left | right neighbours):

   ```text
   seat Alice, Bob, Cara
   ```

Closed the client by accident? Press Enter in its window to start it again. The agent's messages: `journalctl -u battle-agent -f` in a terminal on the Pi.

If the referee is stopped or crashes, the game pauses. The agents refuse attacks, and timers and the countdown hold. Start it again and it continues from the ledger. Agents reconnect by themselves.

Only run **one** referee on a network. Windows even lets two referees start on the same PC, and then both get half the messages.

## Players and reflashing

- The agent stores the player's name and ID in `battle_config.json`. Restarting the agent keeps the player.
- A reflash wipes that file, so the next person at that Pi is a **new player**. The previous player of that Pi leaves the game: they stay in the ledger but are no longer counted. The new player takes over their seat.
- Names must be unique among the players currently in the game.

## Game modes

| Mode | Who attacks | Recovering others | How it ends |
|---|---|---|---|
| `coop` | only the enemy (the referee machine; the enemy script is not built yet) | yes, `recover <attack> <name>` undoes an attack on a teammate early | the plant dies when everyone has fallen |
| `versus` | players attack each other | no | the last player standing wins |
| `versus teams` | not built yet | | |

## Points (versus)

- Everyone starts with **5 points**. Every **30 seconds** you are alive (and your Pi is on) you get points: **1 the first time, then 2, then 3**, one more each time (counted from the start of the game, so after 10 minutes everyone alive gets 20 every 30 seconds).
- An attack **costs points**; stronger attacks cost more (see the table below). Not enough points: the attack isn't sent.
- When you attack, a coin decides what happens (50/50):
  - **Task:** the defender gets a task. Win it: the attack is stopped and **they get the points you paid**. Lose it: the attack hits them.
  - **Duel:** you play a duel against each other. **The loser gets the attack.** If the defender wins, they get the points you paid and your own attack hits you. If you win, the attack hits them and **you get half your points back** (rounded up).
- A draw: nobody is hit, nobody gets points. A duel that never starts (the other Pi doesn't join): you get your points back.
- You can be hit by several attacks at once: several tasks, duels and bombs can be open on one screen at the same time (task windows are fullscreen, so a newer task covers an older one; duels and bombs open in normal windows).
- No lives, no revives: dead is dead.
- `points` in the client shows yours; the prompt shows them too. The referee's `status` lists everyone's.
- Prices: `ATTACK_PRICE` in `battle_games.py`; start, income and the coin: `POINTS_START`, `POINTS_INCOME`, `POINTS_INCOME_STEP`, `POINTS_EVERY`, `DUEL_CHANCE` (same file).
- In coop the enemy attacks for free and it is always a task.

## Attacks

| Command | What happens | Lasts | Level | Costs |
|---|---|---|---|---|
| `attack screen <name>` | The screen blinks off: 2 s off, 2 s on, 3 s off, then back on (the desktop keeps running) | 7 s | 1 | 2 |
| `attack flip <name>` | The screen turns upside down | 20 s | 1 | 2 |
| `attack rotate <name>` | The screen turns 90° every 4 seconds | 10 s | 2 | 5 |
| `attack keyboard <name>` | The keyboard does nothing; the mouse still works | 10 s | 2 | 5 |
| `attack cursor <name>` | The mouse pointer keeps drifting slowly in a wandering direction | 2 min | 2 | 5 |
| `attack layout <name>` | Letter and number keys are scrambled together, the arrow keys among themselves; a cheat sheet appears on their desktop | 1 min | 3 | 6 |
| `attack bomb <name>` | A bomb window with a timer: cut the right wire or pass it on, or die | 60 s | 3 | 12 |
| `attack virus <name>` | The screen slowly turns black, then the player dies | 5 min | 4 | 45 |

- The level sets how hard the task or duel is. Durations: `EFFECT_SECONDS` in `battle_agent.py` (the screen's blink pattern: `SCREEN_BLINKS`). Levels: `ATTACK_TIER` in `battle_games.py`.
- Attacking again while an attack is still active restarts its time.
- **The cursor attack** is only a nuisance: it doesn't make you DOWN, so it can't kill. The pointer still follows your mouse, it just keeps sliding (`CURSOR_SPEED` in `battle_agent.py`).
- **The layout attack:** every letter and number key types a different letter or number (a number key can type a letter). The arrow keys are swapped only among themselves (UP might become LEFT, LEFT might become RIGHT...), and none stays the same. SPACE, ENTER, BACKSPACE, ESC and SHIFT keep working. While it lasts, `Cheat_sheet.txt` is on the victim's desktop: a picture of the keyboard with what each key types now, a list "to type A, press …" and where each arrow goes. It is removed when the attack ends. Hidden in the list is the secret vaccin line (see below).
- **The bomb** (a hot potato) goes through the coin flip like any attack. When it lands, a bomb window opens with a **60-second timer**:
  - **Four wires** start on the left (only their very first bit has its own colour; the rest of all four is the same colour), cross and loop, and end on the right: three on EXPLODE, one on DEFUSE. **Click the beginning** of the wire you think ends on DEFUSE. Right: defused, and you get **75% of everything paid for this bomb** (the 12 to send it plus every pass), rounded up. Wrong: it explodes.
  - **Or pass it** left or right (the arrows) to the next living neighbour whose Pi is on. The first pass costs **3** points, each next pass of the same bomb **1 more**. Passing back is allowed. The timer keeps running: the next player gets the time that is left.
  - When it explodes (time up or wrong wire), whoever holds it **dies** and their screen turns black.
  - Several bombs can be around at once, also several windows on one screen. Closing a bomb window doesn't help: it opens again.
  - Its tasks and duels are level 3. Prices and the timer: `SPECIAL_PRICE` and the `BOMB_...` settings in `battle_games.py`. Try the window: `python3 battle_games.py bomb 123 80 3` on the Pi's desktop.
- **The virus:** 8 × 6 black blocks appear one at a time over 5 minutes (`VIRUS_DURATION` in the referee). Fully black = dead. After 2 minutes (`VIRUS_SPREAD_AFTER`) it jumps to both seat neighbours, unless they are dead, already infected or vaccinated.
- **The secret vaccin** (don't tell the players): the layout attack's cheat sheet has the line `VACCIN -> there_is_no_virus` hidden among the keys, and the Brawl duel's intro hides it as a fake move (`[vaccin] there_is_no_virus`) in its wall of moves. Typing `there_is_no_virus` in the client (not in its help) opens a small window to buy the vaccin. It needs at least **60 points** and takes **all** your points. It cures the virus if you have it and makes you **immune** for the rest of the game (virus attacks on you are refused, and it doesn't spread to you). The price: you can **no longer defuse bombs** (clicking the wires does nothing), so passing it on is your only way out. The referee's `status` shows IMMUNE. Settings: `VACCIN_PRICE` and `VACCIN_COMMAND` in `battle_games.py`. Note: the GitHub repository is public, so anyone who reads the code can find it.
- Dead players cannot attack. When the agent stops or a new game starts, everything is restored.

## Tasks

Every task window and duel starts with an **intro screen**: the game's name, a short explanation (with the real numbers for this difficulty, or which side you are in a duel), the controls as key caps and a 5-second countdown. Each game's keys are in its `CONTROLS` list in `battle_games.py`. The game begins at 0. The length is `INTRO_SECONDS` in `battle_games.py`. A task's own time limit starts after the intro.

Task windows open **fullscreen**: on a Pi 3 that runs at about 60 frames per second, while a big normal window manages only about 19. **Duels open in a normal 640 × 480 window** that you can drag around; several duels can be open at once and the attacker can keep typing in the client while dueling (`DUEL_SCALE` in `battle_games.py`). The graphics chip enlarges the duel picture, like in fullscreen; how smooth it is on a Pi 3 is not measured yet. Press **Esc** to close a task or duel (that counts as giving up). For a normal task window, on a laptop for example, start the agent or client with `BATTLE_WINDOWED=1`.

**When the coin says task**, a task window pops up on the defender's screen **before** the attack lands. They have 30 seconds after the intro (`SAVE_TASK_SECONDS` in `battle_agent.py`). Win it and the attack never happens; lose it, close it or let the time run out, and it hits. If their keyboard is already off, the task is one of the mouse-only ones (simon, odd one out, steady hand). The attacker doesn't play a task.

| Task | How to play | Difficulty 1 / 2 / 3 / 4 |
|---|---|---|
| quicktime | A needle goes round. Press SPACE when it is in the bright zone | needle faster, zone smaller, 1 / 2 / 3 / 3 hits in a row |
| simon | Four dark squares light up one by one; click them in the same order | sequence of 3 / 5 / 6 / 7, lit shorter |
| basket | LEFT / RIGHT arrows move the basket between 5 lanes; catch the falling balls | catch 6 / 10 / 12 / 15, fall faster, 3 / 3 / 3 / 2 misses allowed |
| balance | Gusts push a pole over; LEFT / RIGHT push its top back. Don't let it fall | hold on 6 / 9 / 11 / 13 s, stronger gusts and a faster fall |
| oddone | Same-colour squares, one a slightly different shade; click it (mouse). 1 in 10 times: your fighter's heads, one slightly different (easter egg, `HEADS_CHANCE`) | 5×5 / 7×7 / 8×8 / 10×10, smaller difference (`SHADE`), 2 / 3 / 3 / 3 rounds |
| steady | Put the glove on START and follow the path to GOAL without touching the edge (mouse) | path 18 / 12 / 9 / 7 pixels wide, 2 / 3 / 4 / 4 bends |

Try a task on its own (in a terminal on the Pi's desktop):

```bash
python3 battle_games.py task quicktime 2
```

## Duels

**When the coin says duel**, a random duel opens on both Pis; the defender can't refuse. **The loser gets the attack** (see Points for who gets what).

For testing you can choose the duel: put its name at the end, like `attack flip Bob pong`. Duels: `pong`, `penalty`, `brawl`, `maze`, `hidnogg`. It only counts if the coin says duel.

- A draw means nobody gets hit.
- If the other Pi doesn't join within 15 seconds, the duel is called off and the attacker gets their points back.
- Closing the duel window counts as giving up.

| Duel | Controls | How to win |
|---|---|---|
| **Pong** | UP / DOWN | One goal. The ball starts slow and keeps getting faster |
| **Penalty** | LEFT / RIGHT, SPACE to lock in | The defender keeps goal and picks a spot first; then the attacker shoots. Goal = attacker wins, save = keeper wins. 2 / 3 / 4 / 5 spots for attack difficulty 1 / 2 / 3 / 4 |
| **Brawl** | 22 moves: tap arrows, then SPACE (F = towards the opponent). Hold DOWN to block | Empty the other's yellow health bar; after 60 s, most health wins. Moves, combos and **damage** are all in the `BRAWL_MOVES` table in `battle_games.py` |
| **Mazewalkers** | ARROWS push you (ice: you keep sliding) | Same maze for both (9 × 5 cells), you see each other. Touch a wall and you're out; reach the yellow flag first. If the other one crashes, you win |
| **Hidnogg** | ARROWS move, UP jump, SPACE stab | 5 screens; you start in the middle. The attacker runs right, the defender runs left. One stab kills (back after 2.5 s). Only whoever made the last kill may run on to the next screen; run off the last one to win. Swords that meet bounce off |

The attacker's Pi runs the duel and the defender's Pi joins over TCP: each duel gets its own port from **5004-5053**, so one Pi can host several duels at once.

## Pixel art

Every image the games can use, with file names and exact sizes, is listed in [PIXELART.md](PIXELART.md).
Put the PNG files in an `assets` folder next to `battle_games.py`. Anything missing is drawn with simple shapes.

## Rules (top of `referee.py`, guesses, tune them)

- While any attack is active the player is **DOWN** (the referee's `status` shows for how long). Being down never kills: only the **virus** and the **bomb** do.
- Recovering another player never counts from your own Pi. The agent and the referee both check where the request came from.
- Coop: the plant loses up to `PLANT_DRAIN_PER_MINUTE` (2) health per minute, scaled by the share of players who are down or dead. When nobody is left standing, a `FINAL_COUNTDOWN` (45 s) starts. Any player getting back up cancels it. The mechanism hook does nothing yet (`MECHANISM_ENABLED = False`).
- A Pi that is switched off while alive counts as absent, not dead.

## Referee commands

| Command | What it does |
|---|---|
| `status` | Show the players, the mode, and the plant or the winner |
| `new game` / `new game versus` / `new game coop` | Start a new game, versus unless you name coop (asks for `yes`) |
| `mode` | Show the current mode |
| `seat A, B, C` | Set the seating order (each next name sits to the right of the one before) |
| `rename Old -> New` | Rename a player |
| `revive Name` | Bring a down or dead player back |
| `give 20` / `give 20 Name` | Give points by hand (for a round that drags on): to everyone who is not dead, or to one player. It is saved in the ledger |
| `log [n]` | Show the last n ledger lines |
| `setup` | The lines that put the game on a Pi and remove it again |
| `help` | List the commands |
| `quit` | Stop the referee (the game pauses) |

## Ports

Agent: TCP 5000 (actions), UDP 5001 (player discovery).
Referee: UDP 5002 (discovery and heartbeats), TCP 5003 (registration and reports).
If broadcast does not reach the referee on the venue network, add `Environment=BATTLE_REFEREE=<referee ip>` under `[Service]` in `/etc/systemd/system/battle-agent.service` on the Pis.

Wi-Fi: a Pi's Wi-Fi power saving makes it doze off between packets, so it keeps losing the referee ("lost contact") or drops off the network. The agent switches power saving off when it starts and checks again every minute (`WIFI_CHECK_EVERY` in `battle_agent.py`). The agent log shows `[WIFI] power saving switched off` when it did.

## Trying things on one Pi

Stop the service first (`sudo systemctl stop battle-agent`; it starts again at the next boot, or with `start`). Screen and keyboard effects, over SSH, without the game running. Each one restores itself after 8 seconds (or add a number of seconds):

```bash
sudo python3 battle_agent.py test screen
sudo python3 battle_agent.py test flip
sudo python3 battle_agent.py test rotate
sudo python3 battle_agent.py test keyboard
sudo python3 battle_agent.py test layout
sudo python3 battle_agent.py test cursor
```

`test layout` also puts the cheat sheet on the desktop (and removes it again).

The virus look: `python3 battle_games.py overlay --demo` in a terminal on the Pi's desktop.

If a task window or the virus blocks don't appear when the agent opens them, look in `battle_games.log` next to the agent.

`BATTLE_DEBUG=1 sudo -E python3 battle_agent.py` allows everything, also without a referee (then attacks are free and the coin is flipped on the Pi), and lets you recover yourself.
