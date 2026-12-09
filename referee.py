#!/usr/bin/env python3
"""
Pi Battle Royale - referee v0.9

Run this on its OWN machine (a spare Pi or a laptop next to the plant),
never on a player's Pi: a reflash would wipe it.

    python3 referee.py
    python3 referee.py --ledger /media/usb/ledger.jsonl     (ledger on a USB stick)

The referee is the memory of the game. It:
  - keeps the list of players (a reflashed Pi brings a NEW player)
  - knows which game mode is being played: coop, versus (versus teams: not built yet)
  - listens to heartbeats from the agents (UDP 5002)
  - takes registrations and attack/recovery reports from the agents (TCP 5003)
  - decides who is down and who is dead
  - runs the virus: an infected screen turns black over VIRUS_DURATION, then
    the player dies; after VIRUS_SPREAD_AFTER it jumps to the seat neighbours
  - coop: drains the plant's health and runs the final countdown
  - versus: declares the last player standing the winner
  - keeps everyone's POINTS (versus): every 30 s while not dead 1, then 2, 3...; attacks
    cost points; it flips the coin for every attack (task for the defender, or
    a duel) and pays out the result
  - writes every event to a JSON-lines ledger and rebuilds from it on startup
The Pis get the game from GitHub (type 'setup' for the line to run on a Pi).

If the referee is not running, nothing advances: no damage, no death timers,
no countdown, and the agents refuse attacks. The game simply waits.

Type 'help' at the prompt for commands. Without a keyboard (as a service)
it runs headless.
"""

import argparse
import json
import os
import socket
import socketserver
import sys
import queue
import random
import threading
import time
import uuid
from datetime import datetime

import battle_update   # where the game lives on GitHub (for 'setup')
import battle_games    # shared rules: attack levels, prices, points

# =========================
# CONFIG
# =========================
HOST = "0.0.0.0"
UDP_PORT = 5002   # discovery + heartbeats
TCP_PORT = 5003   # registration + attack/recovery reports
TOKEN = "POEP"
SOCKET_TIMEOUT = 5
DEBUG = os.environ.get("BATTLE_DEBUG") == "1"   # allow self-recovery for one-Pi testing
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LEDGER = os.path.join(HERE, "referee_ledger.jsonl")
NAME_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_- "

# Game modes. "versus teams" is listed but not built yet.
MODES = ["coop", "versus", "versus teams"]
MODES_BUILT = ["coop", "versus"]
DEFAULT_MODE = "versus"

# Attacks that make a player DOWN while they last (they undo themselves on the Pi).
# CURSOR is not one of them: a drifting mouse is a nuisance, you can still play.
TIMED_ATTACKS = {"SCREEN_OFF", "FLIP", "ROTATE", "KEYBOARD_OFF", "SCRAMBLE"}
ALL_ATTACKS = set(battle_games.ATTACK_TIER)
ATTACK_FORGOTTEN_AFTER = 900.0  # seconds: an attack nobody reported a result for is dropped

# =========================
# GAME RULES (guesses - tune these by watching a real day)
# =========================
STALE_HEARTBEAT = 2.0          # seconds after going down in which "no attacks" heartbeats are ignored
OFFLINE_AFTER = 6.0           # seconds without a heartbeat before a Pi counts as offline
PLANT_DRAIN_PER_MINUTE = 2.0   # coop: health lost per minute when EVERY player is down/dead
FINAL_COUNTDOWN = 45.0         # coop: seconds from "last Pi fell" to the plant dying
VIRUS_DURATION = 300.0         # seconds from infection to a fully black screen (= dead)
VIRUS_SPREAD_AFTER = 120.0     # seconds after infection that the virus jumps to both seat neighbours
SNAPSHOT_EVERY = 5.0           # seconds between plant snapshots in the ledger
MECHANISM_ENABLED = False      # the physical kill mechanism is not wired yet


# Game messages are printed by their own thread. On Windows, clicking in the
# console window freezes anything that prints; this way only the text waits,
# never the game itself.
OUTBOX = queue.Queue()


def say(text):
    OUTBOX.put(text)


def printer_loop():
    while True:
        print(OUTBOX.get(), flush=True)


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def clock(iso):
    """'2026-11-11T14:32:05' -> '14:32'"""
    return iso[11:16] if iso and len(iso) >= 16 else "?"


