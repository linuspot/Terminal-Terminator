#!/usr/bin/env python3
"""
Pi Battle Royale - agent v0.9

Runs ON EACH Raspberry Pi as the system service 'battle-agent' (set up once
with pi_install.sh; type 'setup' in the referee for the line). At every boot the service
first downloads the newest game from GitHub (battle_update.py),
then starts this agent. Its messages:  journalctl -u battle-agent -f
By hand, in a terminal, it still works too:  sudo python3 battle_agent.py

On startup the agent looks for the referee on the network. If this Pi already
has a player (battle_config.json from an earlier run) it continues as that
player. After a reflash the file is gone, so a new person picks a name and
becomes a new player: in the client window (or here, when run in a terminal).
Without a referee the game is paused: attacks are refused, and the agent
keeps looking for the referee in the background.

Network services:
  TCP 5000  - receives game actions
  UDP 5001  - answers LAN player-discovery requests
Talks to the referee on UDP 5002 (heartbeats) and TCP 5003 (registration, reports).

Only explicitly programmed actions can be requested remotely.
RULE: never add an action that takes a command or a path from the request.
This agent runs as root.

What is allowed depends on the game mode the referee is running:
  coop    - only the enemy (the referee machine) can attack; players can
            recover each other early
  versus  - players attack each other; nobody can recover anyone
Dead players cannot attack.

Attacks (each undoes itself after EFFECT_SECONDS; in coop a teammate can
undo it early with RECOVER):
  SCREEN_OFF   - screen off (stops the desktop)
  FLIP         - screen upside down
  ROTATE       - screen turns 90 degrees every few seconds
  KEYBOARD_OFF - keyboard does nothing, the mouse still works
  SCRAMBLE     - letter and number keys are swapped around; a cheat sheet
                 (SCRAMBLED_KEYBOARD.txt) appears on the desktop until it ends
  VIRUS        - the referee infects this player; the overlay (battle_games.py)
                 turns more and more of the screen black until it is fully black (= dead)

Saving yourself: when an attack lands, a task window pops up on this Pi
(battle_games.py). Win it and the attack ends early. One try per attack.

Challenges (versus): another player challenges this Pi to a duel. The agent
opens the duel window here; the challenger's Pi runs the game. The loser of
the duel gets the attack (no save task: the duel was the fight).

The code hunt: every player has a secret code hidden somewhere in their
'hideout' folder (next to this file). Other players can browse that folder,
read-only, to find it; it is the only folder this agent ever shows.

Try the screen and keyboard effects on their own (restored after 8 seconds):
    sudo python3 battle_agent.py test flip|rotate|keyboard|layout [seconds]

Environment variables:
  BATTLE_DEBUG=1          allow everything, also without a referee, and
                          allow recovering yourself (testing with one Pi)
  BATTLE_REFEREE=1.2.3.4  referee address, skips the broadcast search
  BATTLE_HWID=xyz         override the hardware ID (testing only)
    e.g. BATTLE_DEBUG=1 sudo -E python3 battle_agent.py
"""

import atexit
import json
import os
import signal
import socket
import sys
import socketserver
import subprocess
import threading
import time
import uuid

import random
import select
import struct

import battle_games   # shared rules (attack strength, tasks); the windows run as a separate process

# =========================
# CONFIG
# =========================
HOST = "0.0.0.0"
PORT = 5000
DISCOVERY_PORT = 5001
REFEREE_UDP_PORT = 5002
REFEREE_TCP_PORT = 5003
TOKEN = "POEP"
SOCKET_TIMEOUT = 5          # seconds a client may stay silent before we drop it
HEARTBEAT_EVERY = 1.5       # seconds between heartbeats to the referee
REFEREE_LOST_AFTER = 6.0    # seconds without an answer before we say the referee is gone
SCREEN_OFF_SECONDS = 10     # how long each attack lasts (seconds)
EFFECT_SECONDS = {
    "SCREEN_OFF": SCREEN_OFF_SECONDS,
    "FLIP": 20,
    "ROTATE": 20,
    "KEYBOARD_OFF": 15,
    "SCRAMBLE": 30,
}
DEBUG = os.environ.get("BATTLE_DEBUG") == "1"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "battle_config.json")
GAMES_SCRIPT = os.path.join(HERE, "battle_games.py")
GAMES_LOG = os.path.join(HERE, "battle_games.log")       # errors of task windows and the overlay
HIDEOUT = os.path.join(HERE, "hideout")
HIDEOUT_MAX_READ = 4096                                   # bytes shown of one hideout file
CODE_CHARACTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no 0/O or 1/I mix-ups
ATTACKS = set(EFFECT_SECONDS) | {"VIRUS", "CHALLENGE"}
NAME_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_- "
NAME_ERRORS = {
    "NAME_EMPTY": "Player name cannot be empty.",
    "NAME_TOO_LONG": "Player name must be 32 characters or fewer.",
    "NAME_INVALID": "Use only letters, numbers, spaces, _ or -.",
    "NAME_TAKEN": "Someone else already has that name.",
    "REPLACED": "A new player has taken over this Pi.",
}

PLAYER_NAME = "UNKNOWN"
NEEDS_NAME = False                # running as a service without a player yet: the client asks the name
PLAYER_ID = None                  # given by the referee, kept in battle_config.json
SECRET_CODE = None                # this player's code for the code hunt, kept in battle_config.json
HWID = ""
EFFECTS = {}                      # attack name -> time.time() when it ends
EFFECTS_LOCK = threading.Lock()


# =========================
# IDENTITY
# =========================
def get_hwid():
    """Identifies the Pi (not the player). The referee uses it to see that a
    reflashed Pi has a new player, who takes over the previous player's seat."""
    override = os.environ.get("BATTLE_HWID", "").strip()
    if override:
        return override
    try:
        with open("/proc/cpuinfo", "r") as file:
            for line in file:
                if line.lower().startswith("serial"):
                    serial = line.split(":", 1)[1].strip()
                    if serial.strip("0"):
                        return "serial-" + serial
    except OSError:
        pass
    try:
        with open("/sys/class/net/wlan0/address", "r") as file:
            mac = file.read().strip()
            if mac:
                return "mac-" + mac
    except OSError:
        pass
    return "node-%012x" % uuid.getnode()


def read_local_player():
    """(name, player_id) from battle_config.json, either may be None. Also loads the secret code."""
    global SECRET_CODE
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            config = json.load(file)
        name = str(config.get("player_name", "")).strip() or None
        pid = str(config.get("player_id", "")).strip() or None
        SECRET_CODE = str(config.get("secret_code", "")).strip() or None
        return name, pid
    except (FileNotFoundError, json.JSONDecodeError, OSError, AttributeError):
        return None, None


def save_local_player():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as file:
            json.dump({"player_name": PLAYER_NAME, "player_id": PLAYER_ID,
                       "secret_code": SECRET_CODE}, file, indent=2)
    except OSError as exc:
        print(f"[CONFIG] could not save player: {exc}")


