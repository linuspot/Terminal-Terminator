# Terminal-Terminator

Terminal battle royale made for raspberry pi's. only works on pi's model 3 or higher.

**Put it on a Pi** (Raspberry Pi OS with desktop, internet), in a terminal:

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_install.sh | sudo bash
```

| File | Runs on | What it does |
|---|---|---|
| `battle_agent.py` (v0.9) | every player Pi, as root (service `battle-agent`) | Receives attacks, runs the screen and keyboard effects, offers save tasks, serves the hideout, talks to the referee |
| `battle_client.py` (v0.9) | every player Pi, opens by itself on the desktop | The command prompt players type attacks into; opens the attack tasks; asks a new player's name |
| `battle_games.py` | every player Pi | The task windows and duels (pygame) and the virus overlay. Started by the agent and client |
| `battle_update.py` | every player Pi, at boot | Downloads the newest game from GitHub before the agent starts |
| `battle_start_client.sh` | every player Pi, at login | Opens the client in a terminal window |
| `referee.py` (v0.9) | its **own** machine (spare Pi or laptop) | Game mode, players, deaths, virus, plant / winner, ledger |
| `pi_install.sh` / `pi_uninstall.sh` | run from GitHub on a Pi | Put the game on a Pi / remove it again |

**The game lives on GitHub.** You change the files on the laptop and push them; the Pis download the newest version every time they start. No SSH, no copying files.

## Putting the game on a Pi

Any Pi with Raspberry Pi OS (desktop) and internet, also one someone brings along. On the Pi, open a terminal and paste:

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_install.sh | sudo bash
```

Then `sudo reboot`. The client window opens on the desktop and asks for a player name. (The referee shows this line too: type `setup`.)

The installer installs pygame and wlr-randr if they're missing, downloads the game into `~/battle`, makes the agent a system service that starts at boot, and makes the client open on the desktop. After a reflash, run the line again.

**Removing it** (the screen and keyboard go back to normal; `~/battle` with the player and the hideout is deleted):

```bash
curl -sL https://raw.githubusercontent.com/linuspot/Terminal-Terminator/main/pi_uninstall.sh | sudo bash
```

## Updating the game

Push the changes to GitHub and **restart the Pis** (or, without a reboot: `sudo systemctl restart battle-agent`, then restart the client). At every start the Pi downloads the game and replaces only the files that changed. Without internet it tries for 30 seconds, then starts with the files it has.

What a Pi takes from GitHub: `battle_agent.py`, `battle_client.py`, `battle_games.py`, `battle_update.py`, `battle_start_client.sh` and the `assets` folder. Never a Pi's `battle_config.json` (its player) or its hideout. `.gitignore` keeps your own `battle_config.json`, the ledger and logs off GitHub.

## Starting a game

1. On the referee machine (put the ledger on a USB stick if you can):

   ```bash
   python3 referee.py --ledger /media/usb/ledger.jsonl
   ```

   On Windows, use `py` instead of `python3`. Then choose the mode, for example `new game versus`. A brand-new referee starts in coop.
2. Switch on the Pis. Each one updates itself, starts the agent, and opens the client window on the desktop.

   If this Pi was used before and not reflashed, the same player continues. After a reflash (and the install line), the client window asks the new person for a name: they become a new player.
3. In the referee, set the seating order, going around the table:

   ```text
   seat Alice, Bob, Cara
   ```

Closed the client by accident? Press Enter in its window to start it again. The agent's messages: `journalctl -u battle-agent -f` in a terminal on the Pi.

If the referee is stopped or crashes, the game pauses. The agents refuse attacks, and timers and the countdown hold. Start it again and it continues from the ledger. Agents reconnect by themselves.

Only run **one** referee on a network. Windows even lets two referees start on the same PC, and then both get half the messages.

## Players and reflashing

- The agent stores the player's name, ID and secret code in `battle_config.json`. Restarting the agent keeps the player.
- A reflash wipes that file, so the next person at that Pi is a **new player**. The previous player of that Pi leaves the game: they stay in the ledger but are no longer counted. The new player takes over their seat.
- Names must be unique among the players currently in the game.

## Game modes

| Mode | Who attacks | Recovering others | How it ends |
|---|---|---|---|
| `coop` | only the enemy (the referee machine; the enemy script is not built yet) | yes, `recover <attack> <name>` undoes an attack on a teammate early | the plant dies when everyone has fallen |
| `versus` | players attack each other | no | the last player standing wins |
| `versus teams` | not built yet | | |

Saving **yourself** with a task works in every mode.

## Attacks