# =========================
# LEDGER
# =========================
class Ledger:
    """Append-only JSON-lines file. Every line is flushed to disk right away."""

    def __init__(self, path):
        self.path = path
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)

    def read_all(self):
        events = []
        try:
            with open(self.path, "r", encoding="utf-8") as file:
                for number, line in enumerate(file, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        events.append(json.loads(line))
                    except json.JSONDecodeError:
                        # Usually a half-written last line after a power cut.
                        print(f"[LEDGER] skipped damaged line {number}")
        except FileNotFoundError:
            pass
        return events

    def append(self, event):
        with open(self.path, "a", encoding="utf-8") as file:
            file.write(json.dumps(event) + "\n")
            file.flush()
            os.fsync(file.fileno())


# =========================
# NAMES
# =========================
def check_name(name):
    """Return an error code, or None if the name is fine."""
    if not name:
        return "NAME_EMPTY"
    if len(name) > 32:
        return "NAME_TOO_LONG"
    if any(character not in NAME_CHARACTERS for character in name):
        return "NAME_INVALID"
    return None


# =========================
# GAME STATE
# =========================
class Game:
    """
    All state changes go through emit(): the event is written to the ledger
    first, then applied. On startup the same apply() replays the ledger, so
    the live game and the rebuilt game can never disagree.

    Players are keyed by a player ID (pid) that the agent keeps in its
    battle_config.json. A reflash wipes that file, so whoever sits down at a
    reflashed Pi is a new player. The previous player of that Pi is retired:
    kept in the ledger, but no longer part of the game.
    """

    def __init__(self, ledger):
        self.ledger = ledger
        self.lock = threading.RLock()
        self.game_number = 0
        self.reset(DEFAULT_MODE)
        # Live-only info (not in the ledger): who is online, from which IP.
        self.live = {}   # pid -> {"last_seen", "ip", "hwid", "effects"}
        self.attacks = {}   # attack id -> attack waiting for its task / duel result
        self.hits = {}      # pid -> [{"id", "action", "by"}]: attacks that lost a duel, to apply on their own Pi
        self.last_snapshot = (None, None)
        self.last_snapshot_time = 0.0

    def reset(self, mode):
        self.mode = mode
        self.players = {}     # pid -> player dict (includes retired players)
        self.seating = []     # pids in ring order
        self.game_time = 0.0  # seconds the game has been running (pauses when referee is down)
        self.health = 100.0
        self.countdown = None
        self.over = False
        self.winner = None    # versus: pid of the last player standing
        self.income_clock = 0.0
        self.income_round = 0     # how many payouts this game had: the next one pays one more
        self.bombs = {}       # bomb id -> {"id", "holder", "seed", "deadline" (game time), "pot", "passes", "by"}

    # ---------- events ----------
    def emit(self, event_type, quiet=False, **fields):
        event = {"type": event_type, "t": now_iso(), "gt": round(self.game_time, 1), **fields}
        self.ledger.append(event)
        self.apply(event)
        if not quiet:
            say(f"\n[{clock(event['t'])}] {self.describe(event)}")
        return event

    def apply(self, event):
        kind = event.get("type")
        self.game_time = max(self.game_time, float(event.get("gt", 0)))
        pid = event.get("pid")
        player = self.players.get(pid)

        if kind == "new_game":
            self.reset(event.get("mode", DEFAULT_MODE))
            self.game_number = event.get("game", self.game_number + 1)
        elif kind == "register":
            self.players[pid] = {
                "pid": pid,
                "hwid": event.get("hwid"),
                "name": event["name"],
                "status": "alive",
                "retired": False,
                "deaths": 0,
                "died_at": None,
                "down_since": None,
                "down_by": None,
                "virus_since": None,   # game time of infection, None = healthy
                "virus_by": None,
                "virus_spread": False,
                "points": battle_games.POINTS_START,
                "blackout": False,     # killed by a bomb: the screen stays black
                "immune": False,       # bought the vaccin: no virus any more, but can't defuse bombs
            }
            # A new player on a reflashed Pi sits where the previous one sat.
            old = event.get("takes_seat_of")
            if old in self.seating:
                self.seating[self.seating.index(old)] = pid
        elif kind == "retire" and player:
            player["retired"] = True
        elif kind == "rename" and player:
            player["name"] = event["name"]
        elif kind == "seat":
            self.seating = [p for p in event.get("order", []) if p in self.players]
        elif kind == "down" and player:
            player["status"] = "down"
            player["down_since"] = float(event.get("gt", self.game_time))
            player["down_by"] = event.get("by")
        elif kind in ("recovered", "revive") and player:
            player["status"] = "alive"
            player["down_since"] = None
            player["down_by"] = None
            if kind == "revive":
                player["virus_since"] = None
                player["virus_spread"] = False
                player["blackout"] = False
        elif kind == "infected" and player:
            player["virus_since"] = float(event.get("gt", self.game_time))
            player["virus_by"] = event.get("by")
            player["virus_spread"] = False
        elif kind == "vaccinated" and player:
            player["immune"] = True
            player["virus_since"] = None
            player["virus_spread"] = False
        elif kind == "virus_spread" and player:
            player["virus_spread"] = True
        elif kind == "cured" and player:
            player["virus_since"] = None
            player["virus_spread"] = False
        elif kind == "death" and player:
            player["status"] = "dead"
            player["deaths"] += 1
            player["died_at"] = event.get("t")
            player["down_since"] = None
            if event.get("cause") == "bomb":
                player["blackout"] = True
        elif kind == "countdown_start":
            self.countdown = float(event.get("seconds", FINAL_COUNTDOWN))
        elif kind == "countdown_cancel":
            self.countdown = None
        elif kind == "snapshot":
            self.health = float(event.get("health", self.health))
            self.countdown = event.get("countdown")
        elif kind == "plant_dead":
            self.over = True
            self.health = 0.0
            self.countdown = None
        elif kind == "winner":
            self.over = True
            self.winner = pid
        elif kind == "gift":                   # the referee hands out points by hand
            for receiver in event.get("pids", []):
                if receiver in self.players:
                    self.players[receiver]["points"] += int(event.get("amount", 0))
        elif kind == "income":
            if "round" in event:
                self.income_round = int(event["round"])
            for receiver in event.get("pids", []):
                if receiver in self.players:
                    self.players[receiver]["points"] += int(event.get("amount", 1))
        elif kind == "bomb":
            self.bombs[event["id"]] = {"id": event["id"], "holder": pid, "seed": event.get("seed"),
                                       "deadline": float(event.get("deadline", 0)), "pot": int(event.get("pot", 0)),
                                       "passes": 0, "by": event.get("by")}
        elif kind == "bomb_pass" and event.get("id") in self.bombs:
            bomb = self.bombs[event["id"]]
            bomb["holder"] = event.get("to")
            bomb["passes"] += 1
            bomb["pot"] += -int(event.get("points", 0))
        elif kind in ("bomb_defused", "bomb_exploded"):
            self.bombs.pop(event.get("id"), None)
        if kind in ("attack", "defended", "duel_won", "refund", "bomb_pass", "bomb_defused", "vaccinated") and player:
            player["points"] += int(event.get("points", 0))      # negative for "attack" and "bomb_pass"

    def describe(self, event):
        kind = event.get("type")
        name = event.get("name") or self.name_of(event.get("pid"))
        if kind == "new_game":
            return f"NEW GAME #{event.get('game')} - mode: {event.get('mode', DEFAULT_MODE).upper()}"
        if kind == "register":
            return f"{name} joined"
        if kind == "retire":
            return f"{name} left (their Pi was reflashed for a new player)"
        if kind == "rename":
            return f"{event.get('old')} is now called {name}"
        if kind == "gift":
            who = event.get("to") or ", ".join(self.name_of(p) for p in event.get("pids", []))
            return f"The referee gave {event.get('amount')} points to {who}"
        if kind == "seat":
            return "Seating: " + ", ".join(self.name_of(p) for p in event.get("order", []))
        if kind == "down":
            return f"{name} is DOWN (by {event.get('by')})"
        if kind == "recovered":
            return f"{name} is back up (by {event.get('by')})"
        if kind == "revive":
            return f"{name} revived by the referee"
        if kind == "death":
            return f"{name} DIED" + {"virus": " (virus)", "bomb": " (bomb)"}.get(event.get("cause"), "")
        if kind == "bomb":
            return f"{name} has a BOMB (from {event.get('by')}) - {int(battle_games.BOMB_SECONDS)}s"
        if kind == "bomb_pass":
            return f"{name} passes a bomb {str(event.get('side', '')).lower()} to {self.name_of(event.get('to'))} ({-int(event.get('points', 0))} points)"
        if kind == "vaccinated":
            cured = " (and is cured)" if event.get("cured") else ""
            return f"{name} bought the VACCIN for {-int(event.get('points', 0))} points{cured}"
        if kind == "bomb_defused":
            return f"{name} DEFUSED a bomb, +{event.get('points')} points"
        if kind == "bomb_exploded":
            how = "cut the wrong wire" if event.get("reason") == "wire" else "ran out of time"
            if event.get("reason") == "gone":
                how = "is gone"
            return f"a bomb EXPLODED on {name} ({how})"
        if kind == "infected":
            return f"{name} is INFECTED (by {event.get('by')}) - black screen in {int(VIRUS_DURATION)}s"
        if kind == "cured":
            return f"{name} beat the virus (won their task)"
        if kind == "virus_spread":
            return f"the virus on {name} is spreading to their neighbours"
        if kind == "self_recovery_blocked":
            return f"{name} tried to recover themselves - not counted"
        if kind == "countdown_start":
            return f"LAST PI FELL - plant dies in {int(event.get('seconds', 0))}s unless someone is revived"
        if kind == "countdown_cancel":
            return "Countdown cancelled - someone is standing again"
        if kind == "plant_dead":
            return "THE PLANT IS DEAD"
        if kind == "winner":
            return f"{name} WINS - last player standing" if event.get("pid") else "Nobody survived"
        what = str(event.get("action", "")).replace("SCRAMBLE", "LAYOUT").replace("SCREEN_OFF", "SCREEN")
        target = self.name_of(event.get("target"))
        if kind == "attack":
            paid = f" ({-int(event.get('points', 0))} points)" if event.get("points") else ""
            way = "a DUEL" if event.get("way") == "duel" else f"a task for {target}"
            sender = self.name_of(event.get("pid")) if event.get("pid") else event.get("by")
            return f"{sender} sends {what} to {target}{paid} - {way}"
        if kind == "defended":
            won = "won the duel" if event.get("way") == "duel" else "won the task"
            gain = f", +{event.get('points')} points" if event.get("points") else ""
            return f"{name} {won} against {event.get('by')}'s {what}{gain}"
        if kind == "duel_won":
            return f"{name} won the duel: {what} hits {target}, +{event.get('points')} points back"
        if kind == "hit":
            return f"{what} hits {name} (by {event.get('by')})"
        if kind == "refund":
            return f"{name} gets {event.get('points')} points back ({what} was called off)"
        return kind

    def rebuild(self):
        events = self.ledger.read_all()
        for event in events:
            self.apply(event)
        return len(events)

    # ---------- lookups ----------
    def active(self):
        """Players taking part right now (not retired)."""
        return {pid: p for pid, p in self.players.items() if not p["retired"]}

    def name_of(self, pid):
        player = self.players.get(pid)
        return player["name"] if player else str(pid)

    def find_by_name(self, name):
        wanted = name.strip().lower()
        for player in self.active().values():
            if player["name"].lower() == wanted:
                return player
        return None

    def find_by_ip(self, ip, exclude=None):
        for pid, info in self.live.items():
            if info.get("ip") == ip and pid != exclude and pid in self.active():
                return self.players[pid]
        return None

    def is_online(self, pid):
        info = self.live.get(pid)
        return bool(info) and time.time() - info["last_seen"] < OFFLINE_AFTER

    def neighbours(self, pid):
        """(left, right) in the seating ring, or (None, None) if not seated."""
        if pid not in self.seating or len(self.seating) < 2:
            return None, None
        index = self.seating.index(pid)
        return self.seating[index - 1], self.seating[(index + 1) % len(self.seating)]

    def counts(self):
        """Who is in play. Offline players who are alive are treated as absent."""
        alive = fallen = 0
        for pid, player in self.active().items():
            if player["status"] in ("down", "dead"):
                fallen += 1
            elif self.is_online(pid):
                alive += 1
        return alive, fallen

    # ---------- messages from agents ----------
    def hello(self, pid):
        with self.lock:
            player = self.active().get(pid)
            if not player:
                return {"ok": True, "known": False, **self.game_state()}
            return {"ok": True, "known": True, **self.public(player), **self.game_state()}

    def register(self, hwid, name, pid):
        with self.lock:
            if pid in self.players:
                player = self.players[pid]
                if player["retired"]:
                    return {"ok": False, "error": "REPLACED"}
                return {"ok": True, "known": True, **self.public(player), **self.game_state()}
            error = check_name(name)
            if error:
                return {"ok": False, "error": error}
            if self.find_by_name(name):
                return {"ok": False, "error": "NAME_TAKEN"}
            pid = pid or uuid.uuid4().hex[:12]
            # Whoever played on this Pi before is replaced by the new player.
            previous = None
            for old in list(self.active().values()):
                if old["hwid"] == hwid:
                    self.emit("retire", pid=old["pid"])
                    previous = old["pid"]
            self.emit("register", pid=pid, hwid=hwid, name=name, takes_seat_of=previous)
            return {"ok": True, "known": True, **self.public(self.players[pid]), **self.game_state()}

    def heartbeat(self, pid, hwid, ip, effects):
        with self.lock:
            self.live[pid] = {"last_seen": time.time(), "ip": ip, "hwid": hwid, "effects": effects}
            player = self.players.get(pid)
            if not player or player["retired"]:
                return {"type": "HEARTBEAT_ACK", "known": False,
                        "replaced": bool(player), **self.game_state()}
            effects = [effect for effect in effects if effect in TIMED_ATTACKS]   # the cursor doesn't count
            if not self.over:
                if effects and player["status"] == "alive":
                    self.emit("down", pid=pid, by="unknown", effects=effects)
                elif (not effects and player["status"] == "down"
                      and self.game_time - (player["down_since"] or 0) >= STALE_HEARTBEAT):
                    # The attack ran out on its own. (A heartbeat sent just before the attack
                    # can arrive after it; the grace period keeps that from undoing the attack.)
                    self.emit("recovered", pid=pid, by="timer")
            return {"type": "HEARTBEAT_ACK", "known": True, **self.public(player), **self.game_state()}

    def start_attack(self, target_pid, action, attacker, attacker_ip):
        """An agent got attacked. Check, charge the attacker, flip the coin. The attack
        lands only later: if the defender loses the task, or whoever loses the duel."""
        with self.lock:
            self.forget_old_attacks()
            target = self.active().get(target_pid)
            if action not in ALL_ATTACKS:
                return {"ok": False, "error": "UNKNOWN_ATTACK"}
            if not target:
                return {"ok": False, "error": "TARGET_NOT_IN_THE_GAME"}
            if self.over:
                return {"ok": False, "error": "GAME_OVER"}
            if target["status"] == "dead":
                return {"ok": False, "error": "TARGET_IS_DEAD"}
            if action == "VIRUS" and target.get("immune"):
                return {"ok": False, "error": "TARGET_IS_IMMUNE"}
            if action == "VIRUS" and target["virus_since"] is not None:
                return {"ok": False, "error": "ALREADY_INFECTED"}
            sender = self.find_by_ip(attacker_ip, exclude=target_pid)
            if self.mode == "versus":
                if not sender:
                    return {"ok": False, "error": "ATTACKER_NOT_IN_THE_GAME"}
                if sender["status"] == "dead":
                    return {"ok": False, "error": "DEAD_PLAYERS_CANNOT_ATTACK"}
                cost = battle_games.price(action)
                if sender["points"] < cost:
                    return {"ok": False, "error": "NOT_ENOUGH_POINTS", "points": sender["points"], "price": cost}
                way = "duel" if random.random() < battle_games.DUEL_CHANCE else "task"
            else:
                cost, way = 0, "task"          # coop: the enemy attacks for free; always a task
            attack_id = uuid.uuid4().hex[:10]
            self.attacks[attack_id] = {"id": attack_id, "attacker": sender["pid"] if sender else None,
                                       "by": sender["name"] if sender else attacker[:32],
                                       "target": target_pid, "action": action, "price": cost,
                                       "way": way, "since": time.time()}
            self.emit("attack", pid=sender["pid"] if sender else None, by=attacker[:32], target=target_pid,
                      action=action, way=way, points=-cost)
            return {"ok": True, "id": attack_id, "way": way, "price": cost,
                    "points": sender["points"] if sender else None}

    def attack_result(self, reporter_pid, attack_id, result):
        """The defender's agent tells how it went: defended (task won), hit (task lost),
        duel_won / duel_lost (from the defender's side), draw, or cancel (the duel never started)."""
        with self.lock:
            attack = self.attacks.get(attack_id)
            if not attack or attack["target"] != reporter_pid:
                return {"ok": True, "counted": False}
            del self.attacks[attack_id]
            target, sender = attack["target"], attack["attacker"]
            action, cost, way = attack["action"], attack["price"], attack["way"]
            if self.over:
                return {"ok": True, "counted": False}
            if result in ("defended", "duel_won"):
                self.emit("defended", pid=target, by=attack["by"], action=action, way=way, points=cost)
                if result == "duel_won" and sender:
                    self.hit(sender, action, by=self.name_of(target), attack_id=attack_id, pot=cost)
            elif result in ("hit", "duel_lost"):
                if result == "duel_lost" and sender:
                    self.emit("duel_won", pid=sender, target=target, action=action,
                              points=battle_games.refund_for_duel_win(action) if cost else 0)
                self.hit(target, action, by=attack["by"], attack_id=attack_id, on_own_pi=True, pot=cost)
            elif result == "cancel" and sender and cost:
                self.emit("refund", pid=sender, action=action, points=cost)
            return {"ok": True, "counted": True}

    def hit(self, pid, action, by, attack_id, on_own_pi=False, pot=0):
        """The attack lands on pid. The virus is kept here; other attacks run on the Pi:
        the defender's agent applies it itself (on_own_pi), the attacker's agent hears it in its heartbeat."""
        player = self.players.get(pid)
        if not player or player["status"] == "dead":
            return
        self.emit("hit", pid=pid, by=by, action=action)
        if action == "BOMB":
            # the bomb lives here, in the ledger; the holder's Pi hears about it in its heartbeat
            self.emit("bomb", pid=pid, id=attack_id, by=by, seed=random.randrange(1, 1 << 30), pot=pot,
                      deadline=round(self.game_time + battle_games.BOMB_SECONDS, 1))
        elif action == "VIRUS":
            if player["virus_since"] is None and not player.get("immune"):
                self.emit("infected", pid=pid, by=by)
        elif not on_own_pi:
            self.hits.setdefault(pid, []).append({"id": attack_id, "action": action, "by": by})

    def bomb_neighbour(self, pid, side):
        """The first player on that side of pid who is in the game, alive and online. None if nobody.
        Seat order is clockwise: each next seat is to the RIGHT, and it is a circle, so the
        last one seated sits to the LEFT of the first."""
        if pid not in self.seating:
            return None
        ring, step = self.seating, (-1 if side == "LEFT" else 1)
        index = ring.index(pid)
        for distance in range(1, len(ring)):
            other = ring[(index + step * distance) % len(ring)]
            player = self.players.get(other)
            if player and not player["retired"] and player["status"] != "dead" and self.is_online(other):
                return other
        return None

    def explode(self, bomb, reason):
        holder = self.players.get(bomb["holder"])
        self.emit("bomb_exploded", pid=bomb["holder"], id=bomb["id"], reason=reason)
        if holder and holder["status"] != "dead" and reason != "gone":
            self.emit("death", pid=holder["pid"], name=holder["name"], cause="bomb")

    def bomb_action(self, pid, bomb_id, do, value):
        """The holder cuts a wire (value = 0-3) or passes the bomb (value = LEFT / RIGHT)."""
        with self.lock:
            bomb = self.bombs.get(bomb_id)
            if self.over:
                return {"ok": False, "error": "GAME_OVER"}
            if not bomb or bomb["holder"] != pid:
                return {"ok": False, "error": "NOT_YOUR_BOMB"}
            if self.game_time >= bomb["deadline"]:
                self.explode(bomb, "time")
                return {"ok": True, "result": "exploded"}
            if do == "cut" and self.players[pid].get("immune"):
                return {"ok": False, "error": "CANNOT_DEFUSE"}         # the price of the vaccin
            if do == "cut":
                if str(value) == str(battle_games.bomb_defuse_wire(bomb["seed"])):
                    share = battle_games.bomb_pot_share(bomb["pot"])
                    self.emit("bomb_defused", pid=pid, id=bomb_id, points=share)
                    return {"ok": True, "result": "defused", "points": share}
                self.explode(bomb, "wire")
                return {"ok": True, "result": "exploded"}
            if do == "pass" and value in ("LEFT", "RIGHT"):
                to = self.bomb_neighbour(pid, value)
                if to is None:
                    return {"ok": False, "error": "NOBODY_THERE"}
                cost = battle_games.bomb_pass_price(bomb["passes"])
                if self.players[pid]["points"] < cost:
                    return {"ok": False, "error": "NOT_ENOUGH_POINTS", "points": self.players[pid]["points"],
                            "price": cost}
                self.emit("bomb_pass", pid=pid, id=bomb_id, to=to, side=value, points=-cost)
                return {"ok": True, "result": "passed", "to": self.name_of(to)}
            return {"ok": False, "error": "UNKNOWN_BOMB_ACTION"}

    def vaccinate(self, pid):
        """The secret vaccin: at least VACCIN_PRICE points, and it takes all of them."""
        with self.lock:
            player = self.active().get(pid)
            if not player:
                return {"ok": False, "error": "NOT_IN_THE_GAME"}
            if self.over:
                return {"ok": False, "error": "GAME_OVER"}
            if player["status"] == "dead":
                return {"ok": False, "error": "DEAD"}
            if player.get("immune"):
                return {"ok": False, "error": "ALREADY_VACCINATED"}
            if player["points"] < battle_games.VACCIN_PRICE:
                return {"ok": False, "error": "NOT_ENOUGH_POINTS", "points": player["points"],
                        "price": battle_games.VACCIN_PRICE}
            paid, cured = player["points"], player["virus_since"] is not None
            self.emit("vaccinated", pid=pid, points=-paid, cured=cured)
            return {"ok": True, "paid": paid, "cured": cured}

    def tick_bombs(self):
        for bomb in list(self.bombs.values()):
            holder = self.players.get(bomb["holder"])
            if not holder or holder["retired"] or holder["status"] == "dead":
                self.explode(bomb, "gone")          # the holder died of something else: the bomb is gone
            elif self.game_time >= bomb["deadline"]:
                self.explode(bomb, "time")

    def hit_done(self, pid, attack_id):
        with self.lock:
            self.hits[pid] = [h for h in self.hits.get(pid, []) if h["id"] != attack_id]
            return {"ok": True}

    def forget_old_attacks(self):
        for attack_id, attack in list(self.attacks.items()):
            if time.time() - attack["since"] > ATTACK_FORGOTTEN_AFTER:
                del self.attacks[attack_id]

    def report(self, pid, action, attacker, attacker_ip, ok, remaining=(), what=""):
        """An agent tells us it was attacked or recovered."""
        with self.lock:
            player = self.active().get(pid)
            if not player or self.over:
                return {"ok": True, "counted": False}
            target_ip = self.live.get(pid, {}).get("ip")
            known_attacker = self.find_by_ip(attacker_ip, exclude=pid)
            by = known_attacker["name"] if known_attacker else attacker
            from_self = (attacker_ip == target_ip or attacker_ip.startswith("127.")
                         or attacker.strip().lower() == player["name"].lower())

            if known_attacker and known_attacker["status"] == "dead":
                return {"ok": True, "counted": False, "error": "DEAD_PLAYERS_CANNOT_ATTACK"}

            if action in TIMED_ATTACKS and ok and player["status"] == "alive":
                self.emit("down", pid=pid, by=by, effects=[action])
                return {"ok": True, "counted": True}

            if action == "RECOVER" and player["status"] == "down":
                if self.mode != "coop":
                    return {"ok": True, "counted": False, "error": "NO_RECOVERY_IN_" + self.mode.upper()}
                if from_self and not DEBUG:
                    self.emit("self_recovery_blocked", pid=pid)
                    return {"ok": True, "counted": False, "error": "SELF_RECOVERY_FORBIDDEN"}
                if remaining:
                    # Another attack is still active on this Pi: still down.
                    return {"ok": True, "counted": False, "still_active": remaining}
                self.emit("recovered", pid=pid, by=by)
                return {"ok": True, "counted": True}

            return {"ok": True, "counted": False}

    def public(self, player):
        return {
            "pid": player["pid"],
            "name": player["name"],
            "status": player["status"],
            "deaths": player["deaths"],
            "died_at": player["died_at"],
            "virus": 1.0 if player.get("blackout") else round(self.virus_level(player), 3),
            "virus_seed": player["virus_since"] if player["virus_since"] is not None or not player.get("blackout")
                          else f"bomb-{player['pid']}",
            "points": player["points"],
            "immune": bool(player.get("immune")),
            "hits": list(self.hits.get(player["pid"], [])),
            "bombs": [] if self.over else [
                {"id": bomb["id"], "seed": bomb["seed"], "left": round(max(0.0, bomb["deadline"] - self.game_time), 1),
                 "pass_price": battle_games.bomb_pass_price(bomb["passes"]),
                 "left_name": self.name_of(self.bomb_neighbour(player["pid"], "LEFT")) if self.bomb_neighbour(player["pid"], "LEFT") else "",
                 "right_name": self.name_of(self.bomb_neighbour(player["pid"], "RIGHT")) if self.bomb_neighbour(player["pid"], "RIGHT") else "",
                 "can_cut": not player.get("immune")}
                for bomb in self.bombs.values() if bomb["holder"] == player["pid"]],
        }

    def virus_level(self, player):
        """0.0 = healthy, 1.0 = screen fully black."""
        if player["virus_since"] is None:
            return 0.0
        if player["status"] == "dead":
            return 1.0
        return min(1.0, max(0.0, (self.game_time - player["virus_since"]) / VIRUS_DURATION))

    def dead_ips(self):
        """IP addresses of dead players, so agents can refuse their attacks."""
        return sorted({self.live[pid]["ip"] for pid, p in self.active().items()
                       if p["status"] == "dead" and pid in self.live})

    def game_state(self):
        state = {
            "game": self.game_number,
            "mode": self.mode,
            "over": self.over,
            "dead_ips": self.dead_ips(),
        }
        if self.mode == "coop":
            state["plant"] = round(self.health, 1)
            state["countdown"] = None if self.countdown is None else round(self.countdown)
        if self.mode == "versus":
            state["winner"] = self.name_of(self.winner) if self.winner else None
        return state

    # ---------- the clock ----------
    def tick(self, dt):
        with self.lock:
            if self.over or not self.active():
                return
            self.game_time += dt

            # Being down never kills: only the virus and the bomb do.
            self.tick_virus()
            self.tick_bombs()

            if self.mode == "versus":
                self.income_clock += dt
                while self.income_clock >= battle_games.POINTS_EVERY:
                    self.income_clock -= battle_games.POINTS_EVERY
                    earners = [pid for pid, p in self.active().items()
                               if p["status"] != "dead" and self.is_online(pid)]
                    round_number = self.income_round + 1       # counts up even if nobody earns this time
                    self.emit("income", quiet=True, pids=earners, round=round_number,
                              amount=battle_games.income(round_number))

            if self.mode == "coop":
                self.tick_coop(dt)
            elif self.mode == "versus":
                self.tick_versus()

    def tick_virus(self):
        for pid, player in list(self.active().items()):
            if player["virus_since"] is None or player["status"] == "dead":
                continue
            age = self.game_time - player["virus_since"]
            if age >= VIRUS_SPREAD_AFTER and not player["virus_spread"]:
                self.emit("virus_spread", pid=pid)
                for neighbour in set(self.neighbours(pid)) - {None, pid}:
                    other = self.players[neighbour]
                    if other["status"] != "dead" and other["virus_since"] is None and not other.get("immune"):
                        self.emit("infected", pid=neighbour, by=f"virus from {player['name']}")
            if age >= VIRUS_DURATION:
                self.emit("death", pid=pid, name=player["name"], cause="virus")

    def tick_versus(self):
        """Last player standing wins. Needs at least two players."""
        players = self.active()
        if len(players) < 2:
            return
        standing = [pid for pid, p in players.items() if p["status"] != "dead"]
        if len(standing) == 1:
            self.emit("winner", pid=standing[0])
        elif not standing:
            self.emit("winner", pid=None)

    def tick_coop(self, dt):
        alive, fallen = self.counts()
        in_play = alive + fallen

        # Plant drain, scaled by the share of players that have fallen
        if in_play:
            self.health -= PLANT_DRAIN_PER_MINUTE / 60.0 * dt * (fallen / in_play)
            self.health = max(self.health, 0.0)

        # Final countdown
        if self.countdown is None:
            if in_play and alive == 0 and fallen > 0:
                self.emit("countdown_start", seconds=FINAL_COUNTDOWN)
        elif alive > 0:
            self.emit("countdown_cancel")
        else:
            self.countdown -= dt

        if self.health <= 0 or (self.countdown is not None and self.countdown <= 0):
            self.emit("plant_dead")
            trigger_mechanism()
            return

        # Snapshot so a restart resumes from (almost) the same place
        state = (round(self.health, 1), None if self.countdown is None else round(self.countdown))
        if state != self.last_snapshot and time.time() - self.last_snapshot_time >= SNAPSHOT_EVERY:
            self.emit("snapshot", quiet=True, health=state[0], countdown=self.countdown)
            self.last_snapshot = state
            self.last_snapshot_time = time.time()


def trigger_mechanism():
    """Placeholder for the physical mechanism. Safe-off until it is built,
    and even then: arming key + e-stop + spring return, never driven from GPIO directly."""
    if not MECHANISM_ENABLED:
        say("[MECHANISM] not enabled - nothing moves")
        return
    # TODO: drive the relay/motor driver here once the hardware exists.


# =========================
# NETWORK
# =========================
GAME = None


def parse(data):
    try:
        request = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(request, dict) or request.get("token") != TOKEN:
        return None
    return request


class UdpHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        request = parse(data)
        if not request:
            return
        kind = request.get("type")
        if kind == "REFEREE_DISCOVER":
            reply = {"type": "REFEREE", "tcp_port": TCP_PORT}
        elif kind == "HEARTBEAT":
            pid = str(request.get("pid") or "")[:64]
            hwid = str(request.get("hwid", ""))[:64]
            if not pid:
                # Not registered yet: just tell the agent the game state.
                with GAME.lock:
                    reply = {"type": "HEARTBEAT_ACK", "known": False, **GAME.game_state()}
            else:
                effects = request.get("effects") or []
                if not isinstance(effects, list):
                    effects = []
                effects = [str(effect)[:32] for effect in effects][:16]
                reply = GAME.heartbeat(pid, hwid, self.client_address[0], effects)
        else:
            return
        sock.sendto(json.dumps(reply).encode("utf-8"), self.client_address)


class TcpHandler(socketserver.StreamRequestHandler):
    timeout = SOCKET_TIMEOUT

    def handle(self):
        try:
            request = parse(self.rfile.readline(8192))
            if not request:
                self.reply({"ok": False, "error": "BAD_REQUEST"})
                return
            kind = request.get("type")
            pid = str(request.get("pid") or "")[:64]
            hwid = str(request.get("hwid", ""))[:64]
            if kind == "HELLO":
                self.reply(GAME.hello(pid))
            elif kind == "REGISTER":
                if not hwid:
                    self.reply({"ok": False, "error": "NO_HWID"})
                else:
                    self.reply(GAME.register(hwid, str(request.get("name", "")).strip(), pid))
            elif kind == "ATTACK":
                self.reply(GAME.start_attack(pid, str(request.get("action", "")).upper()[:32],
                                             str(request.get("attacker", "UNKNOWN"))[:32],
                                             str(request.get("attacker_ip", ""))))
            elif kind == "RESULT":
                self.reply(GAME.attack_result(pid, str(request.get("id", ""))[:32],
                                              str(request.get("result", ""))[:16]))
            elif kind == "BOMB":
                self.reply(GAME.bomb_action(pid, str(request.get("id", ""))[:32], str(request.get("do", ""))[:8],
                                            str(request.get("value", "")).upper()[:8]))
            elif kind == "VACCINE":
                self.reply(GAME.vaccinate(pid))
            elif kind == "HIT_DONE":
                self.reply(GAME.hit_done(pid, str(request.get("id", ""))[:32]))
            elif kind == "EVENT":
                self.reply(GAME.report(
                    pid,
                    str(request.get("action", "")).upper(),
                    str(request.get("attacker", "UNKNOWN"))[:32],
                    str(request.get("attacker_ip", "")),
                    bool(request.get("ok")),
                    [str(effect)[:32] for effect in (request.get("remaining") or [])
                     if isinstance(request.get("remaining"), list)][:16],
                    str(request.get("what") or "").upper()[:32],
                ))
            else:
                self.reply({"ok": False, "error": "UNKNOWN_TYPE"})
        except socket.timeout:
            pass
        except Exception as exc:
            self.reply({"ok": False, "error": str(exc)})

    def reply(self, response):
        try:
            self.wfile.write((json.dumps(response) + "\n").encode("utf-8"))
        except OSError:
            pass


class ThreadedUdp(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True


class ThreadedTcp(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def clock_loop(game):
    last = time.monotonic()
    while True:
        time.sleep(1.0)
        current = time.monotonic()
        try:
            game.tick(current - last)
        except Exception as exc:
            say(f"[CLOCK] error: {exc}")
        last = current


# =========================
# CONSOLE
# =========================
def print_status(game):
    with game.lock:
        print(f"Game #{game.game_number}   mode {game.mode.upper()}   game time {int(game.game_time)}s")
        if game.mode == "coop":
            if game.over:
                print("Plant: DEAD")
            else:
                countdown = "" if game.countdown is None else f"   FINAL COUNTDOWN {int(game.countdown)}s"
                print(f"Plant: {game.health:.1f} / 100{countdown}")
        elif game.mode == "versus" and game.over:
            print(f"Winner: {game.name_of(game.winner)}" if game.winner else "Nobody survived")
        players = game.active()
        if not players:
            print("No players yet.")
            return
        order = [p for p in game.seating if p in players] + [p for p in players if p not in game.seating]
        print(f"{'seat':<5}{'name':<34}{'state':<26}{'points':<8}neighbours")
        for pid in order:
            player = players[pid]
            seat = str(game.seating.index(pid) + 1) if pid in game.seating else "-"
            state = player["status"].upper()
            if player["status"] == "down":
                state = f"DOWN {max(0, int(game.game_time - player['down_since']))}s"
            elif player["status"] == "dead":
                state = f"DEAD {clock(player['died_at'])}"
            if player["virus_since"] is not None and player["status"] != "dead":
                state += f" VIRUS {int(game.virus_level(player) * 100)}%"
            if player.get("immune"):
                state += " IMMUNE"
            bombs = sum(1 for bomb in game.bombs.values() if bomb["holder"] == pid)
            if bombs:
                state += f" BOMB x{bombs}"
            if not game.is_online(pid):
                state += " (off)"
            left, right = game.neighbours(pid)
            neighbours = f"{game.name_of(left)} | {game.name_of(right)}" if left else ""
            print(f"{seat:<5}{player['name']:<34}{state:<26}{player.get('points', 0):<8}{neighbours}")
        retired = len(game.players) - len(players)
        if retired:
            print(f"({retired} earlier player(s) left when their Pi was reflashed)")


def print_setup():
    print("Put the game on a Pi (in a terminal on the Pi, with internet), then reboot it:")
    print(f"    {battle_update.INSTALL_COMMAND}")
    print("Remove it again:")
    print(f"    {battle_update.UNINSTALL_COMMAND}")
    print("Updates: push to GitHub, restart the Pis.")


def print_help():
    print("Commands:")
    print("  status                         Players, mode, plant / winner")
    print("  new game [coop|versus]         Clear all players and start a game (versus if no mode given)")
    print("  mode                           Show the current mode")
    print("  seat Name1, Name2, Name3       Set seating order (a ring, comma separated): going round")
    print("                                 the table, each next name sits to the RIGHT of the one before")
    print("  rename Old Name -> New Name    Fix a typo in a name")
    print("  revive Name                    Bring a down or dead player back")
    print("  give 20 [Name]                 Give points: to everyone still alive, or to one player")
    print("  log [n]                        Show the last n ledger lines (default 15)")
    print("  setup                          The line that puts the game on a Pi (and the one that removes it)")
    print("  help                           This list")
    print("  quit                           Stop the referee (the game pauses)")


def console(game):
    print_help()
    while True:
        try:
            line = input("\nreferee> ").strip()
        except EOFError:
            # No keyboard (running as a service): keep going headless.
            while True:
                time.sleep(3600)
        if not line:
            continue
        verb, _, rest = line.partition(" ")
        verb = verb.lower()
        rest = rest.strip()

        if verb in ("quit", "exit", "q"):
            return
        if verb == "help":
            print_help()
        elif verb == "setup":
            print_setup()
        elif verb == "status":
            print_status(game)
        elif verb == "mode":
            print(f"Mode: {game.mode}. Available: {', '.join(MODES)}. Change it with 'new game <mode>'.")
        elif verb == "seat":
            names = [name.strip() for name in rest.split(",") if name.strip()]
            with game.lock:
                found = [game.find_by_name(name) for name in names]
                missing = [name for name, player in zip(names, found) if not player]
                if missing:
                    print("Unknown player(s): " + ", ".join(missing))
                    continue
                order = [player["pid"] for player in found]
                if len(set(order)) != len(order):
                    print("A player appears twice.")
                    continue
                game.emit("seat", order=order)
        elif verb == "rename":
            old, arrow, new = rest.partition("->")
            old, new = old.strip(), new.strip()
            if not arrow or not old or not new:
                print("Usage: rename Old Name -> New Name")
                continue
            with game.lock:
                player = game.find_by_name(old)
                error = check_name(new)
                taken = game.find_by_name(new)
                if not player:
                    print(f"No player called '{old}'.")
                elif error:
                    print(f"Can't use that name: {error}")
                elif taken and taken is not player:
                    print("That name is taken.")
                else:
                    game.emit("rename", pid=player["pid"], old=player["name"], name=new)
        elif verb == "revive":
            with game.lock:
                player = game.find_by_name(rest)
                if not player:
                    print(f"No player called '{rest}'.")
                elif player["status"] == "alive" and player["virus_since"] is None:
                    print(f"{player['name']} is alive and not infected.")
                else:
                    game.emit("revive", pid=player["pid"], by="referee")   # also cures the virus
        elif verb == "give":
            amount, _, name = rest.partition(" ")
            name = name.strip()
            if not amount.isdigit() or int(amount) <= 0:
                print("Usage: give <points> [Name]   (no name = every player who is not dead)")
                continue
            with game.lock:
                if name:
                    player = game.find_by_name(name)
                    if not player:
                        print(f"No player called '{name}'.")
                        continue
                    game.emit("gift", pids=[player["pid"]], amount=int(amount), to=player["name"])
                else:
                    pids = [pid for pid, p in game.active().items() if p["status"] != "dead"]
                    if not pids:
                        print("Nobody to give points to.")
                        continue
                    game.emit("gift", pids=pids, amount=int(amount), to="everyone still alive")
        elif verb == "new" and rest.lower().startswith("game"):
            mode = rest[4:].strip().lower() or DEFAULT_MODE     # plain "new game" = versus
            if mode not in MODES:
                print(f"Usage: new game <mode>   modes: {', '.join(MODES)}")
                continue
            if mode not in MODES_BUILT:
                print(f"'{mode}' is not built yet.")
                continue
            answer = input(f"This clears all players and starts a {mode} game. Type yes: ").strip().lower()
            if answer == "yes":
                with game.lock:
                    game.emit("new_game", game=game.game_number + 1, mode=mode)
        elif verb == "log":
            count = int(rest) if rest.isdigit() else 15
            for event in game.ledger.read_all()[-count:]:
                print(json.dumps(event))
        else:
            print("Unknown command. Type 'help'.")


def main():
    global GAME
    parser = argparse.ArgumentParser(description="Pi Battle Royale referee")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER, help="path of the ledger file (put it on a USB stick)")
    args = parser.parse_args()

    threading.Thread(target=printer_loop, daemon=True).start()
    GAME = Game(Ledger(args.ledger))
    count = GAME.rebuild()

    print("====================================")
    print("  PI BATTLE ROYALE - REFEREE v0.9")
    print("====================================")
    print(f"Ledger    : {os.path.abspath(args.ledger)} ({count} events)")
    print(f"UDP listen: {HOST}:{UDP_PORT}  (discovery, heartbeats)")
    print(f"TCP listen: {HOST}:{TCP_PORT}  (registration, reports)")
    print(f"Pi setup  : {battle_update.INSTALL_COMMAND}")
    if DEBUG:
        print("DEBUG     : self-recovery allowed")
    if count == 0:
        with GAME.lock:
            GAME.emit("new_game", game=1, mode=DEFAULT_MODE)
    else:
        print(f"Restored game #{GAME.game_number} ({GAME.mode}): {len(GAME.active())} players"
              + (", game over" if GAME.over else ""))

    udp = start(ThreadedUdp((HOST, UDP_PORT), UdpHandler))
    tcp = start(ThreadedTcp((HOST, TCP_PORT), TcpHandler))
    threading.Thread(target=clock_loop, args=(GAME,), daemon=True).start()

    try:
        console(GAME)
    except KeyboardInterrupt:
        pass
    finally:
        print("\n[STOPPED] The game is paused until the referee runs again.")
        udp.shutdown()
        tcp.shutdown()


if __name__ == "__main__":
    sys.exit(main())