def local_name_error(name):
    if not name:
        return "NAME_EMPTY"
    if len(name) > 32:
        return "NAME_TOO_LONG"
    if any(character not in NAME_CHARACTERS for character in name):
        return "NAME_INVALID"
    return None


def ask_name(default=None):
    while True:
        hint = f" [{default}]" if default else ""
        name = input(f"Choose your player name{hint}: ").strip() or (default or "")
        error = local_name_error(name)
        if error:
            print(NAME_ERRORS[error])
            continue
        return name


def set_player(name, pid=None):
    global PLAYER_NAME, PLAYER_ID
    changed = name != PLAYER_NAME or (pid and pid != PLAYER_ID)
    PLAYER_NAME = name
    if pid:
        PLAYER_ID = pid
    if changed:
        save_local_player()


# =========================
# REFEREE LINK
# =========================
def tcp_request(address, message, timeout=3):
    """Send one JSON line to the referee and return its JSON reply (or None)."""
    message = {"token": TOKEN, **message}
    try:
        with socket.create_connection(address, timeout=timeout) as sock:
            sock.sendall((json.dumps(message) + "\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        reply = json.loads(data.decode("utf-8"))
        return reply if isinstance(reply, dict) else None
    except (OSError, ValueError):
        return None


def find_referee(timeout=1.0):
    """Return (ip, tcp_port) of the referee, or None."""
    fixed = os.environ.get("BATTLE_REFEREE", "").strip()
    target = fixed or "255.255.255.255"
    payload = json.dumps({"type": "REFEREE_DISCOVER", "token": TOKEN}).encode("utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout)
        try:
            sock.sendto(payload, (target, REFEREE_UDP_PORT))
        except OSError:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, source = sock.recvfrom(4096)
                reply = json.loads(data.decode("utf-8"))
                if isinstance(reply, dict) and reply.get("type") == "REFEREE":
                    return (source[0], int(reply.get("tcp_port", REFEREE_TCP_PORT)))
            except socket.timeout:
                return None
            except (OSError, ValueError):
                continue
    return None


def describe_status(reply):
    status = reply.get("status", "?")
    text = f"you are {reply.get('name')}, {status.upper()}"
    if reply.get("deaths"):
        text += f", died {reply['deaths']}x"
    return text


class RefereeLink:
    """Keeps in touch with the referee: heartbeats, registration, reports."""

    def __init__(self, address=None):
        self.address = address        # (ip, tcp_port) or None
        self.last_ack = time.time() if address else 0.0
        self.status = None
        self.mode = None              # game mode the referee is running
        self.over = False
        self.game = None              # game number the referee last told us
        self.replaced = False
        self.dead_ips = []            # addresses of dead players: their attacks are refused
        self.virus_offered = None     # infection we already offered a save task for
        self.last_register_try = 0.0
        self.register_error = None

    def connected(self):
        return self.address is not None and self.mode is not None

    def register(self):
        """Register under the current name. Used when the referee doesn't know us
        (after 'new game', or because we started before the referee did)."""
        if self.replaced or time.time() - self.last_register_try < 10:
            return
        self.last_register_try = time.time()
        reply = tcp_request(self.address, {"type": "REGISTER", "hwid": HWID,
                                           "name": PLAYER_NAME, "pid": PLAYER_ID})
        if not reply:
            return
        if reply.get("ok"):
            self.register_error = None
            set_player(reply.get("name", PLAYER_NAME), reply.get("pid"))
            print(f"[REFEREE] registered: {describe_status(reply)}")
        elif reply.get("error") != self.register_error:
            self.register_error = reply.get("error")
            print(f"[REFEREE] could not register as '{PLAYER_NAME}': "
                  f"{NAME_ERRORS.get(self.register_error, self.register_error)}")
            print("          Restart the client to pick another name, or ask the referee to rename.")
            if self.register_error in NAME_ERRORS:
                global NEEDS_NAME
                NEEDS_NAME = True

    def on_ack(self, ack):
        self.last_ack = time.time()
        game = ack.get("game")
        if self.game is not None and game != self.game:
            # A new game starts clean: undo every attack still active on this Pi.
            print(f"[REFEREE] new game #{game} - restoring this Pi")
            restore_all()
        self.game = game
        if ack.get("mode") != self.mode:
            self.mode = ack.get("mode")
            print(f"[REFEREE] game mode: {str(self.mode).upper()}")
        if ack.get("over") and not self.over:
            if ack.get("winner"):
                print(f"[REFEREE] GAME OVER - {ack['winner']} wins")
            else:
                print("[REFEREE] GAME OVER")
        self.over = bool(ack.get("over"))
        self.dead_ips = ack.get("dead_ips") or []
        VIRUS_SCREEN.update(ack.get("virus_seed"), float(ack.get("virus") or 0))
        seed = ack.get("virus_seed")
        if seed is not None and seed != self.virus_offered and float(ack.get("virus") or 0) < 1:
            self.virus_offered = seed
            if DUELS.virus_from_duel:
                DUELS.virus_from_duel = False      # lost a duel: no save task on top of that
            else:
                SAVE_TASKS.offer("VIRUS", time.time() + VIRUS_SAVE_SECONDS)
        if ack.get("replaced") and not self.replaced:
            self.replaced = True
            print("[REFEREE] a new player has taken over this Pi. Stop this agent.")
        if not ack.get("known"):
            if not NEEDS_NAME and (PLAYER_ID or PLAYER_NAME != "UNKNOWN"):
                self.register()
            return
        name = ack.get("name")
        if name and name != PLAYER_NAME:
            print(f"[REFEREE] your name is now '{name}'")
            set_player(name)
        status = ack.get("status")
        if status != self.status:
            self.status = status
            print(f"[REFEREE] {describe_status(ack)}")

    def heartbeat_loop(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            while True:
                started = time.time()
                if self.address is None:
                    found = find_referee()
                    if found:
                        self.address = found
                        self.last_ack = time.time()
                        print(f"[REFEREE] found at {found[0]}")
                if self.address is not None:
                    beat = {"type": "HEARTBEAT", "token": TOKEN, "hwid": HWID,
                            "pid": PLAYER_ID, "effects": active_effects()}
                    try:
                        sock.sendto(json.dumps(beat).encode("utf-8"), (self.address[0], REFEREE_UDP_PORT))
                        data, _ = sock.recvfrom(4096)
                        ack = json.loads(data.decode("utf-8"))
                        if isinstance(ack, dict) and ack.get("type") == "HEARTBEAT_ACK":
                            self.on_ack(ack)
                    except (socket.timeout, OSError, ValueError):
                        pass
                    if time.time() - self.last_ack > REFEREE_LOST_AFTER:
                        print("[REFEREE] lost contact - the game is paused until it is back")
                        self.address = None
                        self.status = None
                        self.mode = None
                time.sleep(max(0.0, HEARTBEAT_EVERY - (time.time() - started)))

    def report(self, action, attacker, attacker_ip, ok, remaining=None, what=None):
        """Tell the referee about an attack or recovery (in the background)."""
        address = self.address
        if address is None or not PLAYER_ID:
            return
        message = {"type": "EVENT", "pid": PLAYER_ID, "action": action,
                   "attacker": attacker, "attacker_ip": attacker_ip, "ok": ok,
                   "remaining": remaining if remaining is not None else active_effects(),
                   "what": what}
        threading.Thread(target=tcp_request, args=(address, message), daemon=True).start()


REFEREE = RefereeLink()


def resolve_identity():
    """Find out who plays on this Pi: the player from battle_config.json if the
    referee still knows them, otherwise a new player."""
    local_name, local_pid = read_local_player()
    print("Looking for the referee...")
    address = None
    for _ in range(3):
        address = find_referee()
        if address:
            break

    interactive = sys.stdin is not None and sys.stdin.isatty()
    if not address:
        print("No referee found. The game is paused; will keep looking in the background.")
        if local_name or interactive:
            set_player(local_name or ask_name(), local_pid)
        else:
            wait_for_name()
        return RefereeLink()

    print(f"Referee at {address[0]}")
    if local_pid:
        reply = tcp_request(address, {"type": "HELLO", "pid": local_pid})
        if reply and reply.get("known"):
            set_player(reply["name"], local_pid)
            print(f"Welcome back: {describe_status(reply)}")
            link = RefereeLink(address)
            link.status = reply.get("status")
            return link

    if not interactive:
        # A service has no keyboard: keep the old name if the referee takes it, else the client asks.
        if local_name:
            reply = tcp_request(address, {"type": "REGISTER", "hwid": HWID, "name": local_name, "pid": local_pid})
            if reply and reply.get("ok"):
                set_player(reply.get("name", local_name), reply.get("pid"))
                link = RefereeLink(address)
                link.status = reply.get("status")
                return link
        wait_for_name()
        return RefereeLink(address)

    while True:
        name = ask_name(local_name)
        reply = tcp_request(address, {"type": "REGISTER", "hwid": HWID, "name": name, "pid": local_pid})
        if reply is None:
            print("The referee did not answer. Using this name for now.")
            set_player(name, local_pid)
            return RefereeLink()
        if reply.get("ok"):
            set_player(reply.get("name", name), reply.get("pid"))
            link = RefereeLink(address)
            link.status = reply.get("status")
            return link
        print(NAME_ERRORS.get(reply.get("error"), reply.get("error")))
        local_name = None


try:
    import fcntl          # Linux only; the keyboard attacks only work on the Pi
except ImportError:
    fcntl = None

ROTATE_STEP_SECONDS = 4.0       # rotating attack: one 90 degree step this often (no fast changes)
TRANSFORMS = ["normal", "90", "180", "270"]


def wait_for_name():
    global NEEDS_NAME
    NEEDS_NAME = True
    print("No player on this Pi yet: the client window asks for a name.")


def choose_name(name):
    """The client on this Pi picked a name for a new player. (ok, error, message)."""
    global NEEDS_NAME
    error = local_name_error(name)
    if error:
        return False, error
    address = REFEREE.address
    reply = tcp_request(address, {"type": "REGISTER", "hwid": HWID, "name": name, "pid": PLAYER_ID}) if address else None
    if reply is not None and not reply.get("ok"):
        return False, reply.get("error") or "REFUSED"
    if reply is not None:
        set_player(reply.get("name", name), reply.get("pid"))
        REFEREE.status = reply.get("status")
        REFEREE.register_error = None
        print(f"[REFEREE] registered: {describe_status(reply)}")
    else:
        set_player(name)       # no referee yet: registers as soon as it is found
        print(f"[PLAYER] name set to {name}; registers when the referee is found")
    NEEDS_NAME = False
    return True, None


# =========================
# DESKTOP SESSION
# =========================
def desktop_session():
    """(user, environment) of the person logged in to the desktop, copied from
    one of their running desktop programs. Works for X11 and Wayland."""
    if not os.path.isdir("/proc"):
        return None, {}
    import pwd
    wanted = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "HOME", "USER", "LOGNAME")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            uid = os.stat(f"/proc/{pid}").st_uid
            if uid < 1000 or uid >= 60000:
                continue
            with open(f"/proc/{pid}/environ", "rb") as file:
                raw = file.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        env = dict(item.split("=", 1) for item in raw.split("\0") if "=" in item)
        if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                continue
            return user, {key: env[key] for key in wanted if key in env}
    return None, {}


def as_desktop_user(command):
    """Prefix a command so it runs as the desktop user, inside their session."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        user, env = desktop_session()
        if not user:
            return None
        return (["runuser", "-u", user, "--", "env"]
                + [f"{key}={value}" for key, value in env.items()] + command)
    return command


# =========================
# SCREEN TURNING (flip / rotate)
# =========================
def run_desktop(command):
    full = as_desktop_user(command)
    if full is None:
        return False, "no desktop session found"
    try:
        result = subprocess.run(full, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return result.returncode == 0, (result.stdout if result.returncode == 0 else result.stderr.strip())


def list_outputs():
    """{output name: current transform} for every enabled screen, from wlr-randr."""
    ok, text = run_desktop(["wlr-randr"])
    if not ok:
        return None, text or "wlr-randr failed"
    outputs, name, enabled = {}, None, False
    for line in text.splitlines():
        if line and not line[0].isspace():
            name, enabled = line.split()[0], True
            outputs[name] = "normal"
        elif name:
            stripped = line.strip()
            if stripped.startswith("Enabled:") and "no" in stripped:
                enabled = False
                outputs.pop(name, None)
            elif stripped.startswith("Transform:") and enabled:
                outputs[name] = stripped.split(":", 1)[1].strip()
    if not outputs:
        return None, "no screens found"
    return outputs, None


class ScreenTurner:
    """Flip (180 degrees) or keep rotating in 90 degree steps. When nothing is
    active any more, every screen gets its original orientation back."""

    def __init__(self):
        self.active = set()       # "flip", "rotate"
        self.original = None      # {output: transform} before the first attack
        self.lock = threading.Lock()
        self.wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def start(self, kind):
        with self.lock:
            if self.original is None:
                outputs, error = list_outputs()
                if outputs is None:
                    return {"ok": False, "error": f"SCREEN_TURN_FAILED: {error}"}
                self.original = outputs
            self.active.add(kind)
        self.wake.set()
        return {"ok": True}

    def stop(self, kind):
        with self.lock:
            self.active.discard(kind)
        self.wake.set()

    def stop_all(self):
        with self.lock:
            self.active.clear()
        self._apply(None)

    def _apply(self, transform):
        with self.lock:
            original = self.original
            if transform is None:
                self.original = None
        if not original:
            return
        for output, normal in original.items():
            run_desktop(["wlr-randr", "--output", output, "--transform", transform or normal])

    def _loop(self):
        shown, step, next_step = None, 0, 0.0
        while True:
            self.wake.wait(0.25)
            self.wake.clear()
            with self.lock:
                active = set(self.active)
            if "rotate" in active:
                if time.time() >= next_step:
                    step = (step + 1) % 4 or 1          # never "normal" while rotating
                    wanted = TRANSFORMS[step]
                    next_step = time.time() + ROTATE_STEP_SECONDS
                else:
                    wanted = shown
            elif "flip" in active:
                wanted, step = "180", 2
            else:
                wanted, step, next_step = None, 0, 0.0
            if wanted != shown:
                self._apply(wanted)
                shown = wanted


# =========================
# KEYBOARD (off / scrambled layout)
# =========================
EVENT_FORMAT = "llHHi"                      # struct input_event (time, type, code, value)
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_SYN, EV_KEY = 0x00, 0x01
EVIOCGRAB = 0x40044590
EVIOCGKEY = 0x80000000 | (96 << 16) | (ord("E") << 8) | 0x18   # which keys are held right now
UI_SET_EVBIT, UI_SET_KEYBIT = 0x40045564, 0x40045565
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
VIRTUAL_NAME = b"battle-scrambled-keyboard"
# Linux key codes of the letters a-z and the digits 1-9, 0
LETTER_KEYS = [30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38, 50,
               49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44]
DIGIT_KEYS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
SCRAMBLE_KEYS = LETTER_KEYS + DIGIT_KEYS     # SPACE, ENTER, BACKSPACE, ESC, arrows, SHIFT... stay normal
KEY_NAMES = {**dict(zip(LETTER_KEYS, "abcdefghijklmnopqrstuvwxyz")), **dict(zip(DIGIT_KEYS, "1234567890"))}
KEY_CODES = {name: code for code, name in KEY_NAMES.items()}
KEYBOARD_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]
CHEAT_SHEET_NAME = "SCRAMBLED_KEYBOARD.txt"


def scrambled_layout():
    """{key code pressed: key code typed}; letters and digits mixed, no key stays itself."""
    shuffled = SCRAMBLE_KEYS[:]
    while any(a == b for a, b in zip(SCRAMBLE_KEYS, shuffled)):
        random.shuffle(shuffled)
    return dict(zip(SCRAMBLE_KEYS, shuffled))


def overlay_text(mapping):
    """The cheat sheet: a picture of the keyboard with what every key types now,
    and the other way round (to type X, press Y)."""
    typed = lambda name: KEY_NAMES[mapping.get(KEY_CODES[name], KEY_CODES[name])].upper()
    lines = ["YOUR KEYBOARD HAS BEEN SCRAMBLED!",
             "Letters and numbers type something else now. This file disappears",
             "when the attack is over and your keyboard is normal again.",
             "SPACE, ENTER, BACKSPACE, ESC, SHIFT and the arrows still work normally.",
             "",
             "THE KEYBOARD   (top: the key you press   bottom: what it types now)",
             ""]
    for indent, row in zip((0, 2, 4, 6), KEYBOARD_ROWS):
        lines.append(" " * indent + " ".join(f"[{name.upper()}]" for name in row))
        lines.append((" " * indent + " ".join(f" {typed(name)} " for name in row)).rstrip())
        lines.append("")
    pressed = {KEY_NAMES[mapping.get(code, code)]: KEY_NAMES[code] for code in SCRAMBLE_KEYS}
    lines += ["TO TYPE ...  PRESS ...", ""]
    wanted = list("abcdefghijklmnopqrstuvwxyz1234567890")
    per_column = (len(wanted) + 3) // 4
    for row in range(per_column):
        cells = [f"{name.upper()} -> {pressed[name].upper()}"
                 for name in wanted[row::per_column]]
        lines.append("    ".join(cell.ljust(8) for cell in cells).rstrip())
    return "\n".join(lines) + "\n"


def cheat_sheet_path():
    """Where the cheat sheet goes: the desktop user's Desktop folder (or home)."""
    user, env = desktop_session()
    home = env.get("HOME")
    if not user or not home:
        return None, None
    desktop = os.path.join(home, "Desktop")
    return user, os.path.join(desktop if os.path.isdir(desktop) else home, CHEAT_SHEET_NAME)


def write_cheat_sheet(mapping, user=None, path=None):
    """Put the cheat sheet on the desktop. Returns its path, or None."""
    if path is None:
        user, path = cheat_sheet_path()
        if path is None:
            return None
    try:
        try:
            os.unlink(path)          # never write through a link someone left there
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(overlay_text(mapping))
            if user and hasattr(os, "fchown"):
                import pwd
                info = pwd.getpwnam(user)
                os.fchown(file.fileno(), info.pw_uid, info.pw_gid)
        return path
    except (OSError, KeyError) as exc:
        print(f"[KEYBOARD] cannot write the cheat sheet: {exc}")
        return None


def remove_cheat_sheet(path):
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass


def find_keyboards():
    """/dev/input/eventN paths of real keyboards (not mice, not our own virtual one)."""
    try:
        with open("/proc/bus/input/devices", "r") as file:
            blocks = file.read().split("\n\n")
    except OSError:
        return []
    found = []
    for block in blocks:
        name = handlers = ev = ""
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line[8:]
            elif line.startswith("H: Handlers="):
                handlers = line[12:]
            elif line.startswith("B: EV="):
                ev = line[6:]
        if VIRTUAL_NAME.decode() in name or "kbd" not in handlers.split() or not ev:
            continue
        if int(ev, 16) & (1 << 20):          # EV_REP: keys repeat, so it is a keyboard
            for handler in handlers.split():
                if handler.startswith("event"):
                    found.append("/dev/input/" + handler)
    return found


def keys_held(fd):
    state = bytearray(96)
    try:
        fcntl.ioctl(fd, EVIOCGKEY, state)
    except OSError:
        return False
    return any(state)


class Keyboard:
    """Takes the keyboard away from the desktop while an attack is active.
    'off': key presses disappear. 'scramble': letters and digits come out swapped,
    with a cheat sheet on the desktop."""

    def __init__(self):
        self.active = set()        # "off", "scramble"
        self.mapping = {}
        self.sheet = None          # path of the cheat sheet on the desktop
        self.lock = threading.Lock()
        self.thread = None

    def start(self, kind):
        if fcntl is None or not os.path.exists("/proc/bus/input/devices"):
            return {"ok": False, "error": "KEYBOARD_ATTACKS_NEED_A_PI"}
        if not find_keyboards():
            return {"ok": False, "error": "NO_KEYBOARD_FOUND"}
        with self.lock:
            new_layout = kind == "scramble" and "scramble" not in self.active
            if new_layout:
                self.mapping = scrambled_layout()
                old, self.sheet = self.sheet, None
            self.active.add(kind)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            mapping = dict(self.mapping)
        if new_layout:
            remove_cheat_sheet(old)
            sheet = write_cheat_sheet(mapping)
            with self.lock:
                if "scramble" in self.active and self.mapping == mapping:
                    self.sheet = sheet
                    sheet = None
            remove_cheat_sheet(sheet)       # the attack already ended meanwhile
        return {"ok": True}

    def _take_sheet(self):
        """Call with the lock held: forget the cheat sheet unless scramble is still on."""
        if "scramble" in self.active:
            return None
        sheet, self.sheet = self.sheet, None
        return sheet

    def stop(self, kind):
        with self.lock:
            self.active.discard(kind)
            sheet = self._take_sheet()
        remove_cheat_sheet(sheet)

    def stop_all(self):
        with self.lock:
            self.active.clear()
            thread = self.thread
            sheet = self._take_sheet()
        remove_cheat_sheet(sheet)
        if thread:
            thread.join(timeout=3)

    def _run(self):
        devices, virtual = [], None
        try:
            # Wait (max 2 s) until no key is held, so nothing gets stuck down.
            paths = find_keyboards()
            for path in paths:
                try:
                    devices.append(os.open(path, os.O_RDONLY | os.O_NONBLOCK))
                except OSError as exc:
                    print(f"[KEYBOARD] cannot open {path}: {exc}")
            deadline = time.time() + 2
            while time.time() < deadline and any(keys_held(fd) for fd in devices):
                time.sleep(0.05)
            for fd in devices:
                fcntl.ioctl(fd, EVIOCGRAB, 1)
            while True:
                with self.lock:
                    active = set(self.active)
                    mapping = dict(self.mapping)
                    if not active:
                        self.thread = None   # a new attack after this starts a fresh thread
                        return
                if "scramble" in active and "off" not in active and virtual is None:
                    virtual = make_virtual_keyboard()
                if ("off" in active or "scramble" not in active) and virtual is not None:
                    destroy_virtual_keyboard(virtual)
                    virtual = None
                ready, _, _ = select.select(devices, [], [], 0.2)
                for fd in ready:
                    try:
                        data = os.read(fd, EVENT_SIZE * 64)
                    except BlockingIOError:
                        continue
                    except OSError:
                        devices.remove(fd)   # keyboard unplugged
                        continue
                    if virtual is None:
                        continue             # keyboard off: drop everything
                    for offset in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                        _, _, kind, code, value = struct.unpack_from(EVENT_FORMAT, data, offset)
                        if kind == EV_KEY:
                            write_event(virtual, EV_KEY, mapping.get(code, code), value)
                        elif kind == EV_SYN:
                            write_event(virtual, EV_SYN, 0, 0)
        except Exception as exc:
            print(f"[KEYBOARD] error: {exc}")
            with self.lock:
                self.active.clear()
                self.thread = None
                sheet = self._take_sheet()
            remove_cheat_sheet(sheet)
        finally:
            for fd in devices:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 0)
                except OSError:
                    pass
                os.close(fd)
            if virtual is not None:
                destroy_virtual_keyboard(virtual)


def make_virtual_keyboard():
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
    fcntl.ioctl(fd, UI_SET_EVBIT, EV_SYN)
    for code in range(1, 256):
        fcntl.ioctl(fd, UI_SET_KEYBIT, code)
    # struct uinput_user_dev: name, bus/vendor/product/version, ff_effects_max, 4 x 64 ints
    setup = struct.pack("80sHHHHI", VIRTUAL_NAME, 0x03, 0x1234, 0x5678, 1, 0) + bytes(4 * 64 * 4)
    os.write(fd, setup)
    fcntl.ioctl(fd, UI_DEV_CREATE)
    time.sleep(0.3)   # give the desktop a moment to notice the new keyboard
    return fd


def destroy_virtual_keyboard(fd):
    try:
        fcntl.ioctl(fd, UI_DEV_DESTROY)
    except OSError:
        pass
    os.close(fd)


def write_event(fd, kind, code, value):
    try:
        os.write(fd, struct.pack(EVENT_FORMAT, 0, 0, kind, code, value))
    except OSError:
        pass


# =========================
# ATTACKS / ACTIONS
# =========================
def run_command(command):
    """Run one fixed local command and return its result."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return {
            "ok": result.returncode == 0,
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
        }


def active_effects():
    with EFFECTS_LOCK:
        return sorted(EFFECTS)


SCREEN_TURNER = ScreenTurner()
KEYBOARD = Keyboard()


def start_effect(effect):
    """Start one effect on this Pi. Each effect has exactly one fixed way to start."""
    if effect == "SCREEN_OFF":
        return run_command(["systemctl", "stop", "lightdm"])
    if effect == "FLIP":
        return SCREEN_TURNER.start("flip")
    if effect == "ROTATE":
        return SCREEN_TURNER.start("rotate")
    if effect == "KEYBOARD_OFF":
        return KEYBOARD.start("off")
    if effect == "SCRAMBLE":
        return KEYBOARD.start("scramble")
    return {"ok": False, "error": "UNKNOWN_EFFECT"}


def undo(effect):
    """Undo one effect on this Pi. Each effect has exactly one fixed undo."""
    if effect == "SCREEN_OFF":
        run_command(["systemctl", "start", "lightdm"])
    elif effect == "FLIP":
        SCREEN_TURNER.stop("flip")
    elif effect == "ROTATE":
        SCREEN_TURNER.stop("rotate")
    elif effect == "KEYBOARD_OFF":
        KEYBOARD.stop("off")
    elif effect == "SCRAMBLE":
        KEYBOARD.stop("scramble")


def restore_all():
    """Undo every active effect (new game, agent stopping)."""
    VIRUS_SCREEN.stop()
    with EFFECTS_LOCK:
        active = list(EFFECTS)
        EFFECTS.clear()
    for effect in active:
        undo(effect)
    SCREEN_TURNER.stop_all()
    KEYBOARD.stop_all()


def effects_timer_loop():
    """Every attack undoes itself when its time is up."""
    while True:
        time.sleep(0.25)
        now = time.time()
        with EFFECTS_LOCK:
            expired = [effect for effect, ends in EFFECTS.items() if ends <= now]
            for effect in expired:
                del EFFECTS[effect]
        for effect in expired:
            print(f"[TIMER] {effect} ran out")
            undo(effect)


# =========================
# VIRUS OVERLAY
# =========================
def overlay_command():
    """Command that starts the overlay as the desktop user (the agent itself is root)."""
    return as_desktop_user([sys.executable, GAMES_SCRIPT, "overlay"])


class VirusScreen:
    """Keeps virus_overlay.py running while this player is infected, and tells
    it how far the virus is. Restarts it if the desktop restarts (screen attack)."""

    def __init__(self):
        self.process = None
        self.seed = None
        self.level = 0.0
        self.sent = None
        self.last_start = 0.0
        self.warned = False
        self.lock = threading.Lock()

    def update(self, seed, level):
        with self.lock:
            self.seed, self.level = seed, level
            if level <= 0:
                self._stop()
                return
            if self.process is None or self.process.poll() is not None:
                if time.time() - self.last_start < 3:
                    return
                self.last_start = time.time()
                command = overlay_command()
                if not command:
                    if not self.warned:
                        print("[VIRUS] no desktop session found to draw on (will keep trying)")
                        self.warned = True
                    return
                try:
                    log = open(GAMES_LOG, "a")
                    self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log,
                                                    stderr=log, text=True)
                    self.sent = None
                    print("[VIRUS] overlay started")
                except OSError as exc:
                    print(f"[VIRUS] could not start overlay: {exc}")
                    return
            message = f"{seed} {level:.3f}"
            if message != self.sent:
                try:
                    self.process.stdin.write(message + "\n")
                    self.process.stdin.flush()
                    self.sent = message
                except OSError:
                    self.process = None

    def _stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()

    def stop(self):
        with self.lock:
            self.level = 0.0
            self._stop()


VIRUS_SCREEN = VirusScreen()


# =========================
# SAVING YOURSELF (task windows)
# =========================
VIRUS_SAVE_SECONDS = 60       # time to finish the task that cures the virus
EFFECT_LABEL = {"SCREEN_OFF": "SCREEN", "FLIP": "FLIP", "ROTATE": "ROTATE",
                "KEYBOARD_OFF": "KEYBOARD", "SCRAMBLE": "LAYOUT", "VIRUS": "the VIRUS"}


class SaveTasks:
    """When an attack lands, pop up a task window on this Pi's desktop. Win it
    and the attack ends early. One try per attack, one window at a time."""

    def __init__(self):
        self.busy = False
        self.lock = threading.Lock()

    def offer(self, effect, ends_at):
        task = battle_games.save_task(effect)
        if task is None:
            return
        with self.lock:
            if self.busy:
                return
            self.busy = True
        threading.Thread(target=self._run, args=(effect, task, ends_at), daemon=True).start()

    def _run(self, effect, task, ends_at):
        try:
            # the window first shows its 5 s intro; the task gets the rest of the attack time
            seconds = max(3, int(ends_at - time.time() - 1 - battle_games.INTRO_SECONDS))
            tier = battle_games.ATTACK_TIER.get(effect, 1)
            title = f"SAVE YOURSELF from {EFFECT_LABEL.get(effect, effect)}"
            command = as_desktop_user([sys.executable, GAMES_SCRIPT, "task", task, str(tier), str(seconds), title])
            if command is None:
                return
            print(f"[SAVE] {task} task offered against {effect} ({seconds}s)")
            with open(GAMES_LOG, "a") as log:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log, text=True)
                try:
                    output, _ = process.communicate(timeout=seconds + battle_games.INTRO_SECONDS + 10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    return
            if "WIN" in output:
                saved(effect)
            elif "NO_PYGAME" in output:
                print("[SAVE] pygame is missing: sudo apt install python3-pygame")
        except OSError as exc:
            print(f"[SAVE] could not open the task window: {exc}")
        finally:
            with self.lock:
                self.busy = False


SAVE_TASKS = SaveTasks()


# =========================
# DUELS (someone challenged this Pi)
# =========================
class Duels:
    """Opens the duel window here when another player challenges this Pi.
    The challenger's Pi runs the game; this window joins it."""

    def __init__(self):
        self.busy = False
        self.virus_from_duel = False
        self.lock = threading.Lock()

    def start(self, game, host_ip, tier, seed, label, challenger):
        with self.lock:
            if self.busy:
                return False
            self.busy = True
        threading.Thread(target=self._run, args=(game, host_ip, tier, seed, label, challenger), daemon=True).start()
        return True

    def _run(self, game, host_ip, tier, seed, label, challenger):
        try:
            command = as_desktop_user([sys.executable, GAMES_SCRIPT, "duel", game, "guest", host_ip,
                                       str(tier), str(seed), label, challenger])
            if command is None:
                print("[DUEL] no desktop session to open the duel in")
                return
            print(f"[DUEL] {challenger} challenges you: {game.upper()}, the loser gets {label}")
            with open(GAMES_LOG, "a") as log:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log, text=True)
                try:
                    output, _ = process.communicate(timeout=300)
                except subprocess.TimeoutExpired:
                    process.kill()
                    return
            print(f"[DUEL] result for you: {output.strip() or 'nothing'}")
        except OSError as exc:
            print(f"[DUEL] could not open the duel window: {exc}")
        finally:
            with self.lock:
                self.busy = False


DUELS = Duels()


def saved(effect):
    """The player won their save task."""
    if effect == "VIRUS":
        print("[SAVE] task won - the virus is cured")
        REFEREE.report("SAVE", PLAYER_NAME, "self", True, what="VIRUS")
        return
    with EFFECTS_LOCK:
        active = EFFECTS.pop(effect, None) is not None
        remaining = sorted(EFFECTS)
    if active:
        print(f"[SAVE] task won - {effect} undone")
        undo(effect)
        REFEREE.report("SAVE", PLAYER_NAME, "self", True, remaining, what=effect)


# =========================
# THE CODE HUNT (secret code in the hideout folder)
# =========================
CODE_LOCK = threading.Lock()


def new_code():
    return "".join(random.choice(CODE_CHARACTERS) for _ in range(6))


def give_to_owner(path):
    """Files the agent (root) creates belong to whoever owns the game folder."""
    try:
        info = os.stat(HERE)
        os.chown(path, info.st_uid, info.st_gid)
    except (OSError, AttributeError):
        pass


def hideout_files():
    """(path, text) of every small text file in the hideout, links not followed."""
    found = []
    root = os.path.realpath(HIDEOUT)
    for folder, _, files in os.walk(root, followlinks=False):
        for name in files:
            path = os.path.join(folder, name)
            try:
                if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > 65536:
                    continue
                with open(path, "r", encoding="utf-8", errors="replace") as file:
                    found.append((path, file.read()))
            except OSError:
                continue
    return found


def setup_hideout():
    """Make sure the hideout exists and that the code is hidden in it somewhere."""
    global SECRET_CODE
    with CODE_LOCK:
        if not os.path.isdir(HIDEOUT):
            os.makedirs(HIDEOUT, exist_ok=True)
            give_to_owner(HIDEOUT)
        if not SECRET_CODE:
            SECRET_CODE = new_code()
            save_local_player()
        if not any(SECRET_CODE in text for _, text in hideout_files()):
            path = os.path.join(HIDEOUT, "notes.txt")
            with open(path, "a", encoding="utf-8") as file:
                file.write(f"my code: {SECRET_CODE}\n")
            give_to_owner(path)
            print(f"[CODE] your code {SECRET_CODE} was not hidden yet: it is now in hideout/notes.txt."
                  " Hide it somewhere sneakier!")


def change_code():
    """Someone used the code: it changes, and the new one goes where the old one was."""
    global SECRET_CODE
    with CODE_LOCK:
        old, SECRET_CODE = SECRET_CODE, new_code()
        for path, text in hideout_files():
            if old in text:
                try:
                    with open(path, "w", encoding="utf-8") as file:
                        file.write(text.replace(old, SECRET_CODE))
                except OSError:
                    pass
        save_local_player()
    setup_hideout()
    print(f"[CODE] someone found your code! New code: {SECRET_CODE} (in the same hiding place)")


def hideout_path(relative):
    """A path inside the hideout, or None.
    This is the ONLY place a path from a request is used: read-only, and it can
    never point outside the hideout (no '..', no links leading out)."""
    relative = str(relative or "").replace("\\", "/").strip().strip("/")
    if len(relative) > 200:
        return None
    root = os.path.realpath(HIDEOUT)
    full = os.path.realpath(os.path.join(root, relative))
    if full != root and not full.startswith(root + os.sep):
        return None
    return full


def is_self(attacker, same_machine):
    """True if the request comes from this Pi itself, whatever name it claims."""
    return same_machine or attacker.strip().lower() == PLAYER_NAME.lower()


def check_allowed(action, attacker_ip):
    """Return an error code if the current game mode does not allow this action."""
    if action in READ_ONLY_ACTIONS or action in OWN_PI_ACTIONS:
        return None
    if not REFEREE.connected():
        return None if DEBUG else "NO_REFEREE_GAME_PAUSED"
    if DEBUG:
        return None
    if REFEREE.over:
        return "GAME_OVER"
    if action in ATTACKS and attacker_ip in REFEREE.dead_ips:
        return "DEAD_PLAYERS_CANNOT_ATTACK"
    mode = REFEREE.mode
    if mode == "coop":
        if action in ATTACKS and attacker_ip != REFEREE.address[0]:
            return "COOP_ONLY_THE_ENEMY_ATTACKS"
        return None
    if mode == "versus":
        if action == "RECOVER":
            return "NO_RECOVERY_IN_VERSUS"
        return None
    return "MODE_NOT_BUILT"


def check_code(req):
    """None if there is no code or it is right; an error if it is wrong."""
    if not req["code"]:
        return None
    return None if req["code"] == SECRET_CODE else "WRONG_CODE"


def make_attack(effect):
    def attack(attacker, attacker_ip, same_machine, req):
        error = check_code(req)
        if error:
            return {"ok": False, "error": error}
        seconds = EFFECT_SECONDS[effect]
        print(f"[ATTACK] {effect} from {attacker} for {seconds}s")
        with EFFECTS_LOCK:
            already = effect in EFFECTS
        result = {"ok": True} if already else start_effect(effect)
        if result["ok"]:
            with EFFECTS_LOCK:
                # A second attack while it is still active restarts the timer.
                EFFECTS[effect] = time.time() + seconds
                ends_at = EFFECTS[effect]
            result["seconds"] = seconds
            if req["code"]:
                change_code()
            if not already and not req["duel"]:
                SAVE_TASKS.offer(effect, ends_at)
        REFEREE.report(effect, attacker, attacker_ip, result["ok"])
        return result
    return attack


def recover(attacker, attacker_ip, same_machine, req):
    """Undo one attack early (coop). 'what' must be one of the fixed effect names."""
    what = req["what"]
    if what not in EFFECT_SECONDS:
        return {"ok": False, "error": "UNKNOWN_EFFECT", "available": sorted(EFFECT_SECONDS)}
    if is_self(attacker, same_machine) and not DEBUG:
        print(f"[REJECTED] {attacker} tried to recover themselves")
        return {"ok": False, "error": "SELF_RECOVERY_FORBIDDEN"}
    with EFFECTS_LOCK:
        active = EFFECTS.pop(what, None) is not None
        remaining = sorted(EFFECTS)
    if not active:
        return {"ok": False, "error": "NOT_ACTIVE", "active": remaining}
    print(f"[RECOVERY] {what} undone by {attacker}")
    undo(what)
    REFEREE.report("RECOVER", attacker, attacker_ip, True, remaining)
    return {"ok": True, "recovered": what, "still_active": remaining}


def virus(attacker, attacker_ip, same_machine, req):
    """The referee keeps the infection; the overlay follows what it says."""
    error = check_code(req)
    if error:
        return {"ok": False, "error": error}
    print(f"[ATTACK] VIRUS from {attacker}")
    if REFEREE.address is None or not PLAYER_ID:
        return {"ok": False, "error": "NO_REFEREE_GAME_PAUSED"}
    reply = tcp_request(REFEREE.address, {"type": "EVENT", "pid": PLAYER_ID, "action": "VIRUS",
                                          "attacker": attacker, "attacker_ip": attacker_ip, "ok": True})
    if not reply:
        return {"ok": False, "error": "REFEREE_DID_NOT_ANSWER"}
    if not reply.get("counted"):
        return {"ok": False, "error": reply.get("error", "NOT_COUNTED")}
    if req["code"]:
        change_code()
    if req["duel"]:
        DUELS.virus_from_duel = True
    return {"ok": True, "message": "infected"}


def hideout_list(attacker, attacker_ip, same_machine, req):
    path = hideout_path(req["path"])
    if path is None or not os.path.isdir(path):
        return {"ok": False, "error": "NO_SUCH_FOLDER"}
    entries = []
    for name in sorted(os.listdir(path))[:200]:
        full = os.path.join(path, name)
        if os.path.islink(full):
            continue
        entries.append(name + "/" if os.path.isdir(full) else name)
    return {"ok": True, "path": req["path"].strip("/") or "/", "entries": entries}


def hideout_read(attacker, attacker_ip, same_machine, req):
    path = hideout_path(req["path"])
    if path is None or os.path.islink(path) or not os.path.isfile(path):
        return {"ok": False, "error": "NO_SUCH_FILE"}
    with open(path, "rb") as file:
        data = file.read(HIDEOUT_MAX_READ)
    return {"ok": True, "path": req["path"], "text": data.decode("utf-8", errors="replace")}


def my_code(attacker, attacker_ip, same_machine, req):
    if not same_machine:
        return {"ok": False, "error": "ONLY_ON_YOUR_OWN_PI"}
    setup_hideout()
    return {"ok": True, "code": SECRET_CODE, "hideout": HIDEOUT}


def challenge(attacker, attacker_ip, same_machine, req):
    """Someone challenges this Pi to a duel. The game name is checked against the
    fixed list; the challenger's name is cleaned before it is shown."""
    game = req["what"].lower()
    if game not in battle_games.DUELS:
        return {"ok": False, "error": "UNKNOWN_DUEL", "available": sorted(battle_games.DUELS)}
    challenger = "".join(c for c in attacker if c in NAME_CHARACTERS).strip() or "someone"
    if not DUELS.start(game, attacker_ip, req["tier"], req["seed"], req["label"], challenger):
        return {"ok": False, "error": "ALREADY_IN_A_DUEL"}
    return {"ok": True, "message": f"{game} duel accepted"}


def ping(attacker, attacker_ip, same_machine, req):
    return {"ok": True, "message": "pong"}


def set_name(attacker, attacker_ip, same_machine, req):
    """Only from this Pi's own client. Without a name: tells whether a name is needed."""
    if not same_machine:
        return {"ok": False, "error": "ONLY_ON_YOUR_OWN_PI"}
    if not req["name"]:
        return {"ok": True, "needs_name": NEEDS_NAME, "name": None if NEEDS_NAME else PLAYER_NAME}
    if not NEEDS_NAME:
        return {"ok": False, "error": "ALREADY_NAMED", "name": PLAYER_NAME}
    ok, error = choose_name(req["name"])
    if not ok:
        return {"ok": False, "error": error, "message": NAME_ERRORS.get(error, error)}
    return {"ok": True, "needs_name": False, "name": PLAYER_NAME}


def status(attacker, attacker_ip, same_machine, req):
    result = run_command(["systemctl", "is-active", "lightdm"])
    return {
        "ok": True,
        "player": PLAYER_NAME,
        "lightdm": result["stdout"] or "unknown",
        "effects": active_effects(),
        "virus": VIRUS_SCREEN.level,
        "mode": REFEREE.mode or "no referee",
        "referee_status": REFEREE.status or "not connected",
    }


# Explicit allowlist: ONLY these actions can be requested remotely.
ACTIONS = {
    "PING": ping,
    "STATUS": status,
    "SCREEN_OFF": make_attack("SCREEN_OFF"),
    "FLIP": make_attack("FLIP"),
    "ROTATE": make_attack("ROTATE"),
    "KEYBOARD_OFF": make_attack("KEYBOARD_OFF"),
    "SCRAMBLE": make_attack("SCRAMBLE"),
    "VIRUS": virus,
    "RECOVER": recover,
    "HIDEOUT_LS": hideout_list,
    "HIDEOUT_CAT": hideout_read,
    "MYCODE": my_code,
    "CHALLENGE": challenge,
    "SET_NAME": set_name,
}
READ_ONLY_ACTIONS = {"PING", "STATUS", "HIDEOUT_LS", "HIDEOUT_CAT", "MYCODE"}
OWN_PI_ACTIONS = {"SET_NAME"}        # only this Pi's own client; works without a referee


class BattleHandler(socketserver.StreamRequestHandler):
    timeout = SOCKET_TIMEOUT

    def handle(self):
        address = self.client_address[0]
        print(f"[CONNECTION] {address}")

        try:
            line = self.rfile.readline(8192)
            if not line:
                return

            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict):
                self.send_response({"ok": False, "error": "INVALID_REQUEST"})
                return

            if request.get("token") != TOKEN:
                self.send_response({"ok": False, "error": "AUTH_FAILED"})
                print(f"[REJECTED] Bad token from {address}")
                return

            action = str(request.get("action", "")).upper()
            attacker = str(request.get("attacker", "UNKNOWN"))[:32]

            if action not in ACTIONS:
                self.send_response({
                    "ok": False,
                    "error": "UNKNOWN_ACTION",
                    "available": sorted(ACTIONS.keys()),
                })
                return

            error = check_allowed(action, address)
            if error:
                print(f"[REFUSED] {action} from {attacker}: {error}")
                self.send_response({"ok": False, "action": action, "error": error})
                return

            print(f"[ACTION] {action} from {attacker} ({address})")
            # The client connected from this Pi's own address: it is the player themselves.
            same_machine = address.startswith("127.") or address == self.request.getsockname()[0]
            req = {
                "what": str(request.get("what", "")).upper()[:32],   # only ever compared to fixed names
                "code": str(request.get("code") or "").strip().upper()[:16],
                "path": str(request.get("path") or "")[:200],        # only used inside the hideout
                "duel": bool(request.get("duel")),                   # this attack is the result of a duel
                "tier": max(1, min(4, int(request.get("tier") or 1))) if str(request.get("tier") or 1).isdigit() else 1,
                "seed": int(request.get("seed") or 0) if str(request.get("seed") or 0).isdigit() else 0,
                "label": "".join(c for c in str(request.get("label") or "ATTACK") if c.isalnum() or c in "_ ")[:16],
                "name": str(request.get("name") or "").strip()[:40],     # SET_NAME only, checked there
            }
            result = ACTIONS[action](attacker, address, same_machine, req)

            response = {
                "action": action,
                "target": PLAYER_NAME,
                "attacker": attacker,
                **result,
            }
            self.send_response(response)

        except socket.timeout:  # TimeoutError only covers this on Python 3.10+
            print(f"[TIMEOUT] {address} sent nothing")
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_response({"ok": False, "error": "INVALID_JSON"})
        except Exception as exc:
            self.send_response({"ok": False, "error": str(exc)})

    def send_response(self, response):
        try:
            data = (json.dumps(response) + "\n").encode("utf-8")
            self.wfile.write(data)
        except OSError:
            pass


class BattleServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class DiscoveryServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True


class DiscoveryHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        try:
            request = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(request, dict):
            return
        if request.get("type") != "DISCOVER":
            return
        if request.get("token") != TOKEN:
            return
        if NEEDS_NAME:
            return            # nobody plays here yet

        # No "ip" field: the client uses the source address of this packet.
        response = {
            "type": "PLAYER",
            "player": PLAYER_NAME,
            "port": PORT,
        }
        sock.sendto(json.dumps(response).encode("utf-8"), self.client_address)


def start_discovery_server():
    server = DiscoveryServer((HOST, DISCOVERY_PORT), DiscoveryHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_effect(args):
    """sudo python3 battle_agent.py test flip|rotate|keyboard|layout [seconds]"""
    effects = {"flip": ("screen", "flip"), "rotate": ("screen", "rotate"),
               "keyboard": ("keyboard", "off"), "layout": ("keyboard", "scramble")}
    if not args or args[0] not in effects:
        print("Usage: sudo python3 battle_agent.py test flip|rotate|keyboard|layout [seconds]")
        return
    seconds = float(args[1]) if len(args) > 1 else 8.0
    group, kind = effects[args[0]]
    target = SCREEN_TURNER if group == "screen" else KEYBOARD
    result = target.start(kind)
    print(result)
    if not result.get("ok"):
        return
    print(f"{args[0]} for {seconds:.0f} seconds (Ctrl+C stops it early)...")
    try:
        time.sleep(seconds)
    except KeyboardInterrupt:
        pass
    finally:
        target.stop_all()
        time.sleep(0.5)
        print("restored")


def stop_on_sigterm(*_):
    raise KeyboardInterrupt


def main():
    global HWID, REFEREE
    if sys.argv[1:2] == ["test"]:
        test_effect(sys.argv[2:])
        return
    print("====================================")
    print("   PI BATTLE ROYALE - AGENT v0.9")
    print("====================================")
    # 'systemctl stop' / shutdown: stop the same way as Ctrl+C, so everything is restored
    signal.signal(signal.SIGTERM, stop_on_sigterm)
    HWID = get_hwid()
    print(f"Hardware  : {HWID}")
    REFEREE = resolve_identity()
    setup_hideout()
    atexit.register(restore_all)   # never leave the screen off when the agent stops
    threading.Thread(target=REFEREE.heartbeat_loop, daemon=True).start()
    threading.Thread(target=effects_timer_loop, daemon=True).start()

    print(f"Player    : {'(the client asks for a name)' if NEEDS_NAME else PLAYER_NAME}")
    print(f"Hideout   : {HIDEOUT}  (your code: {SECRET_CODE})")
    print(f"TCP listen: {HOST}:{PORT}")
    print(f"UDP listen: {HOST}:{DISCOVERY_PORT}")
    print("Actions   :", ", ".join(sorted(ACTIONS.keys())))
    if DEBUG:
        print("DEBUG     : everything allowed, also without a referee")
    print("Press Ctrl+C to stop.\n")

    discovery = start_discovery_server()
    with BattleServer((HOST, PORT), BattleHandler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n[STOPPED]")
        finally:
            restore_all()
            discovery.shutdown()
            discovery.server_close()


if __name__ == "__main__":
    main()