| Command | What happens | Lasts | Task difficulty |
|---|---|---|---|
| `attack screen <name>` | The screen goes off (the desktop stops) | 10 s | 1 |
| `attack flip <name>` | The screen turns upside down | 20 s | 1 |
| `attack rotate <name>` | The screen turns 90° every 4 seconds | 20 s | 2 |
| `attack keyboard <name>` | The keyboard does nothing; the mouse still works | 15 s | 2 |
| `attack layout <name>` | Letter and number keys are scrambled together; a cheat sheet appears on their desktop | 30 s | 3 |
| `attack virus <name>` | The screen slowly turns black, then the player dies | 5 min | 4 |

- Durations: `EFFECT_SECONDS` in `battle_agent.py`. Difficulty: `ATTACK_TIER` in `battle_games.py`.
- Attacking again while an attack is still active restarts its time.
- **The layout attack:** every letter and number key types a different letter or number (a number key can type a letter). SPACE, ENTER, BACKSPACE, ESC, SHIFT and the arrows keep working. While it lasts, `SCRAMBLED_KEYBOARD.txt` is on the victim's desktop: a picture of the keyboard with what each key types now, and a list "to type A, press …". It is removed when the attack ends.
- **The virus:** 8 × 6 black blocks appear one at a time over 5 minutes (`VIRUS_DURATION` in the referee). Fully black = dead. After 2 minutes (`VIRUS_SPREAD_AFTER`) it jumps to both seat neighbours, unless they are dead or already infected.
- Dead players cannot attack. When the agent stops or a new game starts, everything is restored.

## Tasks

Every task window and duel starts with an **intro screen**: the game's name, a short explanation (with the real numbers for this difficulty, or which side you are in a duel), the controls as key caps and a 5-second countdown. Each game's keys are in its `CONTROLS` list in `battle_games.py`. The game begins at 0. The length is `INTRO_SECONDS` in `battle_games.py`. A save task's own time limit starts after the intro.

Task and duel windows open **fullscreen**: on a Pi 3 that runs at about 60 frames per second, while a big normal window manages only about 19. Press **Esc** to close one (that counts as giving up). For a normal window, on a laptop for example, start the agent or client with `BATTLE_WINDOWED=1`.

**Before an attack**, the attacker must finish a random task: one of the three window games, or a code hunt. Fail it and the attack is not sent; you can try again.

**When an attack hits you**, a task window pops up on your screen. Win it and the attack ends early (the virus is cured). You get one try per attack. There's no save task for `screen` (the screen is off); against `keyboard` it is one of the mouse-only tasks (simon, odd one out, steady hand).

| Task | How to play | Difficulty 1 / 2 / 3 / 4 |
|---|---|---|
| quicktime | A needle goes round. Press SPACE when it is in the bright zone | needle faster, zone smaller, 1 / 2 / 3 / 3 hits in a row |
| simon | Four dark squares light up one by one; click them in the same order | sequence of 3 / 5 / 6 / 7, lit shorter |
| basket | LEFT / RIGHT arrows move the basket between 5 lanes; catch the falling balls | catch 6 / 10 / 12 / 15, fall faster, 3 / 3 / 3 / 2 misses allowed |
| balance | Gusts push a pole over; LEFT / RIGHT push its top back. Don't let it fall | hold on 6 / 9 / 11 / 13 s, stronger gusts and a faster fall |
| oddone | Same-colour squares, one a slightly different shade; click it (mouse). 1 in 10 times: your fighter's heads, one slightly different (easter egg, `HEADS_CHANCE`) | 5×5 / 7×7 / 8×8 / 10×10, smaller difference (`SHADE`), 2 / 3 / 3 / 3 rounds |
| steady | Put the glove on START and follow the path to GOAL without touching the edge (mouse) | path 18 / 12 / 9 / 7 pixels wide, 2 / 3 / 4 / 4 bends |
| code hunt | Find the target's secret code in their hideout (attacks only) | – |

