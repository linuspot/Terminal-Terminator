#!/usr/bin/env python3
"""
Pi Battle Royale - client v0.9

Opens by itself in a terminal window when the Pi's desktop starts (set up by
pi_install.sh). By hand, on a Pi running battle_agent.py (no sudo needed):
    python3 battle_client.py
On a new or reflashed Pi it first asks for your player name.

Attacks cost points (every 30 seconds while you're alive you get points:
1 the first time, then 2, then 3 ...).
Then a coin flip: either the target first gets a task (they win it: the
attack is stopped and they earn your points), or you duel them (the loser
gets the attack; win and you get half your points back). Type 'help'.

Players are discovered automatically over the local network.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time

import battle_games   # shared rules: which task, how hard

# =========================
# CONFIG
# =========================
PORT = 5000
DISCOVERY_PORT = 5001
DISCOVERY_TIMEOUT = 1.0
TOKEN = "POEP"
HERE = os.path.dirname(os.path.abspath(__file__))
GAMES_SCRIPT = os.path.join(HERE, "battle_games.py")
CONFIG_FILE = os.path.join(HERE, "battle_config.json")
# word the player types -> action name on the agent
ATTACK_WORDS = {
    "screen": "SCREEN_OFF",
    "flip": "FLIP",
    "rotate": "ROTATE",
    "keyboard": "KEYBOARD_OFF",
    "cursor": "CURSOR",
    "layout": "SCRAMBLE",
    "bomb": "BOMB",
    "virus": "VIRUS",
}
RECOVER_WORDS = {word: action for word, action in ATTACK_WORDS.items() if word not in ("virus", "bomb")}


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
# ATTACKING
# =========================
def my_points():
    """This player's points (the referee keeps them; our own agent knows them). None if unknown."""
    points = send_action(MY_PI, "STATUS").get("points")
    return points if isinstance(points, int) else None


def chosen_game(words, options):
    """'homo pong' -> (['homo'], 'pong'). For testing: a duel name at the end picks that duel."""
    if len(words) > 1 and words[-1].lower() in options:
        return words[:-1], words[-1].lower()
    return words, None


def attack(kind, words):
    words, game = chosen_game(words, battle_games.DUELS)
    target, _ = find_target(words, allow_self=False)
    if not target:
        return
    action = ATTACK_WORDS[kind]
    name, word = target["name"], kind.upper()
    port = free_duel_port()
    response = send_action(target, action, what=game or "", port=port)
    if not response.get("ok"):
        if response.get("error") == "NOT_ENOUGH_POINTS":
            print(f"Not enough points: {word} costs {response.get('price')}, you have {response.get('points')}.")
        else:
            show(response)
        return
    paid = response.get("price") or 0
    left = response.get("points")
    if paid:
        print(f"Paid {paid} points for {word}" + (f" ({left} left)." if left is not None else "."))
    if response.get("way") != "duel":
        print(f"{name} first has to win a task. If they win, {word} is stopped and they get your {paid} points.")
        print(f"If they lose, {word} hits them.")
        return
    game = response.get("game")
    if game not in battle_games.DUELS:
        print("The duel could not start.")
        return
    print(f"DUEL! {battle_games.DUELS[game].NAME} against {name}. The loser gets {word}!")
    print("(The duel opens in its own window. You can keep typing here.)")
    DUEL_PORTS_IN_USE.add(port)
    threading.Thread(target=duel, args=(target, kind, response, paid, port), daemon=True).start()


DUEL_PORTS_IN_USE = set()     # ports of the duels this client is hosting right now


def free_duel_port():
    """A duel port nobody on this Pi is using, so several duels can run at once."""
    for port in range(battle_games.DUEL_PORT, battle_games.DUEL_PORT + battle_games.DUEL_PORTS):
        if port in DUEL_PORTS_IN_USE:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    return battle_games.DUEL_PORT


