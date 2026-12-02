#!/usr/bin/env python3
"""
Pi Battle Royale - client v0.9

Opens by itself in a terminal window when the Pi's desktop starts (set up by
pi_install.sh). By hand, on a Pi running battle_agent.py (no sudo needed):
    python3 battle_client.py
On a new or reflashed Pi it first asks for your player name.

Before an attack is sent you must win a task: a window game (quicktime,
simon, basket) or a code hunt in the target's hideout folder. Stronger
attacks get harder tasks. Or 'challenge' someone to a duel instead: the
loser of the duel gets the attack. Type 'help' for all commands.

Players are discovered automatically over the local network.
"""

import json
import os
import random
import socket
import subprocess
import sys
import time

import battle_games   # shared rules: which task, how hard

# =========================
# CONFIG
# =========================
PORT = 5000
DISCOVERY_PORT = 5001
DISCOVERY_TIMEOUT = 1.0
TOKEN = "POEP"
TASK_SECONDS = 60              # time limit for an attack task window
CODE_HUNT_SECONDS = 180        # time to find the code before the attack is called off
HERE = os.path.dirname(os.path.abspath(__file__))
GAMES_SCRIPT = os.path.join(HERE, "battle_games.py")
CONFIG_FILE = os.path.join(HERE, "battle_config.json")
# word the player types -> action name on the agent
ATTACK_WORDS = {
    "screen": "SCREEN_OFF",
    "flip": "FLIP",
    "rotate": "ROTATE",
    "keyboard": "KEYBOARD_OFF",
    "layout": "SCRAMBLE",
    "virus": "VIRUS",
}
RECOVER_WORDS = {word: action for word, action in ATTACK_WORDS.items() if word != "virus"}
CODE_HUNTS = {}                # target name (lowercase) -> {"name", "kind", "action", "until"}


def load_player_name():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            name = str(json.load(file).get("player_name", "")).strip()
            if name:
                return name
    except (FileNotFoundError, json.JSONDecodeError, OSError, AttributeError):
        return "UNKNOWN"
    return "UNKNOWN"


PLAYER_NAME = load_player_name()
MY_PI = {"name": PLAYER_NAME, "ip": "127.0.0.1", "port": PORT}


# =========================
# NETWORK
# =========================
def discover_players():
    """Broadcast a discovery request and collect all online players."""
    payload = json.dumps({"type": "DISCOVER", "token": TOKEN}).encode("utf-8")
    players = {}

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(DISCOVERY_TIMEOUT)

        # 255.255.255.255 reaches all compatible LAN segments/interfaces.
        sock.sendto(payload, ("255.255.255.255", DISCOVERY_PORT))

        while True:
            try:
                data, source = sock.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:
                # Windows reports ICMP "port unreachable" as an error here.
                continue

            try:
                response = json.loads(data.decode("utf-8"))
                if not isinstance(response, dict) or response.get("type") != "PLAYER":
                    continue
                name = str(response.get("player", "")).strip()
                port = int(response.get("port", PORT))
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                continue

            # Use the address the reply came FROM, not anything inside the reply.
            if name:
                players[name.lower()] = {"name": name, "ip": source[0], "port": port}

    return sorted(players.values(), key=lambda player: player["name"].lower())


def split_target(words, players):
    """'Bob the Great notes/a.txt' -> (Bob the Great's player, 'notes/a.txt').
    Names may contain spaces, so the longest matching name wins."""
    for length in range(len(words), 0, -1):
        wanted = " ".join(words[:length]).lower()
        for player in players:
            if player["name"].lower() == wanted:
                return player, " ".join(words[length:])
    return None, ""


def send_action(player, action, **fields):
    """Send one action to a player's agent and return its answer (a dict)."""
    request = {"token": TOKEN, "action": action, "attacker": PLAYER_NAME, **fields}
    try:
        with socket.create_connection((player["ip"], player["port"]), timeout=5) as sock:
            sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
    except (ConnectionError, socket.timeout, OSError) as exc:
        return {"ok": False, "error": f"connection failed: {exc}"}
    try:
        response = json.loads(data.decode("utf-8"))
        return response if isinstance(response, dict) else {"ok": False, "error": "bad answer"}
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {"ok": False, "error": "no answer"}