Try a task on its own (in a terminal on the Pi's desktop):

```bash
python3 battle_games.py task quicktime 2
```

### The code hunt

- Every player has a 6-character secret code (`mycode` in the client shows yours) and a `hideout` folder next to the game files.
- Fill your hideout with folders and decoy files, and hide your code in one of them. Until you do, it sits in `hideout/notes.txt`.
- When an attack rolls a code hunt, the attacker browses your hideout from their own Pi:
  - `ls <name> [folder]` lists a folder
  - `cat <name> <file>` reads a file
  - `code <name> <CODE>` uses the code and launches the attack
- They have 3 minutes. `giveup` calls it off.
- Once your code has been used, it changes. The new code is written into the same place, so you may want to move it.
- Others can only look, never change anything. The agent shows nothing outside the hideout: no `..`, no links pointing out.

## Duels (`challenge`)

In versus, instead of doing a task you can challenge someone: `challenge <attack> <name>`, for example `challenge virus Bob`.

For testing you can choose the game: put its name at the end, like `challenge flip Bob pong` or `attack flip Bob simon`. Duels: `pong`, `penalty`, `brawl`, `maze`, `hidnogg`. Tasks: `quicktime`, `simon`, `basket`, `codehunt`. Without a name it is random.

- A random duel opens on both Pis; the challenged player can't refuse.
- **The loser gets the attack**, so if you lose your own challenge, it hits you.
- A draw means nobody gets hit.
- There's no save task after losing a duel.
- If the other Pi doesn't join within 15 seconds, the challenge is called off.
- Closing the duel window counts as giving up.

| Duel | Controls | How to win |
|---|---|---|
| **Pong** | UP / DOWN | One goal. The ball starts slow and keeps getting faster |
| **Penalty** | LEFT / RIGHT, SPACE to lock in | The challenged player keeps goal and picks a spot first; then the challenger shoots. Goal = challenger wins, save = keeper wins. 2 / 3 / 4 / 5 spots for attack difficulty 1 / 2 / 3 / 4 |
| **Brawl** | 22 moves: tap arrows, then SPACE (F = towards the opponent). Hold DOWN to block | Empty the other's yellow health bar; after 60 s, most health wins. Moves, combos and **damage** are all in the `BRAWL_MOVES` table in `battle_games.py` |
| **Mazewalkers** | ARROWS push you (ice: you keep sliding) | Same maze for both (9 × 5 cells), you see each other. Touch a wall and you're out; reach the yellow flag first. If the other one crashes, you win |
| **Hidnogg** | ARROWS move, UP jump, SPACE stab | 5 screens; you start in the middle. The challenger runs right, the other runs left. One stab kills (back after 2.5 s). Only whoever made the last kill may run on to the next screen; run off the last one to win. Swords that meet bounce off |

The challenger's Pi runs the duel and the other Pi joins over **TCP port 5004**.

## Pixel art

Every image the games can use, with file names and exact sizes, is listed in [PIXELART.md](PIXELART.md).
Put the PNG files in an `assets` folder next to `battle_games.py`. Anything missing is drawn with simple shapes.

## Rules (top of `referee.py`, guesses, tune them)

- While any attack is active the player is **DOWN**. Down for longer than `DEATH_AFTER` (90 s) means **DEAD**, so only continuous attacks kill (and the virus).
- Recovering another player never counts from your own Pi. The agent and the referee both check where the request came from. Saving yourself only works through a task.
- Coop: the plant loses up to `PLANT_DRAIN_PER_MINUTE` (2) health per minute, scaled by the share of players who are down or dead. When nobody is left standing, a `FINAL_COUNTDOWN` (45 s) starts. Any player getting back up cancels it. The mechanism hook does nothing yet (`MECHANISM_ENABLED = False`).
- A Pi that is switched off while alive counts as absent, not dead.

## Referee commands

| Command | What it does |
|---|---|
| `status` | Show the players, the mode, and the plant or the winner |
| `new game coop` / `new game versus` | Start a new game in that mode (asks for `yes`) |
| `mode` | Show the current mode |
| `seat A, B, C` | Set the seating order |
| `rename Old -> New` | Rename a player |
| `revive Name` | Bring a down or dead player back |
| `log [n]` | Show the last n ledger lines |
| `setup` | The lines that put the game on a Pi and remove it again |
| `help` | List the commands |
| `quit` | Stop the referee (the game pauses) |

## Ports

Agent: TCP 5000 (actions), UDP 5001 (player discovery).
Referee: UDP 5002 (discovery and heartbeats), TCP 5003 (registration and reports).
If broadcast does not reach the referee on the venue network, add `Environment=BATTLE_REFEREE=<referee ip>` under `[Service]` in `/etc/systemd/system/battle-agent.service` on the Pis.

## Trying things on one Pi

Stop the service first (`sudo systemctl stop battle-agent`; it starts again at the next boot, or with `start`). Screen and keyboard effects, over SSH, without the game running. Each one restores itself after 8 seconds (or add a number of seconds):

```bash
sudo python3 battle_agent.py test flip
sudo python3 battle_agent.py test rotate
sudo python3 battle_agent.py test keyboard
sudo python3 battle_agent.py test layout
```

`test layout` also puts the cheat sheet on the desktop (and removes it again).

The virus look: `python3 battle_games.py overlay --demo` in a terminal on the Pi's desktop.

If a task window or the virus blocks don't appear when the agent opens them, look in `battle_games.log` next to the agent.

`BATTLE_DEBUG=1 sudo -E python3 battle_agent.py` allows everything, also without a referee, and lets you recover yourself.