def duel(target, kind, response, paid, port):
    """The coin said DUEL: this Pi runs the game (in the background), the target's Pi joins.
    The loser gets the attack. The result is printed when the duel is over."""
    game, name, word = response.get("game"), target["name"], kind.upper()
    try:
        result = subprocess.run([sys.executable, GAMES_SCRIPT, "duel", game, "host", target["ip"],
                                 str(response.get("tier", 1)), str(response.get("seed", 1)), word, name,
                                 "--port", str(port)],
                                capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"\nThe duel window did not work: {exc}")
        return
    finally:
        DUEL_PORTS_IN_USE.discard(port)
    print(f"\n[DUEL against {name}] ", end="")
    outcome = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    if outcome == "WIN":
        back = f" You get {(paid + 1) // 2} points back." if paid else ""
        print(f"You won the duel! {word} hits {name}.{back}")
    elif outcome == "LOSE":
        print(f"You lost the duel... your own {word} hits you, and {name} gets your {paid} points.")
    elif outcome == "DRAW":
        print("Draw. Nobody gets hit.")
    elif outcome == "CANCEL":
        print(f"{name} never joined the duel. Called off: you get your points back.")
    elif result.returncode == 2 or outcome == "NO_PYGAME":
        print("The duel window needs pygame:  sudo apt install python3-pygame")
    else:
        print("The duel window crashed:", (result.stderr or "").strip()[-300:])
    print("> ", end="", flush=True)             # the prompt again: you may have been typing


def vaccin_shop():
    """The secret vaccin window (the command is hidden in the layout attack's cheat sheet)."""
    points = my_points()
    try:
        result = subprocess.run([sys.executable, GAMES_SCRIPT, "vaccin", str(points or 0)],
                                capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return
    outcome = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    if outcome == "NO_PYGAME":
        print("The window needs pygame:  sudo apt install python3-pygame")
    if outcome != "BUY":
        return
    reply = send_action(MY_PI, "VACCIN")
    if reply.get("ok"):
        print(f"VACCINATED. -{reply.get('paid')} points." + (" The virus is gone." if reply.get("cured") else ""))
    elif reply.get("error") == "NOT_ENOUGH_POINTS":
        print(f"Not enough points ({reply.get('points')}).")
    elif reply.get("error") == "ALREADY_VACCINATED":
        print("You already have it.")
    else:
        show(reply)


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
    cost = lambda word: battle_games.price(ATTACK_WORDS[word])
    print(f"  attack screen [Player Name]    Turn off their screen                         {cost('screen')} points")
    print(f"  attack flip [Player Name]      Turn their screen upside down                 {cost('flip')} points")
    print(f"  attack rotate [Player Name]    Keep turning their screen                     {cost('rotate')} points")
    print(f"  attack keyboard [Player Name]  Switch off their keyboard                     {cost('keyboard')} points")
    print(f"  attack cursor [Player Name]    Make their mouse drift                        {cost('cursor')} points")
    print(f"  attack layout [Player Name]    Scramble their keys and arrows                {cost('layout')} points")
    print(f"  attack bomb [Player Name]      Give them a bomb                              {cost('bomb')} points")
    print(f"  attack virus [Player Name]     Their screen slowly turns black, then dead    {cost('virus')} points")
    print("                                  Coin flip: they get a task first (win = stopped, they get your points)")
    print("                                  or you duel (the loser gets the attack; you win = half your points back)")
    print(f"  (testing: a duel name at the end picks the duel if it comes to one: {', '.join(battle_games.DUELS)})")
    print(f"  Every {battle_games.POINTS_EVERY} seconds while you're alive you get points: 1, then 2, then 3 ... (one more each time).")
    print("  recover screen|flip|rotate|keyboard|layout [Player Name]")
    print("                                  Undo that attack on a teammate early (coop)")
    print("  points                          How many points you have")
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
            points = my_points()
            command = input(f"\n[{points} points] > " if points is not None else "\n> ").strip()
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
        elif verb == "recover":
            if len(parts) < 3 or parts[1].lower() not in RECOVER_WORDS:
                print(f"Usage: recover {'|'.join(RECOVER_WORDS)} [Player Name]")
            else:
                target, _ = find_target(parts[2:])
                if target:
                    print(f"Recovering {target['name']} from {parts[1].upper()}...")
                    show(send_action(target, "RECOVER", what=RECOVER_WORDS[parts[1].lower()]))
        elif verb == battle_games.VACCIN_COMMAND:
            vaccin_shop()                       # secret: not in the help
        elif verb == "points":
            points = my_points()
            print(f"You have {points} points." if points is not None else "Points unknown: is the referee running?")
        else:
            print("Unknown command. Type 'help' for commands.")


if __name__ == "__main__":
    main()