def make_sure_i_have_a_name(wait=90):
    """Talk to this Pi's own agent: wait until it runs, and if this Pi has no
    player yet (new or reflashed Pi), ask for a name and give it to the agent."""
    global PLAYER_NAME
    deadline = time.time() + wait
    told = False
    while True:
        reply = send_action(MY_PI, "SET_NAME")
        if reply.get("ok") or reply.get("error") == "UNKNOWN_ACTION" or time.time() > deadline:
            break
        if not told:
            print("Waiting for this Pi's agent to start...")
            told = True
        time.sleep(1.0)
    if not reply.get("ok"):
        if reply.get("error") != "UNKNOWN_ACTION":
            print(f"This Pi's agent does not answer ({reply.get('error')}). Is it running?")
        return
    while reply.get("needs_name"):
        try:
            name = input("\nNew player! Choose your player name: ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            sys.exit(0)
        if not name:
            continue
        reply = send_action(MY_PI, "SET_NAME", name=name)
        if not reply.get("ok"):
            print(reply.get("message") or reply.get("error"))
            reply = {"needs_name": reply.get("error") != "ALREADY_NAMED", "name": reply.get("name")}
    if reply.get("name"):
        PLAYER_NAME = reply["name"]
        MY_PI["name"] = PLAYER_NAME


def show(response):
    if response.get("ok"):
        details = {key: value for key, value in response.items() if key not in ("ok", "action", "target", "attacker")}
        print("OK" + (f"  {json.dumps(details)}" if details else ""))
    else:
        print(f"FAILED: {response.get('error', 'unknown error')}")


def find_target(words, allow_self=True):
    """Look the player up on the network. Returns (player, rest of the words)."""
    if not words:
        return None, ""
    player, rest = split_target(words, discover_players())
    if not player:
        print(f"Player '{' '.join(words)}' is not online (or was not found).")
        return None, ""
    if not allow_self and player["name"].lower() == PLAYER_NAME.lower():
        print("You cannot attack yourself.")
        return None, ""
    return player, rest


# =========================
# TASKS BEFORE AN ATTACK
# =========================
def play_task(task, tier, title):
    """Open the task window. True = won, False = lost, None = could not start."""
    try:
        result = subprocess.run([sys.executable, GAMES_SCRIPT, "task", task, str(tier), str(TASK_SECONDS), title],
                                capture_output=True, text=True, timeout=TASK_SECONDS + 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Could not open the task window: {exc}")
        return None
    if result.returncode == 2 or "NO_PYGAME" in result.stdout:
        print("The task window needs pygame:  sudo apt install python3-pygame")
        return None
    if result.returncode not in (0, 1):
        print("The task window crashed:", (result.stderr or "").strip()[-300:])
        return None
    return result.returncode == 0


def chosen_game(words, options):
    """'homo pong' -> (['homo'], 'pong'). For testing: a game name at the end picks that game."""
    if len(words) > 1 and words[-1].lower() in options:
        return words[:-1], words[-1].lower()
    return words, None


def attack(kind, words):
    words, task = chosen_game(words, battle_games.ATTACK_TASKS)
    target, _ = find_target(words, allow_self=False)
    if not target:
        return
    action = ATTACK_WORDS[kind]
    tier = battle_games.ATTACK_TIER[action]
    task = task or battle_games.attack_task()
    if task == "codehunt":
        CODE_HUNTS[target["name"].lower()] = {"name": target["name"], "kind": kind, "action": action,
                                              "until": time.time() + CODE_HUNT_SECONDS}
        name = target["name"]
        print(f"To {kind.upper()} {name}, find {name}'s secret code. It is hidden in their hideout.")
        print(f"  ls {name} [folder]      look inside a folder")
        print(f"  cat {name} <file>       read a file")
        print(f"  code {name} <CODE>      use the code and launch the attack")
        print(f"You have {CODE_HUNT_SECONDS // 60} minutes. 'giveup' calls it off.")
        return
    print(f"Win the {task.upper()} task (difficulty {tier}) to launch {kind.upper()} on {target['name']}...")
    won = play_task(task, tier, f"ATTACK: {kind.upper()} on {target['name']}")
    if won is None:
        return
    if not won:
        print("Task failed - the attack was not sent.")
        return
    print(f"Task won! Attacking {target['name']} with {kind.upper()}...")
    show(send_action(target, action))


def challenge(kind, words):
    """Duel the target. The loser of the duel gets the attack."""
    words, game = chosen_game(words, battle_games.DUELS)
    target, _ = find_target(words, allow_self=False)
    if not target:
        return
    action = ATTACK_WORDS[kind]
    tier = battle_games.ATTACK_TIER[action]
    game = game or battle_games.pick_duel()
    seed = random.randrange(1, 1 << 30)
    response = send_action(target, "CHALLENGE", what=game, tier=tier, seed=seed, label=kind.upper())
    if not response.get("ok"):
        show(response)
        return
    name = battle_games.DUELS[game].NAME
    print(f"DUEL: {name} against {target['name']}. The loser gets {kind.upper()}!")
    try:
        result = subprocess.run([sys.executable, GAMES_SCRIPT, "duel", game, "host", target["ip"], str(tier), str(seed),
                                 kind.upper(), target["name"]], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"The duel window did not work: {exc}")
        return
    outcome = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    if outcome == "WIN":
        print(f"You won the duel! {kind.upper()} hits {target['name']}.")
        show(send_action(target, action, duel=True))
    elif outcome == "LOSE":
        print(f"You lost the duel... {kind.upper()} hits you.")
        show(send_action(MY_PI, action, duel=True, attacker=target["name"]))
    elif outcome == "DRAW":
        print("Draw. Nobody gets hit.")
    elif outcome == "CANCEL":
        print(f"{target['name']} never joined the duel. Called off.")
    elif result.returncode == 2 or outcome == "NO_PYGAME":
        print("The duel window needs pygame:  sudo apt install python3-pygame")
    else:
        print("The duel window crashed:", (result.stderr or "").strip()[-300:])


def use_code(words):
    if len(words) < 2:
        print("Usage: code [Player Name] <CODE>")
        return
    target, code = find_target(words[:-1])
    if not target:
        return
    code = words[-1].upper()
    hunt = CODE_HUNTS.get(target["name"].lower())
    if not hunt or time.time() > hunt["until"]:
        CODE_HUNTS.pop(target["name"].lower(), None)
        print(f"No code hunt on {target['name']} is running. Start one with an attack.")
        return
    response = send_action(target, hunt["action"], code=code)
    if response.get("error") == "WRONG_CODE":
        print("Wrong code. Keep looking.")
        return
    CODE_HUNTS.pop(target["name"].lower(), None)
    if response.get("ok"):
        print(f"Code accepted! {hunt['kind'].upper()} launched on {target['name']}.")
    show(response)


def hideout(command, words):
    target, path = find_target(words)
    if not target:
        return
    if command == "ls":
        response = send_action(target, "HIDEOUT_LS", path=path)
        if response.get("ok"):
            print(f"{target['name']}:/{response.get('path', '').strip('/')}")
            for entry in response.get("entries", []):
                print(f"  {entry}")
            if not response.get("entries"):
                print("  (empty)")
            return
    else:
        if not path:
            print(f"Usage: cat {target['name']} <file>")
            return
        response = send_action(target, "HIDEOUT_CAT", path=path)
        if response.get("ok"):
            print(response.get("text", ""))
            return
    show(response)


def my_code():
    response = send_action(MY_PI, "MYCODE")
    if response.get("ok"):
        print(f"Your secret code: {response['code']}")
        print(f"Hide it in a file somewhere in {response['hideout']}")
        print("(make folders and decoy files there; other players can look but not change anything)")
    else:
        show(response)


# =========================
# COMMAND LINE
# =========================
def print_players(players):
    if not players:
        print("No online players found.")
        return
    print("Online players:")
    for player in players:
        marker = " (you)" if player["name"].lower() == PLAYER_NAME.lower() else ""
        print(f"  {player['name']}{marker}")


def print_help():
    print("Commands:")
    print("  players                         List online players")
    print("  status [Player Name]            Check a player's status")
    print("  ping [Player Name]              Ping a player")
    print("  attack screen [Player Name]    Turn off their screen for 10 seconds (versus)")
    print("  attack flip [Player Name]      Turn their screen upside down for 20 seconds (versus)")
    print("  attack rotate [Player Name]    Keep turning their screen for 20 seconds (versus)")
    print("  attack keyboard [Player Name]  Switch off their keyboard for 15 seconds (versus)")
    print("  attack layout [Player Name]    Scramble their letter + number keys for 30 seconds (versus)")
    print("  attack virus [Player Name]     Infect them: their screen slowly turns black (versus)")
    print("                                  (every attack first needs a task: win it, or find their code)")
    print("  challenge [attack] [Player Name]  Duel them instead (random duel). The LOSER gets the attack (versus)")
    print("  (testing: put a game at the end to choose it, e.g. 'challenge flip Bob pong' or 'attack flip Bob simon'")
    print(f"   duels: {', '.join(battle_games.DUELS)}   tasks: {', '.join(battle_games.ATTACK_TASKS)})")
    print("  recover screen|flip|rotate|keyboard|layout [Player Name]")
    print("                                  Undo that attack on a teammate early (coop)")
    print("  ls [Player Name] [folder]      Look in a player's hideout")
    print("  cat [Player Name] [file]       Read a file in a player's hideout")
    print("  code [Player Name] [CODE]      Use a code you found (during a code hunt)")
    print("  giveup                          Call off your code hunts")
    print("  mycode                          Show your own secret code and where to hide it")
    print("  help                            Dit is de hulp al, als je meer nodig hebt dan de commands weet ik niet of er nog veel in je toekomst ligt")
    print("  quit                            Exit")


def main():
    make_sure_i_have_a_name()
    print("====================================")
    print("  PI BATTLE ROYALE - CLIENT v0.9")
    print("Je bent poephoofd hehehe")
    print(f"You are: {PLAYER_NAME}\n")
    print_help()

    while True:
        try:
            command = input("\n> ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not command:
            continue
        parts = command.split()
        verb = parts[0].lower()

        if verb in {"quit", "exit", "q"}:
            break
        elif verb == "help":
            print_help()
        elif verb == "players":
            print_players(discover_players())
        elif verb in {"status", "ping"}:
            target, _ = find_target(parts[1:])
            if target:
                response = send_action(target, verb.upper())
                print(json.dumps(response, indent=2) if verb == "status" else "pong" if response.get("ok") else response)
        elif verb == "attack":
            if len(parts) < 3 or parts[1].lower() not in ATTACK_WORDS:
                print(f"Usage: attack {'|'.join(ATTACK_WORDS)} [Player Name]")
            else:
                attack(parts[1].lower(), parts[2:])
        elif verb == "challenge":
            if len(parts) < 3 or parts[1].lower() not in ATTACK_WORDS:
                print(f"Usage: challenge {'|'.join(ATTACK_WORDS)} [Player Name]")
            else:
                challenge(parts[1].lower(), parts[2:])
        elif verb == "recover":
            if len(parts) < 3 or parts[1].lower() not in RECOVER_WORDS:
                print(f"Usage: recover {'|'.join(RECOVER_WORDS)} [Player Name]")
            else:
                target, _ = find_target(parts[2:])
                if target:
                    print(f"Recovering {target['name']} from {parts[1].upper()}...")
                    show(send_action(target, "RECOVER", what=RECOVER_WORDS[parts[1].lower()]))
        elif verb in {"ls", "cat"}:
            if len(parts) < 2:
                print(f"Usage: {verb} [Player Name] {'[folder]' if verb == 'ls' else '[file]'}")
            else:
                hideout(verb, parts[1:])
        elif verb == "code":
            use_code(parts[1:])
        elif verb == "giveup":
            CODE_HUNTS.clear()
            print("Code hunts called off.")
        elif verb == "mycode":
            my_code()
        else:
            print("Unknown command. Type 'help' for commands.")


if __name__ == "__main__":
    main()
