#!/usr/bin/env python3
"""
Pi Battle Royale - games: the tasks (pygame) and the virus overlay (Tk)

Try a task yourself, in a terminal on the Pi's desktop:
    python3 battle_games.py task quicktime 1      (difficulty 1, 2, 3 or 4)
    python3 battle_games.py task simon 3
    python3 battle_games.py task basket 2
    python3 battle_games.py task balance 2
    python3 battle_games.py task oddone 3
    python3 battle_games.py task steady 1
    python3 battle_games.py overlay --demo        (what the virus looks like)
    python3 battle_games.py bomb 123 80 3 Ann Ben  (a bomb: seed, seconds left, pass price, neighbours)
    python3 battle_games.py vaccin 75              (the vaccin shop, with 75 points)

Duels (pong, penalty, brawl, maze, hidnogg) happen when an attack turns into a duel
(half of all attacks): the attacker's Pi hosts, the defender's Pi joins over TCP port 5004.

The agent and the client start these themselves:
    task <name> <difficulty> [seconds] [title...]   exit code 0 = won, 1 = lost
    overlay                                         reads "<seed> <level>" lines
    bomb <seed> <seconds left> <pass price> <left name> <right name> [cut|nocut] [message]   ("-" = nobody)
    vaccin <points>                                 prints BUY or CLOSED
                                                    prints CUT <wire>, PASS LEFT, PASS RIGHT, BOOM or CLOSED
    duel <game> host|guest <peer ip> <difficulty> <seed> <attack> <opponent>
                                                    exit code 0 = won, 1 = lost, 3 = draw, 4 = no opponent

Tasks need pygame:  sudo apt install python3-pygame
Pixel art: put PNG files in an 'assets' folder next to this file (see README).
Anything missing is drawn with simple shapes instead.
"""

import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")

# =========================
# RULES SHARED BY THE AGENT AND THE CLIENT (no pygame needed for these)
# =========================
# Attack level 1-4: stronger attacks cost more and get harder tasks.
ATTACK_TIER = {
    "SCREEN_OFF": 1,
    "FLIP": 1,
    "ROTATE": 2,
    "KEYBOARD_OFF": 2,
    "CURSOR": 2,
    "SCRAMBLE": 3,
    "BOMB": 3,
    "VIRUS": 4,
}
# POINTS: what an attack of each level costs. A defender who wins the task or the
# duel earns the same amount; an attacker who wins the duel gets half back (rounded up).
ATTACK_PRICE = {1: 2, 2: 5, 3: 6, 4: 45}
POINTS_START = 5          # points every player starts a game with
POINTS_INCOME = 1         # every 30 seconds, every player that is not dead gets points:
POINTS_INCOME_STEP = 1    #   1 the first time, then 2, then 3 ... (one more each time)
POINTS_EVERY = 30


def income(round_number):
    """What everyone gets at the n-th payout of the game (1, 2, 3 ...)."""
    return POINTS_INCOME + POINTS_INCOME_STEP * (round_number - 1)
DUEL_CHANCE = 0.5         # chance that an attack becomes a duel (otherwise: the defender gets a task)
SPECIAL_PRICE = {"BOMB": 12}   # attacks that cost something else than their level's price

# THE BOMB (a hot potato): whoever holds it when the time runs out, or cuts a wrong wire, dies.
BOMB_SECONDS = 60         # the fuse; it keeps running when the bomb is passed on
BOMB_PASS_FIRST = 3       # passing the bomb to a neighbour costs 3 points the first time ...
BOMB_PASS_STEP = 1        # ... and 1 more for every pass after that (per bomb)
BOMB_POT_SHARE = 0.75     # defusing it pays this share of everything paid for it (rounded up)

# THE VACCIN (secret: the command is hidden in the layout attack's cheat sheet)
VACCIN_COMMAND = "there_is_no_virus"
VACCIN_PRICE = 60         # you need at least 60 points, and it takes ALL your points

WINDOW_TASKS = ["quicktime", "simon", "basket", "balance", "oddone", "steady"]
MOUSE_TASKS = ["simon", "oddone", "steady"]       # these work while the keyboard is switched off


def price(effect):
    return SPECIAL_PRICE.get(effect, ATTACK_PRICE[ATTACK_TIER[effect]])


def bomb_pass_price(passes):
    """What the next pass costs when the bomb was passed 'passes' times already."""
    return BOMB_PASS_FIRST + BOMB_PASS_STEP * passes


def bomb_pot_share(pot):
    """What defusing pays: 75% of the pot, rounded up."""
    return -(-pot * int(BOMB_POT_SHARE * 100) // 100)


def refund_for_duel_win(effect):
    """What the attacker gets back for winning the duel: half the price, rounded up."""
    return (price(effect) + 1) // 2


def save_task(effect, active=()):
    """Task the defender gets before the attack lands. 'active' = attacks already on this Pi."""
    if "KEYBOARD_OFF" in active:
        return random.choice(MOUSE_TASKS)   # only the mouse works right now
    return random.choice(WINDOW_TASKS)


INTRO_SECONDS = 5.0      # every task and duel starts with its name, an explanation and a 5 s countdown

TASK_HELP = {
    "quicktime": "Press SPACE when the needle is in the bright zone",
    "simon": "Watch the squares, then click them in the same order",
    "basket": "LEFT / RIGHT arrows: catch the falling balls",
    "balance": "LEFT / RIGHT: keep the pole up",
    "oddone": "Click the one that is different",
    "steady": "Follow the path with the glove",
}

# =========================
# TASKS (pygame)
# =========================
W, H = 320, 240          # pixel-art canvas; the window scales it up
# Fullscreen: on a Pi 3 the graphics chip then does the enlarging (about 110 frames
# per second). A big normal window has to be enlarged by the processor (about 19).
# BATTLE_WINDOWED=1 gives a normal window, for testing on a laptop.
FULLSCREEN = os.environ.get("BATTLE_WINDOWED") != "1"


def open_window():
    import pygame
    flags = pygame.SCALED | (pygame.FULLSCREEN if FULLSCREEN else 0)
    return pygame.display.set_mode((W, H), flags)


def wants_out(event):
    """Closing the window, or Esc (there is no close button in fullscreen)."""
    import pygame
    return event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE)
BLACK = (12, 12, 16)
DIM = (40, 40, 52)
GREY = (120, 120, 140)
WHITE = (235, 235, 240)
GREEN = (90, 220, 120)
RED = (230, 70, 70)
YELLOW = (250, 210, 80)


def draw_intro(screen, title, subtitle, lines, highlight, left, highlight_color=YELLOW, controls=()):
    """The intro screen: big name, who/why, how to play, the controls and the countdown."""
    import math
    import pygame
    fonts = draw_intro.__dict__.setdefault("fonts", {})
    if not fonts:
        fonts.update(small=pygame.font.Font(None, 18), title=pygame.font.Font(None, 40), count=pygame.font.Font(None, 44))
    small = fonts["small"]
    screen.fill(BLACK)
    center_text(screen, fonts["title"], title, 8, YELLOW)
    if subtitle:
        center_text(screen, small, subtitle, 38, GREY)
    if controls == "BRAWL_WALL":                 # Brawl: every move at once, far too many to remember
        center_text(screen, small, lines[0], 56)
        center_text(screen, small, highlight, 70, highlight_color)
        draw_brawl_moves(screen, 86)
        center_text(screen, fonts["count"], str(max(1, math.ceil(left))), 209, YELLOW)
        return
    y = 58
    for line in lines:
        center_text(screen, small, line, y)
        y += 15
    if highlight:
        center_text(screen, small, highlight, y + 3, highlight_color)
    y = 124
    for key, action in controls:                 # one key cap + what it does, per row
        label = small.render(key, False, BLACK)
        text = small.render(action, False, WHITE)
        cap = pygame.Rect(0, y, label.get_width() + 10, 15)
        cap.x = (W - (cap.width + 8 + text.get_width())) // 2
        pygame.draw.rect(screen, WHITE, cap, border_radius=3)
        screen.blit(label, (cap.x + 5, y + 2))
        screen.blit(text, (cap.right + 8, y + 2))
        y += 18
    center_text(screen, fonts["count"], str(max(1, math.ceil(left))), 209, YELLOW)


def center_text(surface, font, text, y, color=WHITE):
    image = font.render(text, False, color)
    x = (W - image.get_width()) // 2
    surface.blit(font.render(text, False, (0, 0, 0)), (x + 1, y + 1))     # shadow: readable on backgrounds
    surface.blit(image, (x, y))


ART = {}           # name -> image (or None if the file is missing)
FRAMES = {}        # (name, flipped) -> list of animation frames


def art(name):
    """assets/<name>.png at its own size, loaded once. None if missing (the game draws shapes)."""
    if name not in ART:
        import pygame
        path = os.path.join(ASSETS, name + ".png")
        try:
            ART[name] = pygame.image.load(path).convert_alpha() if os.path.exists(path) else None
        except pygame.error:
            ART[name] = None
    return ART[name]


def frames(name, width, flipped=False):
    """The frames of an animation strip (frames side by side), mirrored if facing left."""
    key = (name, flipped)
    if key not in FRAMES:
        import pygame
        sheet = art(name)
        if sheet is None:
            FRAMES[key] = None
        else:
            cut = [sheet.subsurface((i * width, 0, width, sheet.get_height())).copy()
                   for i in range(sheet.get_width() // width)]
            FRAMES[key] = [pygame.transform.flip(f, True, False) for f in cut] if flipped else cut
    return FRAMES[key]


def load_sprite(name, size):
    """assets/<name>.png scaled to size with sharp pixels, or None."""
    import pygame
    path = os.path.join(ASSETS, name + ".png")
    if not os.path.exists(path):
        return None
    try:
        image = pygame.image.load(path).convert_alpha()
        return pygame.transform.scale(image, size)
    except pygame.error:
        return None


class Task:
    """Base class. Subclasses set self.result to True (won) or False (lost)."""

    def __init__(self, tier):
        self.tier = max(1, min(4, tier))
        self.result = None

    def event(self, event):
        pass

    def update(self, dt):
        pass

    def draw(self, surface, font):
        pass


class QuickTime(Task):
    """A needle sweeps around a ring. SPACE while it is inside the bright zone.
    Harder = faster needle, smaller zone, more hits in a row."""

    SPEED = {1: 0.55, 2: 0.9, 3: 1.2, 4: 1.5}      # turns per second
    ZONE = {1: 70, 2: 48, 3: 36, 4: 26}             # zone size in degrees
    HITS = {1: 1, 2: 2, 3: 3, 4: 3}
    MAX_TURNS = 3                            # per hit, then you were too slow

    TITLE = "QUICKTIME"
    CONTROLS = [("SPACE", "stop the needle")]

    def intro(self):
        hits = self.HITS[self.tier]
        return ["A needle spins around the circle.", "Stop it inside the yellow zone.",
                f"Hit it {hits} time{'s' if hits > 1 else ''} in a row."]

    def __init__(self, tier):
        super().__init__(tier)
        self.angle = 0.0
        self.turned = 0.0
        self.hits = 0
        self.direction = 1
        self.new_zone()

    def new_zone(self):
        self.zone_start = (self.angle + random.uniform(120, 240)) % 360
        self.turned = 0.0

    def in_zone(self):
        return (self.angle - self.zone_start) % 360 <= self.ZONE[self.tier]

    def event(self, event):
        import pygame
        if event.type == pygame.KEYDOWN and event.key == pygame.K_SPACE:
            if self.in_zone():
                self.hits += 1
                if self.hits >= self.HITS[self.tier]:
                    self.result = True
                else:
                    self.direction *= -1
                    self.new_zone()
            else:
                self.result = False

    def update(self, dt):
        step = 360 * self.SPEED[self.tier] * dt
        self.angle = (self.angle + step * self.direction) % 360
        self.turned += step
        if self.turned > 360 * self.MAX_TURNS:
            self.result = False

    def draw(self, surface, font):
        import math
        import pygame
        cx, cy, r = W // 2, H // 2 + 10, 70
        pygame.draw.circle(surface, DIM, (cx, cy), r, 10)
        zone = self.ZONE[self.tier]
        for degree in range(int(zone) + 1):              # bright zone, drawn as dots
            a = math.radians(self.zone_start + degree - 90)
            pygame.draw.circle(surface, YELLOW, (cx + math.cos(a) * (r - 5), cy + math.sin(a) * (r - 5)), 5)
        a = math.radians(self.angle - 90)
        pygame.draw.line(surface, RED, (cx, cy), (cx + math.cos(a) * (r + 6), cy + math.sin(a) * (r + 6)), 3)
        pygame.draw.circle(surface, WHITE, (cx, cy), 4)
        text = font.render(f"{self.hits} / {self.HITS[self.tier]}", False, WHITE)
        surface.blit(text, (cx - text.get_width() // 2, cy + r + 10))


class Simon(Task):
    """Four dark squares light up one by one; click them in the same order.
    Harder = longer sequence, shown faster. Mouse only (works with the keyboard off)."""

    LENGTH = {1: 3, 2: 5, 3: 6, 4: 7}
    SHOW = {1: 0.6, 2: 0.5, 3: 0.4, 4: 0.25}          # seconds each square stays lit (never flashing fast)
    GAP = 0.2

    TITLE = "SIMON SAYS"
    CONTROLS = [("MOUSE", "click the squares")]

    def intro(self):
        return ["The four squares light up one by one.", "Click them in the same order.",
                f"{self.LENGTH[self.tier]} steps to remember."]

    def __init__(self, tier):
        super().__init__(tier)
        self.sequence = [random.randrange(4) for _ in range(self.LENGTH[self.tier])]
        self.clock = -0.8                    # short pause before the first square
        self.showing = True
        self.typed = 0
        self.flash = None                    # (square, seconds left) after a click
        size, gap = 70, 12
        left = (W - 2 * size - gap) // 2
        top = (H - 2 * size - gap) // 2 + 12
        self.rects = []
        import pygame
        for index in range(4):
            x = left + (index % 2) * (size + gap)
            y = top + (index // 2) * (size + gap)
            self.rects.append(pygame.Rect(x, y, size, size))

    def lit_square(self):
        if self.flash:
            return self.flash[0]
        if not self.showing or self.clock < 0:
            return None
        step = self.SHOW[self.tier] + self.GAP
        index = int(self.clock // step)
        if index < len(self.sequence) and (self.clock % step) < self.SHOW[self.tier]:
            return self.sequence[index]
        return None

    def update(self, dt):
        self.clock += dt
        if self.showing and self.clock >= len(self.sequence) * (self.SHOW[self.tier] + self.GAP):
            self.showing = False
        if self.flash:
            square, left = self.flash
            self.flash = (square, left - dt) if left - dt > 0 else None

    def event(self, event):
        import pygame
        if self.showing or event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return
        for index, rect in enumerate(self.rects):
            if rect.collidepoint(event.pos):
                self.flash = (index, 0.2)
                if index != self.sequence[self.typed]:
                    self.result = False
                    return
                self.typed += 1
                if self.typed == len(self.sequence):
                    self.result = True
                return

    def draw(self, surface, font):
        import pygame
        lit = self.lit_square()
        for index, rect in enumerate(self.rects):
            sprite = SPRITES.get("simon_on" if index == lit else "simon_off")
            if sprite:
                surface.blit(sprite, rect)
            else:
                pygame.draw.rect(surface, WHITE if index == lit else BLACK, rect)
                pygame.draw.rect(surface, GREY, rect, 2)
        label = "watch..." if self.showing else f"{self.typed} / {len(self.sequence)}"
        text = font.render(label, False, WHITE)
        surface.blit(text, ((W - text.get_width()) // 2, H - 22))


class Basket(Task):
    """Move a basket left and right between lanes and catch the falling balls.
    Harder = more balls to catch, faster falling, fewer misses allowed."""

    LANES, ROWS = 5, 8
    CATCH = {1: 6, 2: 10, 3: 12, 4: 15}
    MISSES = {1: 3, 2: 2, 3: 1, 4: 2}
    FALL = {1: 0.35, 2: 0.28, 3: 0.25, 4: 0.20}       # seconds per row
    SPAWN = {1: 1.5, 2: 1.1, 3: 0.9, 4: 0.72}         # seconds between new balls

    TITLE = "BASKET"
    CONTROLS = [("LEFT", "basket left"), ("RIGHT", "basket right")]

    def intro(self):
        return ["Balls fall from the top.", f"Catch {self.CATCH[self.tier]} balls.",
                f"Miss {self.MISSES[self.tier]} and you fail."]

    def __init__(self, tier):
        super().__init__(tier)
        self.lane = self.LANES // 2
        self.balls = []                      # [lane, row]
        self.caught = 0
        self.missed = 0
        self.fall_clock = 0.0
        self.spawn_clock = self.SPAWN[self.tier] - 0.3
        self.cell = 23
        self.left = (W - self.LANES * self.cell) // 2
        self.top = 24

    def event(self, event):
        import pygame
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_LEFT:
                self.lane = max(0, self.lane - 1)
            elif event.key == pygame.K_RIGHT:
                self.lane = min(self.LANES - 1, self.lane + 1)

    def update(self, dt):
        self.spawn_clock += dt
        if self.spawn_clock >= self.SPAWN[self.tier]:
            self.spawn_clock = 0.0
            self.balls.append([random.randrange(self.LANES), 0])
        self.fall_clock += dt
        if self.fall_clock >= self.FALL[self.tier]:
            self.fall_clock = 0.0
            for ball in self.balls:
                ball[1] += 1
            for ball in [b for b in self.balls if b[1] >= self.ROWS - 1]:
                self.balls.remove(ball)
                if ball[0] == self.lane:
                    self.caught += 1
                else:
                    self.missed += 1
        if self.caught >= self.CATCH[self.tier]:
            self.result = True
        elif self.missed >= self.MISSES[self.tier]:
            self.result = False

    def draw(self, surface, font):
        import pygame
        c = self.cell
        frame = pygame.Rect(self.left, self.top, self.LANES * c, self.ROWS * c)
        pygame.draw.rect(surface, DIM, frame, 1)
        ball_sprite, basket_sprite = SPRITES.get("ball"), SPRITES.get("basket")
        for lane, row in self.balls:
            center = (self.left + lane * c + c // 2, self.top + row * c + c // 2)
            if ball_sprite:
                surface.blit(ball_sprite, ball_sprite.get_rect(center=center))
            else:
                pygame.draw.circle(surface, YELLOW, center, c // 3)
        basket = pygame.Rect(self.left + self.lane * c + 2, self.top + (self.ROWS - 1) * c + 6, c - 4, c - 10)
        if basket_sprite:
            surface.blit(basket_sprite, basket)
        else:
            pygame.draw.rect(surface, GREEN, basket, border_radius=3)
        info = f"caught {self.caught}/{self.CATCH[self.tier]}   missed {self.missed}/{self.MISSES[self.tier]}"
        text = font.render(info, False, WHITE)
        surface.blit(text, ((W - text.get_width()) // 2, H - 18))


# =========================
# MORE TASKS: balance (arrows), odd one out (mouse), steady hand (mouse)
# =========================
def user_head():
    """The 11 x 10 head from the user's punch frame (hair, headband, face), or None."""
    import pygame
    sheet = art("Brawler_punch")
    return sheet.subsurface((7, 27, 11, 10)).copy() if sheet else None


def user_glove():
    import pygame
    sheet = art("Brawler_punch")
    return sheet.subsurface((28, 39, 5, 5)).copy() if sheet else None


# =========================
# BALANCE: keep the wobbly pole upright
# =========================
class Balance(Task):
    TITLE = "BALANCE"
    CONTROLS = [("LEFT / RIGHT", "push the top of the pole")]
    HOLD = {1: 7, 2: 7, 3: 7, 4: 7}            # seconds to survive
    WOBBLE = {1: 40.0, 2: 50.0, 3: 65.0, 4: 85.0}  # how hard the random gusts push
    GRAVITY = {1: 160.0, 2: 190.0, 3: 225.0, 4: 260.0}  # how fast a leaning pole falls further
    FALL = 70                             # degrees: past this, it falls over

    def __init__(self, tier):
        super().__init__(tier)
        self.angle = random.choice((-1, 1)) * random.uniform(6, 10)   # degrees, positive = leaning right
        self.speed = 0.0
        self.held = 0.0
        self.left = self.right = False
        self.gust, self.gust_clock = 0.0, 0.0

    def intro(self):
        return ["A pole wobbles on a stand.", "Keep it from falling over.", f"Hold on for {self.HOLD[self.tier]} seconds."]

    def event(self, event):
        import pygame
        if event.type in (pygame.KEYDOWN, pygame.KEYUP):
            down = event.type == pygame.KEYDOWN
            if event.key == pygame.K_LEFT:
                self.left = down
            elif event.key == pygame.K_RIGHT:
                self.right = down

    def update(self, dt):
        self.gust_clock -= dt
        if self.gust_clock <= 0:                                  # a new random gust every half second
            self.gust_clock = random.uniform(0.3, 0.7)
            self.gust = random.uniform(-1, 1) * self.WOBBLE[self.tier]
        push = (self.right - self.left) * 160.0
        gravity = self.GRAVITY[self.tier] * math.sin(math.radians(self.angle))
        self.speed += (gravity + self.gust + push) * dt
        self.speed *= 1 - 1.2 * dt
        self.angle += self.speed * dt
        self.held += dt
        if abs(self.angle) > self.FALL:
            self.result = False
        elif self.held >= self.HOLD[self.tier]:
            self.result = True

    def draw(self, surface, font):
        import pygame
        pivot = (W // 2, 196)
        # danger zones at both sides
        for side in (-1, 1):
            for deg in range(self.FALL - 18, self.FALL + 8, 2):
                a = math.radians(side * deg - 90)
                pygame.draw.circle(surface, (120, 30, 30), (pivot[0] + math.cos(a) * 110, pivot[1] + math.sin(a) * 110), 3)
        a = math.radians(self.angle - 90)
        tip = (pivot[0] + math.cos(a) * 120, pivot[1] + math.sin(a) * 120)
        pygame.draw.line(surface, BLACK, pivot, tip, 8)                       # the pole: crude, outlined
        pygame.draw.line(surface, WHITE, pivot, tip, 4)
        pygame.draw.circle(surface, BLACK, (int(tip[0]), int(tip[1])), 8)          # a plain weight on top
        pygame.draw.circle(surface, YELLOW, (int(tip[0]), int(tip[1])), 7)
        pygame.draw.rect(surface, WHITE, (int(tip[0]) - 3, int(tip[1]) - 4, 2, 2))
        pygame.draw.polygon(surface, (119, 84, 39), [(pivot[0] - 16, 214), (pivot[0] + 16, 214), (pivot[0], pivot[1])])   # the stand
        pygame.draw.polygon(surface, BLACK, [(pivot[0] - 16, 214), (pivot[0] + 16, 214), (pivot[0], pivot[1])], 1)
        shown = max(0, math.ceil(self.HOLD[self.tier] - self.held))
        center_text(surface, font, f"hold on: {shown}", 24, YELLOW)
        arrow = "<<<" if self.angle > 25 else ">>>" if self.angle < -25 else ""
        if arrow:
            center_text(surface, font, arrow, 40, RED)


# =========================
# ODD ONE OUT: a grid of the fighter's head, one is different
# =========================
def variant(head, kind):
    """Change a few pixels of the user's head. Positions are in the 11 x 10 head."""
    import pygame
    h = head.copy()
    skin = (119, 84, 39)
    if kind == "blue headband":
        for x in range(2, 9):
            if h.get_at((x, 3))[:3] == (255, 255, 255):
                h.set_at((x, 3), (52, 98, 204))
    elif kind == "gold hair":
        for x in range(11):
            for y in (0, 1):
                if h.get_at((x, y)).a and h.get_at((x, y))[:3] == (0, 0, 0):
                    h.set_at((x, y), (240, 192, 40))
    elif kind == "no eyes":
        h.set_at((5, 4), skin); h.set_at((7, 4), skin)
    elif kind == "no mouth":
        for x in range(4, 8):
            h.set_at((x, 6), skin)
    elif kind == "one spike missing":
        h.set_at((5, 0), (0, 0, 0, 0))
    elif kind == "squint":
        h.set_at((5, 4), skin); h.set_at((4, 4), (0, 0, 0))
    elif kind == "small mouth":
        h.set_at((4, 6), skin); h.set_at((7, 6), skin)
    return h


class OddOneOut(Task):
    """A grid of plain squares ("pixels") in one colour; one has a slightly different shade.
    Easter egg: 1 in 10 times the user's fighter heads, with one head slightly different."""
    TITLE = "ODD ONE OUT"
    CONTROLS = [("MOUSE", "click the one that is different")]
    PIXEL_GRID = {1: 5, 2: 7, 3: 8, 4: 10}         # squares per row
    SHADE = {1: 0.10, 2: 0.09, 3: 0.08, 4: 0.055}     # how different the odd colour is (smaller = harder)
    HEAD_GRID = {1: 3, 2: 4, 3: 5, 4: 5}          # the easter egg grid
    ROUNDS = {1: 3, 2: 3, 3: 3, 4: 3}
    KINDS = {1: ["blue headband", "gold hair"], 2: ["no eyes", "no mouth", "gold hair"],
             3: ["one spike missing", "squint", "no mouth"],
             4: ["one spike missing", "squint", "small mouth"]}
    HEADS_CHANCE = 0.1                      # 1 in 10: the fighter's heads (easter egg)

    def __init__(self, tier):
        super().__init__(tier)
        self.heads = random.random() < self.HEADS_CHANCE and user_head() is not None
        self.round = 0
        self.new_round()

    def grid(self):
        return self.HEAD_GRID[self.tier] if self.heads else self.PIXEL_GRID[self.tier]

    def intro(self):
        n = self.PIXEL_GRID[self.tier]
        return [f"{n * n} squares, all the same colour...", "...except one. Click it.",
                f"{self.ROUNDS[self.tier]} rounds; one wrong click and you fail."]

    def new_round(self):
        import colorsys
        n = self.grid()
        self.odd = random.randrange(n * n)
        if self.heads:
            self.kind = random.choice(self.KINDS[self.tier])
            self.scale = {3: 5, 4: 4, 5: 3}[n]
            self.cell = (11 * self.scale + 6, 10 * self.scale + 6)
        else:
            hue = random.random()
            light = random.uniform(0.4, 0.6)
            sat = random.uniform(0.5, 0.8)
            shift = self.SHADE[self.tier] * random.choice((-1, 1))   # a bit lighter or a bit darker
            to_rgb = lambda l: tuple(int(c * 255) for c in colorsys.hls_to_rgb(hue, max(0.0, min(1.0, l)), sat))
            self.color, self.odd_color = to_rgb(light), to_rgb(light + shift)
            size = 186 // n
            self.cell = (size, size)
        self.left = (W - n * self.cell[0]) // 2
        self.top = 42 + (186 - n * self.cell[1]) // 2

    def rect(self, index):
        import pygame
        n = self.grid()
        col, row = index % n, index // n
        gap = 4 if self.heads else 2
        return pygame.Rect(self.left + col * self.cell[0], self.top + row * self.cell[1], self.cell[0] - gap, self.cell[1] - gap)

    def event(self, event):
        import pygame
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return
        n = self.grid()
        for i in range(n * n):
            if self.rect(i).collidepoint(event.pos):
                if i != self.odd:
                    self.result = False
                    return
                self.round += 1
                if self.round >= self.ROUNDS[self.tier]:
                    self.result = True
                else:
                    self.new_round()
                return

    def draw(self, surface, font):
        import pygame
        n = self.grid()
        if self.heads:
            head = user_head()
            normal = pygame.transform.scale(head, (11 * self.scale, 10 * self.scale))
            odd = pygame.transform.scale(variant(head, self.kind), (11 * self.scale, 10 * self.scale))
        for i in range(n * n):
            r = self.rect(i)
            if self.heads:
                pygame.draw.rect(surface, DIM, r)
                pygame.draw.rect(surface, GREY, r, 1)
                image = odd if i == self.odd else normal
                surface.blit(image, (r.centerx - image.get_width() // 2, r.centery - image.get_height() // 2))
            else:
                pygame.draw.rect(surface, self.odd_color if i == self.odd else self.color, r)
        center_text(surface, font, f"round {self.round + 1} / {self.ROUNDS[self.tier]}", 24, YELLOW)


# =========================
# STEADY HAND: drag the glove along the path without touching the edge
# =========================
class SteadyHand(Task):
    TITLE = "STEADY HAND"
    HIDE_CURSOR = True
    CONTROLS = [("MOUSE", "move from START to GOAL")]
    WIDTH = {1: 13, 2: 12, 3: 9, 4: 7}            # width of the path in pixels
    WIGGLES = {1: 2, 2: 3, 3: 4, 4: 5}

    def __init__(self, tier):
        super().__init__(tier)
        import pygame
        self.points = []
        phase, amp = random.uniform(0, 6.28), random.uniform(38, 52)
        for i in range(90):
            x = 26 + i * (W - 52) / 89
            y = 128 + amp * math.sin(phase + i / 89 * self.WIGGLES[self.tier] * 2 * math.pi) * (0.6 + 0.4 * math.sin(i / 20))
            self.points.append((x, y))
        self.path = pygame.Surface((W, H), pygame.SRCALPHA)
        width = self.WIDTH[self.tier]
        pygame.draw.lines(self.path, (40, 60, 120), False, self.points, width)
        for p in self.points:
            pygame.draw.circle(self.path, (40, 60, 120), p, width // 2)
        self.mask = pygame.mask.from_surface(self.path)
        self.start, self.goal = self.points[0], self.points[-1]
        self.going = False
        self.mouse = (0, 0)
        self.trail = []

    def intro(self):
        return ["Put the glove on START.", "Then follow the path to GOAL.",
                f"Touch the edge and you fail. Path: {self.WIDTH[self.tier]} pixels wide."]

    def inside(self, pos):
        x, y = int(pos[0]), int(pos[1])
        return 0 <= x < W and 0 <= y < H and self.mask.get_at((x, y))

    def event(self, event):
        import pygame
        if event.type != pygame.MOUSEMOTION:
            return
        self.mouse = event.pos
        if not self.going:
            if math.dist(self.mouse, self.start) < self.WIDTH[self.tier] / 2:
                self.going = True
            return
        self.trail = (self.trail + [self.mouse])[-40:]
        if not self.inside(self.mouse):
            self.result = False
        elif math.dist(self.mouse, self.goal) < self.WIDTH[self.tier] / 2:
            self.result = True

    def draw(self, surface, font):
        import pygame
        surface.blit(self.path, (0, 0))
        edge = self.mask.outline()
        if len(edge) > 2:
            for p in edge[::1]:
                surface.set_at(p, YELLOW if self.going else WHITE)
        pygame.draw.circle(surface, GREEN, (int(self.start[0]), int(self.start[1])), self.WIDTH[self.tier] // 2 + 2, 2)
        pygame.draw.circle(surface, YELLOW, (int(self.goal[0]), int(self.goal[1])), self.WIDTH[self.tier] // 2 + 2, 2)
        small = font
        surface.blit(small.render("START", False, GREEN), (int(self.start[0]) - 14, int(self.start[1]) + self.WIDTH[self.tier] // 2 + 4))
        surface.blit(small.render("GOAL", False, YELLOW), (int(self.goal[0]) - 26, int(self.goal[1]) + self.WIDTH[self.tier] // 2 + 4))
        for i, p in enumerate(self.trail[::3]):
            surface.set_at((int(p[0]), int(p[1])), (90, 90, 110))
        glove = user_glove()
        if glove:
            big = pygame.transform.scale(glove, (10, 10))
            surface.blit(big, (int(self.mouse[0]) - 5, int(self.mouse[1]) - 5))
        else:
            pygame.draw.circle(surface, RED, self.mouse, 3)
        center_text(surface, font, "move to START" if not self.going else "careful...", 24, GREEN if not self.going else YELLOW)


TASKS = {"quicktime": QuickTime, "simon": Simon, "basket": Basket,
         "balance": Balance, "oddone": OddOneOut, "steady": SteadyHand}
SPRITES = {}


def run_task(name, tier, seconds=60.0, title="", auto=None):
    """Open the task window. Returns True if won. 'auto' is only used by tests."""
    import pygame
    if auto is None:
        pygame.display.init()
        pygame.font.init()
        screen = open_window()
    else:
        screen = auto["screen"]
    pygame.display.set_caption(title or "Pi Battle Royale")
    SPRITES.update({key: sprite for key, sprite in (
        ("simon_off", load_sprite("simon_off", (70, 70))),
        ("simon_on", load_sprite("simon_on", (70, 70))),
        ("ball", load_sprite("ball", (16, 16))),
        ("basket", load_sprite("basket", (19, 13))),
    ) if sprite})
    font = pygame.font.Font(None, 18)
    task = TASKS[name](tier)
    if auto is None and getattr(task, "HIDE_CURSOR", False):
        pygame.mouse.set_visible(False)              # steady hand: the glove is the cursor
    clock = pygame.time.Clock()
    left = float(seconds)
    ready = INTRO_SECONDS                # intro: name, explanation, countdown

    while task.result is None:
        dt = clock.tick(60) / 1000.0 if auto is None else auto["dt"]
        events = pygame.event.get() if auto is None else auto["events"]()
        for event in events:
            if wants_out(event):
                task.result = False
            elif ready <= 0:
                task.event(event)
        if ready > 0:
            ready -= dt
        else:
            task.update(dt)
            left -= dt
            if left <= 0 and task.result is None:
                task.result = False
        if ready > 0:
            draw_intro(screen, task.TITLE, title, task.intro(), f"difficulty {task.tier}  -  {int(seconds)} seconds",
                       ready, GREY, task.CONTROLS)
        else:
            screen.fill(BLACK)
            header = font.render(title or TASK_HELP[name], False, WHITE)
            screen.blit(header, ((W - header.get_width()) // 2, 6))
            task.draw(screen, font)
            bar = int((W - 20) * max(0.0, left) / seconds)
            pygame.draw.rect(screen, RED if left < 5 else GREY, (10, H - 4, bar, 3))
        if auto is None:
            pygame.display.flip()
        elif auto.get("after_frame"):
            auto["after_frame"](task)

    if auto is None:
        screen.fill(BLACK)
        word = "SUCCESS" if task.result else "FAILED"
        text = pygame.font.Font(None, 48).render(word, False, GREEN if task.result else RED)
        screen.blit(text, ((W - text.get_width()) // 2, (H - text.get_height()) // 2))
        pygame.display.flip()
        pygame.time.wait(900)
        pygame.quit()
    return task.result


# =========================
# THE BOMB (pygame window; the layout itself needs no pygame: the referee checks cuts with it)
# =========================
BOMB_SCALE = 2                     # a normal window, 640 x 480: several bombs fit on one screen
BOMB_WIRES = 4
BOMB_STUB = 7                      # only this many pixels at the start of a wire have its own colour
BOMB_STUB_COLORS = [(230, 60, 60), (70, 130, 255), (250, 210, 60), (80, 210, 100)]
BOMB_WIRE_COLOR = (196, 128, 70)   # the rest of every wire: all the same
BOMB_LEFT_X, BOMB_RIGHT_X = 32, 254
BOMB_ROWS = [72, 104, 136, 168]    # where the wires start (left) and end (right)
BOMB_TOP, BOMB_BOTTOM = 46, 202    # the wires stay between these


def _catmull_rom(points, steps=10):
    out = []
    padded = [points[0]] + points + [points[-1]]
    for i in range(1, len(padded) - 2):
        p0, p1, p2, p3 = padded[i - 1], padded[i], padded[i + 1], padded[i + 2]
        for step in range(steps):
            t = step / steps
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[k] + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                    + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3) for k in (0, 1)))
    out.append(points[-1])
    return out


def _add_loop(line, rng):
    """A curl somewhere in the middle of the wire."""
    m = rng.randrange(len(line) * 3 // 10, len(line) * 7 // 10)
    (x0, y0), (x1, y1) = line[m - 1], line[m]
    length = math.hypot(x1 - x0, y1 - y0) or 1.0
    r = rng.uniform(8, 14)
    middle = (BOMB_TOP + BOMB_BOTTOM) / 2
    sides = sorted((-1, 1), key=lambda side: abs(y1 + (x1 - x0) / length * side * r - middle))
    side = sides[0] if abs(y1 - middle) > 40 else rng.choice(sides)     # near the edge: curl inwards
    nx, ny = -(y1 - y0) / length * side, (x1 - x0) / length * side
    cx, cy = x1 + nx * r, y1 + ny * r
    start = math.atan2(y1 - cy, x1 - cx)
    turn = 2 * math.pi * (1 if side > 0 else -1)
    curl = [(cx + r * math.cos(start + turn * i / 18), cy + r * math.sin(start + turn * i / 18)) for i in range(1, 19)]
    return line[:m + 1] + curl + line[m + 1:]


def bomb_layout(seed):
    """The four wires of a bomb, the same for everyone who gets this seed.
    wires[i] runs from starts[i] to ends[goes_to[i]]; 'defuse' is the wire that ends on DEFUSE."""
    rng = random.Random(f"bomb-{seed}")
    colors = BOMB_STUB_COLORS[:]
    rng.shuffle(colors)
    goes_to = list(range(BOMB_WIRES))
    while goes_to == sorted(goes_to):
        rng.shuffle(goes_to)
    labels = ["EXPLODE"] * BOMB_WIRES
    defuse_end = rng.randrange(BOMB_WIRES)
    labels[defuse_end] = "DEFUSE"
    wires = []
    for i in range(BOMB_WIRES):
        y0, y1 = BOMB_ROWS[i], BOMB_ROWS[goes_to[i]]
        points = [(BOMB_LEFT_X, y0), (BOMB_LEFT_X + BOMB_STUB + 2, y0)]
        for k in range(5):
            x = 64 + k * 38 + rng.uniform(-10, 10)
            points.append((x, rng.uniform(BOMB_TOP + 18, BOMB_BOTTOM - 18)))
        points += [(BOMB_RIGHT_X - 10, y1), (BOMB_RIGHT_X, y1)]
        line = _catmull_rom(points)
        for _ in range(rng.choice((1, 1, 2))):
            line = _add_loop(line, rng)
        wires.append([(round(min(BOMB_RIGHT_X, max(BOMB_LEFT_X, x)), 1),
                       round(min(BOMB_BOTTOM, max(BOMB_TOP, y)), 1)) for x, y in line])
    return {"wires": wires, "colors": colors, "goes_to": goes_to, "labels": labels,
            "starts": [(BOMB_LEFT_X, y) for y in BOMB_ROWS], "ends": [(BOMB_RIGHT_X, y) for y in BOMB_ROWS],
            "defuse": goes_to.index(defuse_end), "order": rng.sample(range(BOMB_WIRES), BOMB_WIRES)}


def bomb_defuse_wire(seed):
    return bomb_layout(seed)["defuse"]


def _stub(line):
    """The first BOMB_STUB pixels of a wire (its coloured beginning)."""
    out, walked = [line[0]], 0.0
    for a, b in zip(line, line[1:]):
        walked += math.hypot(b[0] - a[0], b[1] - a[1])
        out.append(b)
        if walked >= BOMB_STUB:
            break
    return out


BOMB_PASS_LEFT_BOX = (6, 208, 150, 28)
BOMB_PASS_RIGHT_BOX = (W - 156, 208, 150, 28)


def bomb_hit(pos):
    """What a click at canvas position pos means: ('cut', wire), ('pass', 'LEFT'/'RIGHT') or None."""
    x, y = pos
    for i, (sx, sy) in enumerate(zip([BOMB_LEFT_X] * BOMB_WIRES, BOMB_ROWS)):
        if sx - 12 <= x <= sx + BOMB_STUB + 3 and abs(y - sy) <= 7:
            return ("cut", i)
    for side, (bx, by, bw, bh) in (("LEFT", BOMB_PASS_LEFT_BOX), ("RIGHT", BOMB_PASS_RIGHT_BOX)):
        if bx <= x < bx + bw and by <= y < by + bh:
            return ("pass", side)
    return None


def draw_bomb(canvas, layout, left, pass_price, message, fonts, tick, names=("-", "-")):
    import pygame
    small, big = fonts
    canvas.fill((22, 20, 26))
    # the bomb and its fuse
    image = art("bomb")
    if image is not None:
        canvas.blit(image, (8, 4))
    else:
        pygame.draw.circle(canvas, (8, 8, 10), (28, 30), 15)
        pygame.draw.circle(canvas, (70, 70, 80), (23, 25), 3)
        pygame.draw.rect(canvas, (60, 60, 70), (33, 12, 7, 6))
        pygame.draw.line(canvas, (170, 150, 110), (38, 12), (46, 6), 2)
        if (tick // 3) % 2 == 0:
            pygame.draw.circle(canvas, (255, 200, 60), (47, 6), 3)
    seconds = max(0, int(math.ceil(left)))
    text = big.render(str(seconds), False, RED if seconds <= 10 and (tick // 5) % 2 == 0 else WHITE)
    canvas.blit(text, (W - text.get_width() - 10, 6))
    # the terminal block on the left, the labels on the right
    pygame.draw.rect(canvas, (55, 55, 64), (12, BOMB_ROWS[0] - 14, 18, BOMB_ROWS[-1] - BOMB_ROWS[0] + 28))
    for y in BOMB_ROWS:
        pygame.draw.rect(canvas, (150, 150, 160), (17, y - 3, 7, 7))
    for (x, y), label in zip(layout["ends"], layout["labels"]):
        pygame.draw.circle(canvas, (150, 150, 160), (int(x), int(y)), 3)
        canvas.blit(small.render(label, False, GREY), (x + 6, y - 5))
    # the wires: all the same colour, only their very beginnings differ
    for i in layout["order"]:
        line = layout["wires"][i]
        pygame.draw.lines(canvas, (10, 10, 12), False, line, 4)
        pygame.draw.lines(canvas, BOMB_WIRE_COLOR, False, line, 2)
    for i in range(BOMB_WIRES):
        pygame.draw.lines(canvas, layout["colors"][i], False, _stub(layout["wires"][i]), 2)
    # passing: an arrow each way, with what it costs
    for side, name, (bx, by, bw, bh) in (("LEFT", names[0], BOMB_PASS_LEFT_BOX), ("RIGHT", names[1], BOMB_PASS_RIGHT_BOX)):
        nobody = name in ("", "-")
        pygame.draw.rect(canvas, (30, 30, 38) if nobody else (70, 66, 92), (bx, by, bw, bh))
        pygame.draw.rect(canvas, GREY, (bx, by, bw, bh), 1)
        who = "nobody" if nobody else (name if len(name) <= 12 else name[:11] + ".")
        label = f"< Pass to {who} ({pass_price})" if side == "LEFT" else f"Pass to {who} ({pass_price}) >"
        image = small.render(label, False, GREY if nobody else WHITE)
        canvas.blit(image, (bx + (bw - image.get_width()) // 2, by + (bh - image.get_height()) // 2 + 1))
    if message:
        center_text(canvas, small, message, 22, YELLOW)


def draw_boom(canvas, fonts, frame):
    import pygame
    rng = random.Random(frame)
    canvas.fill((255, 240, 200) if frame < 3 else (20, 10, 8))
    for _ in range(14):
        color = rng.choice([(255, 140, 30), (255, 210, 60), (200, 40, 20)])
        pygame.draw.circle(canvas, color, (W // 2 + rng.randint(-90, 90), H // 2 + rng.randint(-70, 70)),
                           rng.randint(10, 40) + frame * 2)
    center_text(canvas, fonts[1], "BOOM", H // 2 - 14, WHITE)


def run_bomb(seed, left, pass_price, message="", auto=None, names=("-", "-"), can_cut=True):
    """The bomb window. Returns 'CUT <n>', 'PASS LEFT', 'PASS RIGHT', 'BOOM' (time ran out) or 'CLOSED'.
    'auto' is only used by tests: {"dt", "events" (a function), "canvas"}."""
    import pygame
    layout = bomb_layout(seed)
    if auto is None:
        pygame.display.init()
        pygame.font.init()
        window = pygame.display.set_mode((W * BOMB_SCALE, H * BOMB_SCALE))
        pygame.display.set_caption("BOMB")
        canvas = pygame.Surface((W, H))
    else:
        window, canvas = None, auto["canvas"]
    fonts = (pygame.font.Font(None, 16), pygame.font.Font(None, 40))
    clock = pygame.time.Clock()
    left, tick, result = float(left), 0, None
    while result is None:
        dt = clock.tick(20) / 1000.0 if auto is None else auto["dt"]
        for event in (pygame.event.get() if auto is None else auto["events"]()):
            if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                result = "CLOSED"
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and result is None:
                x, y = event.pos
                hit = bomb_hit((x // BOMB_SCALE, y // BOMB_SCALE) if auto is None else (x, y))
                if hit and hit[0] == "cut" and not can_cut:
                    pass                                # vaccinated: the wires don't come loose
                elif hit and hit[0] == "cut":
                    result = f"CUT {hit[1]}"
                elif hit:
                    result = f"PASS {hit[1]}"
        left -= dt
        if left <= 0 and result is None:
            result = "BOOM"
        draw_bomb(canvas, layout, left, pass_price, message, fonts, tick, names)
        tick += 1
        if window is not None:
            pygame.transform.scale(canvas, window.get_size(), window)
            pygame.display.flip()
    # what the player sees right away (the referee decides for real)
    if result == "BOOM" or (result.startswith("CUT") and int(result.split()[1]) != layout["defuse"]):
        for frame in range(14):
            draw_boom(canvas, fonts, frame)
            if window is not None:
                pygame.transform.scale(canvas, window.get_size(), window)
                pygame.display.flip()
                pygame.time.wait(70)
    elif result.startswith("CUT") and window is not None:
        canvas.fill((10, 30, 14))
        center_text(canvas, fonts[1], "DEFUSED", H // 2 - 14, GREEN)
        pygame.transform.scale(canvas, window.get_size(), window)
        pygame.display.flip()
        pygame.time.wait(1200)
    if window is not None:
        pygame.quit()
    return result


VACCIN_SIZE = (640, 480)          # real pixels (not the games' 320 x 240), so Linus stays recognizable
VACCIN_PHOTO = (24, 72)           # top left of the 264 x 352 picture
VACCIN_BUY_BOX = (380, 330, 200, 56)


def draw_vaccin(canvas, points, fonts, tick):
    import pygame
    small, big = fonts
    canvas.fill((18, 26, 24))
    photo = draw_vaccin.__dict__.get("photo")
    if photo is None:
        try:
            photo = pygame.image.load(os.path.join(ASSETS, "vaccin_linus.png"))
            photo = pygame.transform.scale(photo, (photo.get_width() * 2, photo.get_height() * 2))
        except (pygame.error, FileNotFoundError):
            photo = pygame.Surface((264, 352))
            photo.fill((60, 60, 60))
        draw_vaccin.photo = photo
    px, py = VACCIN_PHOTO
    canvas.blit(photo, (px, py))
    pygame.draw.rect(canvas, (150, 240, 200), (px - 4, py - 4, photo.get_width() + 8, photo.get_height() + 8), 4)
    # LINUS APPROVED, with a crude black outline
    title = "LINUS APPROVED"
    shine = (255, 220, 60) if (tick // 10) % 2 == 0 else (255, 240, 130)
    for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3), (-2, -2), (2, 2), (-2, 2), (2, -2)):
        image = big.render(title, False, (0, 0, 0))
        canvas.blit(image, ((VACCIN_SIZE[0] - image.get_width()) // 2 + dx, 12 + dy))
    image = big.render(title, False, shine)
    canvas.blit(image, ((VACCIN_SIZE[0] - image.get_width()) // 2, 12))
    # the shop on the right
    cx = 480
    def centered(font, text, y, color):
        image = font.render(text, False, color)
        canvas.blit(image, (cx - image.get_width() // 2, y))
    centered(big, "VACCIN", 120, (150, 240, 200))
    centered(small, f"{VACCIN_PRICE}+ points", 210, WHITE)
    centered(small, f"you have {points}", 250, GREY)
    bx, by, bw, bh = VACCIN_BUY_BOX
    pygame.draw.rect(canvas, (40, 120, 80), (bx, by, bw, bh))
    pygame.draw.rect(canvas, (150, 240, 200), (bx, by, bw, bh), 3)
    image = big.render("BUY", False, WHITE)
    canvas.blit(image, (bx + (bw - image.get_width()) // 2, by + (bh - image.get_height()) // 2 + 2))


def run_vaccin(points, auto=None):
    """The vaccin shop window. Returns 'BUY' or 'CLOSED'. 'auto' is only used by tests."""
    import pygame
    if auto is None:
        pygame.display.init()
        pygame.font.init()
        screen = pygame.display.set_mode(VACCIN_SIZE)
        pygame.display.set_caption("VACCIN")
    else:
        screen = auto["canvas"]
    fonts = (pygame.font.Font(None, 36), pygame.font.Font(None, 72))
    clock = pygame.time.Clock()
    result, tick = None, 0
    while result is None:
        if auto is None:
            clock.tick(20)
        for event in (pygame.event.get() if auto is None else auto["events"]()):
            if wants_out(event):
                result = "CLOSED"
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                bx, by, bw, bh = VACCIN_BUY_BOX
                if bx <= event.pos[0] < bx + bw and by <= event.pos[1] < by + bh:
                    result = "BUY"
        draw_vaccin(screen, points, fonts, tick)
        tick += 1
        if auto is None:
            pygame.display.flip()
    if auto is None:
        pygame.quit()
    return result


# =========================
# DUELS (two Pis, real time) - half of all attacks become one
# =========================
# The attacker's Pi is the HOST: it runs the game and sends what it looks
# like 30 times a second. The defender's Pi is the GUEST: it sends its keys
# and draws what the host sends. Both see the same picture.
DUEL_PORT = 5004                # the attacker's client picks a free one of DUEL_PORT ... DUEL_PORT + DUEL_PORTS - 1
DUEL_PORTS = 50                 #   (one per duel it hosts, so several duels can run at once)
DUEL_SCALE = 2                  # duel windows: 640 x 480, a normal window
DUEL_CONNECT_SECONDS = 15       # no opponent by then = the challenge is called off
DUEL_COUNTDOWN = INTRO_SECONDS
FLOOR = 200
HOST_COLOR = (90, 200, 255)
GUEST_COLOR = (255, 150, 70)
KEYS = ("left", "right", "up", "down", "space")


def role_color(role):
    return HOST_COLOR if role == "host" else GUEST_COLOR


class Input:
    """Keys held down right now, and keys pressed since the last frame."""

    def __init__(self, held=(), pressed=()):
        self.held = set(held)
        self.pressed = set(pressed)

    def has(self, key):
        return key in self.held

    def tap(self, key):
        return key in self.pressed


def you_marker(surface, font, x, y):
    image = font.render("YOU", False, WHITE)
    surface.blit(image, (int(x) - image.get_width() // 2, int(y) - 14))


class Pong:
    NAME = "PONG"
    HELP = "UP / DOWN: move. One goal wins."
    INTRO = ["Hit the ball past your opponent.", "One goal wins.", "The ball keeps speeding up!"]
    CONTROLS = [("UP", "paddle up"), ("DOWN", "paddle down")]
    SIDE = {"host": "You are on the LEFT (blue)", "guest": "You are on the RIGHT (orange)"}
    LIMIT = 40
    PAD = 34
    TOP = 18

    def __init__(self, seed, tier):
        self.rng = random.Random(seed)
        self.time = 0.0
        self.winner = None
        self.pad = {"host": H / 2, "guest": H / 2}
        self.bx, self.by = W / 2, H / 2
        angle = self.rng.uniform(-0.45, 0.45)
        direction = self.rng.choice((-1, 1))
        self.vx, self.vy = 85 * direction, 85 * angle

    def step(self, dt, inputs):
        import math
        self.time += dt
        for role in ("host", "guest"):
            move = (inputs[role].has("down") - inputs[role].has("up")) * 170 * dt
            self.pad[role] = min(H - 4 - self.PAD / 2, max(self.TOP + self.PAD / 2, self.pad[role] + move))
        speedup = 1 + 0.2 * dt                      # starts slow, keeps getting faster
        self.vx *= speedup
        self.vy *= speedup
        old_x = self.bx
        self.bx += self.vx * dt
        self.by += self.vy * dt
        if self.by < self.TOP + 3 or self.by > H - 7:
            self.vy = -self.vy
            self.by = min(H - 7, max(self.TOP + 3, self.by))
        for role, face_x, side in (("host", 18, -1), ("guest", W - 18, 1)):
            crossed = (old_x - face_x) * side < 0 <= (self.bx - face_x) * side
            if crossed and abs(self.by - self.pad[role]) <= self.PAD / 2 + 3:
                speed = min(380, math.hypot(self.vx, self.vy) * 1.08)
                offset = (self.by - self.pad[role]) / (self.PAD / 2)     # -1 .. 1: where it hit the paddle
                angle = offset * 0.9
                self.vx = -side * speed * math.cos(angle)
                self.vy = speed * math.sin(angle)
                self.bx = face_x
        if self.bx < 0:
            self.winner = "guest"
        elif self.bx > W:
            self.winner = "host"
        elif self.time > self.LIMIT:
            self.winner = "draw"

    def state(self):
        return {"b": [round(self.bx, 1), round(self.by, 1)], "p": [round(self.pad["host"], 1), round(self.pad["guest"], 1)],
                "t": int(self.LIMIT - self.time)}

    @staticmethod
    def draw(surface, s, role, font):
        import pygame
        pygame.draw.line(surface, DIM, (W // 2, Pong.TOP), (W // 2, H), 1)
        pygame.draw.line(surface, DIM, (0, Pong.TOP - 1), (W, Pong.TOP - 1), 1)
        for index, (who, x) in enumerate((("host", 12), ("guest", W - 18))):
            rect = pygame.Rect(x, int(s["p"][index] - Pong.PAD / 2), 6, Pong.PAD)
            sprite = SPRITES.get("pong_paddle")
            surface.blit(sprite, rect) if sprite else pygame.draw.rect(surface, role_color(who), rect)
            if who == role:
                you_marker(surface, font, x + 3 + (10 if who == "host" else -10), s["p"][index] - Pong.PAD / 2 + 4)
        ball = SPRITES.get("pong_ball")
        if ball:
            surface.blit(ball, ball.get_rect(center=(int(s["b"][0]), int(s["b"][1]))))
        else:
            pygame.draw.rect(surface, WHITE, (int(s["b"][0]) - 3, int(s["b"][1]) - 3, 6, 6))

    @staticmethod
    def bot(s, role):
        pad = s["p"][0 if role == "host" else 1]
        target = s["b"][1]
        return Input(["up"] if target < pad - 5 else ["down"] if target > pad + 5 else [])


class Penalty:
    NAME = "PENALTY"
    HELP = "LEFT / RIGHT: choose. SPACE: lock in."
    INTRO = ["First the keeper picks a spot to cover,", "then the shooter picks where to shoot.",
             "Goal = shooter wins. Saved = keeper wins."]
    CONTROLS = [("LEFT / RIGHT", "choose a spot"), ("SPACE", "lock it in")]
    SIDE = {"host": "You are the SHOOTER", "guest": "You are the KEEPER"}
    CHOOSE = 7.0                 # seconds to choose; too slow = a random choice

    def __init__(self, seed, tier):
        self.rng = random.Random(seed)
        self.zones = max(2, min(5, tier + 1))   # weakest attack: 2 places, strongest: 5
        self.phase = "keep"                     # keeper (guest) chooses, then shooter (host), then reveal
        self.clock = self.CHOOSE
        self.cursor = {"host": 0, "guest": 0}
        self.keep = self.shot = None
        self.winner = None

    def step(self, dt, inputs):
        self.clock -= dt
        if self.phase in ("keep", "shoot"):
            role = "guest" if self.phase == "keep" else "host"
            keys = inputs[role]
            if keys.tap("left"):
                self.cursor[role] = max(0, self.cursor[role] - 1)
            if keys.tap("right"):
                self.cursor[role] = min(self.zones - 1, self.cursor[role] + 1)
            if keys.tap("space") or self.clock <= 0:
                choice = self.cursor[role] if self.clock > 0 else self.rng.randrange(self.zones)
                if self.phase == "keep":
                    self.keep, self.phase = choice, "shoot"
                else:
                    self.shot, self.phase = choice, "reveal"
                self.clock = self.CHOOSE if self.phase == "shoot" else 2.5
        elif self.phase == "reveal" and self.clock <= 0:
            self.winner = "guest" if self.keep == self.shot else "host"

    def state(self):
        s = {"ph": self.phase, "z": self.zones, "c": [self.cursor["host"], self.cursor["guest"]], "t": max(0, int(self.clock + 0.99))}
        if self.phase == "reveal":           # the choices are only sent once both are locked in
            s.update({"k": self.keep, "sh": self.shot, "a": round(1 - self.clock / 2.5, 2)})
        return s

    @staticmethod
    def draw(surface, s, role, font):
        import pygame
        zones = s["z"]
        goal = pygame.Rect(40, 60, W - 80, 90)
        width = goal.width // zones
        pitch, net = art("penalty_bg"), art("penalty_goal")
        if pitch:
            surface.blit(pitch, (0, 0))
        if net:
            surface.blit(net, goal.topleft)
        else:
            pygame.draw.rect(surface, WHITE, goal, 3)
        for index in range(1, zones):
            x = goal.left + index * width
            for y in range(goal.top + 4, goal.bottom, 6):          # dotted: where one spot ends
                pygame.draw.line(surface, YELLOW if net else DIM, (x, y), (x, y + 2), 1)
        shooter = art("penalty_shooter")
        if shooter:
            surface.blit(shooter, (W // 2 - 18, H - 62))
        me = "keeper" if role == "guest" else "shooter"
        choosing = (s["ph"] == "keep" and role == "guest") or (s["ph"] == "shoot" and role == "host")
        if choosing:
            cursor = s["c"][0 if role == "host" else 1]
            pygame.draw.rect(surface, role_color(role), (goal.left + cursor * width + 4, goal.top + 4, width - 8, goal.height - 8), 2)
        keeper, dive, ball_art = art("penalty_keeper"), art("penalty_keeper_dive"), art("penalty_ball")
        if s["ph"] == "reveal":
            progress = s["a"]
            keeper_x = goal.left + s["k"] * width + width // 2
            if keeper and dive:
                # the keeper dives from the middle to the chosen spot
                x = W // 2 + (keeper_x - W // 2) * min(1.0, progress * 1.6)
                if progress < 0.2 or abs(keeper_x - W // 2) < 12:
                    surface.blit(keeper, (int(x) - 10, goal.bottom - 40))
                else:
                    image = dive if keeper_x > W // 2 else pygame.transform.flip(dive, True, False)
                    surface.blit(image, (int(x) - 20, goal.bottom - 40))
            else:
                pygame.draw.rect(surface, GUEST_COLOR, (keeper_x - 10, goal.top + 30, 20, 40))
            target = (goal.left + s["sh"] * width + width // 2, goal.top + 45)
            start = (W // 2, H - 30)
            ball = (start[0] + (target[0] - start[0]) * progress, start[1] + (target[1] - start[1]) * progress)
            if ball_art:
                surface.blit(ball_art, (int(ball[0]) - 5, int(ball[1]) - 5))
            else:
                pygame.draw.circle(surface, WHITE, (int(ball[0]), int(ball[1])), 5)
            if progress >= 0.95:
                center_text(surface, font, "SAVED!" if s["k"] == s["sh"] else "GOAL!", 158, YELLOW)
        else:
            if keeper:
                surface.blit(keeper, (W // 2 - 10, goal.bottom - 40))
            if ball_art:
                surface.blit(ball_art, (W // 2 - 5, H - 35))
            else:
                pygame.draw.circle(surface, WHITE, (W // 2, H - 30), 5)
            center_text(surface, font, f"YOU ({me}): " + (f"choose! {s['t']}s" if choosing else "wait..."), 166,
                        role_color(role))

    @staticmethod
    def bot(s, role):
        choosing = (s["ph"] == "keep" and role == "guest") or (s["ph"] == "shoot" and role == "host")
        if not choosing or s["t"] > 6:
            return Input()
        return Input(pressed=[random.choice(("left", "right", "space", "space"))])


# =========================
# BRAWL - the user's fighter. EVERY MOVE IS IN THE TABLE BELOW: change damage there.
# =========================
BRAWL_HEALTH = 200             # each player's yellow bar (no numbers are ever shown)
GOLDEN_BONUS = 1.25            # Golden Mode: attacks do this much damage (1.25 = a quarter more)
GOLDEN_SECONDS = 20            # how long Golden Mode lasts (once per duel)
BLOCK_LETS_THROUGH = 0.2       # a blocked hit still does this share of its damage
KNOCKDOWN_SECONDS = 0.9        # lying on the floor after a knockdown (can't be hit), then getting up
COMBO_GAP = 0.6                # seconds allowed between the taps of a combo (more = easier long combos)
JUMP_DELAY = 0.15              # UP waits this long before jumping, so combos with UP in them don't jump

# keys:   the arrows tapped just before SPACE. F = towards the opponent, B = away, U = up, D = down.
#         "" = a basic move (see 'basic': "tap", "hold F", "hold D" or "air").
# anim:   the art (assets/Brawler_<anim>.png); "punch:3,4" = frames 3 and 4 of Brawler_punch.png.
# time:   how long the move takes (seconds). hits: when it hits (seconds after the start).
# reach:  from-to distance in front of him that gets hit (negative = behind him).
# damage: how much of the 100 health ONE hit takes.    <-- change these to balance the game
# push:   how far the opponent is shoved. knockdown: the opponent falls over.
# low:    only hits an opponent standing on the floor (jump over it).
# shot:   the move throws something: (sprite, speed, height above the floor, falling speed).
BRAWL_MOVES = {
    "jab":       dict(name="Jab", keys="", basic="tap", anim="punch:0", time=0.28, hits=[0.08], reach=(0, 30), damage=4, push=6),
    "kick":      dict(name="Kick", keys="", basic="hold F", anim="punch:1,2", time=0.45, hits=[0.25], reach=(0, 38), damage=7, push=12),
    "sweep":     dict(name="Low sweep", keys="", basic="hold D", anim="punch:3,4", time=0.5, hits=[0.28], reach=(0, 40), damage=6, push=6, knockdown=True, low=True),
    "jumpkick":  dict(name="Jump kick", keys="", basic="air", anim="punch:5", time=0.45, hits=[0.1, 0.25], reach=(0, 36), damage=8, push=12),
    "fireball":  dict(name="Fireball", keys="DF", anim="fireball", time=0.7, hits=[], damage=9, push=10, shot=("fireball_shot", 150, 27, 0)),
    "flykick":   dict(name="Flying kick", keys="FF", anim="flykick", time=0.6, hits=[0.3, 0.45], reach=(0, 40), damage=11, push=18, dash=170, hop=-120),
    "baseball":  dict(name="Baseball throw", keys="BF", anim="baseball", time=0.6, hits=[], damage=8, push=8, shot=("baseball_ball", 230, 30, 60)),
    "Super Saiyen":    dict(name="SUPER SAIYAN", keys="DDUU", anim="golden", time=1.2, hits=[], damage=0, push=0, golden=True),
    "dance":     dict(name="Weird dance", keys="BFBF", anim="dance", time=1.2, hits=[0.3, 0.6, 0.9], reach=(-24, 28), damage=3, push=8),
    "shrug":     dict(name="Shrug", keys="UD", anim="shrug", time=0.55, hits=[0.3], reach=(-10, 30), damage=2, push=40),
    "hip":       dict(name="Hip attack", keys="BB", anim="hip", time=0.5, hits=[0.35], reach=(0, 28), damage=6, push=16),
    "uppercut":  dict(name="Uppercut", keys="DU", anim="uppercut", time=0.55, hits=[0.3], reach=(0, 30), damage=12, push=10, knockdown=True, hop=-110),
    "headbutt":  dict(name="Headbutt", keys="FD", anim="headbutt", time=0.55, hits=[0.42], reach=(0, 26), damage=9, push=12),
    "noodle":    dict(name="Noodle arms", keys="UU", anim="noodle", time=1.0, hits=[0.2, 0.4, 0.6, 0.8], reach=(0, 38), damage=2, push=4),
    "bellyflop": dict(name="Belly flop", keys="UFD", anim="bellyflop", time=0.9, hits=[0.7], reach=(-24, 44), damage=12, push=10, knockdown=True, low=True, dash=50, hop=-220),
    "sneeze":    dict(name="Sneeze", keys="DB", anim="sneeze", time=0.8, hits=[], damage=5, push=6, shot=("sneeze_cloud", 70, 30, 0)),
    "mulekick":  dict(name="Mule kick (behind!)", keys="BD", anim="mulekick", time=0.6, hits=[0.32], reach=(-36, -2), damage=9, push=16),
    "worm":      dict(name="The worm", keys="DDF", anim="worm", time=1.2, hits=[0.4, 0.8, 1.1], reach=(0, 40), damage=4, push=6, low=True, dash=70),
    "spin":      dict(name="Spinning top", keys="FUBD", anim="spin", time=1.0, hits=[0.2, 0.4, 0.6, 0.8], reach=(-30, 32), damage=4, push=8, dash=40),
    "stomp":     dict(name="Tantrum stomp", keys="DD", anim="stomp", time=0.6, hits=[], damage=6, push=8, shot=("shockwave", 140, 4, 0), low=True),
    "bow":       dict(name="Polite bow", keys="BU", anim="bow", time=0.8, hits=[0.65], reach=(0, 32), damage=10, push=14),
}
for _key, _move in BRAWL_MOVES.items():
    _move.setdefault("knockdown", False); _move.setdefault("low", False); _move.setdefault("reach", (0, 0))
    _move.setdefault("dash", 0); _move.setdefault("hop", 0); _move.setdefault("shot", None)
    _move.setdefault("shot_at", _move["time"] * 0.7)
    _move.setdefault("golden", False)       # golden=True: this move switches on Golden Mode (any name works)
# The art: how many frames each animation has (frames are 64 x 64, feet on the bottom row).
BRAWL_FRAMES = {"idle": 4, "walk": 4, "jump": 1, "block": 1, "hurt": 1, "down": 2, "getup": 1, "ko": 1, "punch": 6,
                "fireball": 4, "flykick": 3, "baseball": 4, "golden": 4, "dance": 6, "shrug": 3, "hip": 3, "uppercut": 3,
                "headbutt": 3, "noodle": 4, "bellyflop": 3, "sneeze": 3, "mulekick": 3, "worm": 4, "spin": 4, "stomp": 3, "bow": 3}
BRAWL_SHOTS = {"fireball_shot": (18, 3), "baseball_ball": (9, 1), "sneeze_cloud": (18, 2), "shockwave": (24, 2)}   # frame width, frames
BRAWL_ANCHOR = 12               # x of his body in the 64 x 64 frame (where he stands)
BRAWL_ANCHORS = {"spin": 32}    # animations where he stands somewhere else in the frame (the headspin's split legs)
BOT_PLANS = {}                  # computer-player key queues (tests only)


def brawl_anim(move_key):
    """'punch:3,4' -> ('punch', [3, 4]); 'dance' -> ('dance', [0..5])."""
    anim = BRAWL_MOVES[move_key]["anim"]
    if ":" in anim:
        name, idx = anim.split(":")
        return name, [int(i) for i in idx.split(",")]
    return anim, list(range(BRAWL_FRAMES[anim]))


class Brawl:
    NAME = "BRAWL"
    HELP = "Too many moves. Good luck."
    LIMIT = 120
    INTRO = ["Empty their yellow bar.  F = towards them, B = away."]
    SIDE = {"host": "You: white headband, red gloves", "guest": "You: blue headband, blue gloves"}
    CONTROLS = "BRAWL_WALL"          # the intro shows the whole wall of moves

    def __init__(self, seed, tier):
        self.time = 0.0
        self.winner = None
        self.p = {"host": self.fighter(100, 1), "guest": self.fighter(220, -1)}
        self.shots = []          # flying things: dict(owner, x, y, vx, vy, fall, sprite, damage, low)
        self.sparks = []         # hit sparks: [x, y, age]

    @staticmethod
    def fighter(x, face):
        return {"x": float(x), "y": float(FLOOR), "vy": 0.0, "face": face, "hp": float(BRAWL_HEALTH),
                "move": None, "mt": 0.0, "done": [], "shot_done": False, "stun": 0.0, "down": 0.0, "getup": 0.0,
                "golden": 0.0, "golden_used": False, "taps": [], "jump_in": None, "block": False, "moving": False,
                "ko": False}

    # ---------- input: taps become combos ----------
    def relative(self, me, key):
        if key == "left":
            return "F" if me["face"] < 0 else "B"
        if key == "right":
            return "F" if me["face"] > 0 else "B"
        return {"up": "U", "down": "D"}.get(key)

    def choose_move(self, me, keys):
        chain, last = "", self.time
        for t, k in reversed(me["taps"]):                     # the taps right before SPACE, close together
            if last - t > COMBO_GAP:
                break
            chain, last = k + chain, t
        best = None
        for key, move in BRAWL_MOVES.items():
            if move["keys"] and chain.endswith(move["keys"]):
                if move["golden"] and me["golden_used"]:
                    continue
                if best is None or len(move["keys"]) > len(BRAWL_MOVES[best]["keys"]):
                    best = key                                # the longest matching combo wins
        if best:
            return best
        if me["y"] < FLOOR - 1:
            return "jumpkick"
        toward = "right" if me["face"] > 0 else "left"
        if keys.has("down"):
            return "sweep"
        if keys.has(toward):
            return "kick"
        return "jab"

    # ---------- the game ----------
    def step(self, dt, inputs):
        self.time += dt
        for role, other in (("host", "guest"), ("guest", "host")):
            self.step_fighter(self.p[role], self.p[other], inputs[role], dt)
        self.step_shots(dt)
        self.sparks = [[x, y, age + dt] for x, y, age in self.sparks if age + dt < 0.25]
        host, guest = self.p["host"], self.p["guest"]
        if abs(host["x"] - guest["x"]) < 14 and abs(host["y"] - guest["y"]) < 30 and not (host["down"] or guest["down"]):
            push = (14 - abs(host["x"] - guest["x"])) / 2      # don't walk through each other
            side = 1 if host["x"] <= guest["x"] else -1
            host["x"] -= push * side
            guest["x"] += push * side
        for f in (host, guest):
            f["x"] = min(W - 10, max(10.0, f["x"]))
            if f["hp"] <= 0 and not f["ko"]:
                f["ko"], f["move"] = True, None
        if host["ko"] and guest["ko"]:
            self.winner = "draw"
        elif host["ko"] or guest["ko"]:
            self.winner = "guest" if host["ko"] else "host"
        elif self.time > self.LIMIT:
            diff = host["hp"] - guest["hp"]
            self.winner = "host" if diff > 0 else "guest" if diff < 0 else "draw"

    def step_fighter(self, me, them, keys, dt):
        for timer in ("stun", "down", "getup", "golden"):
            me[timer] = max(0.0, me[timer] - dt)
        if me["down"] == 0 and me.get("was_down"):
            me["getup"], me["was_down"] = 0.35, False
        me["moving"] = False
        me["block"] = False
        busy = me["ko"] or me["down"] > 0 or me["getup"] > 0 or me["stun"] > 0
        if not busy:
            for key in sorted(keys.pressed - {"space"}):          # direction taps go into the combo memory
                rel = self.relative(me, key)
                me["taps"] = (me["taps"] + [(self.time, rel)])[-8:]
                me["jump_in"] = JUMP_DELAY if rel == "U" else None
            if "space" in keys.pressed and me["move"] is None:
                me["jump_in"] = None
                self.start_move(me, self.choose_move(me, keys))
        if me["move"] is None and not busy:
            me["face"] = 1 if them["x"] >= me["x"] else -1
            on_ground = me["y"] >= FLOOR
            me["block"] = keys.has("down") and on_ground
            if not me["block"]:
                walk = keys.has("right") - keys.has("left")
                me["x"] += walk * 85 * dt
                me["moving"] = bool(walk)
            if me["jump_in"] is not None:
                me["jump_in"] -= dt
                if me["jump_in"] <= 0:
                    me["jump_in"] = None
                    if on_ground:
                        me["vy"] = -260
        elif me["move"]:
            self.step_move(me, them, dt)
        me["vy"] += 700 * dt
        me["y"] = min(FLOOR, me["y"] + me["vy"] * dt)
        if me["y"] >= FLOOR:
            me["vy"] = 0.0

    def start_move(self, me, key):
        move = BRAWL_MOVES[key]
        me.update(move=key, mt=0.0, done=[], shot_done=False, taps=[])
        if move["hop"] and me["y"] >= FLOOR:
            me["vy"] = move["hop"]

    def step_move(self, me, them, dt):
        key = me["move"]
        move = BRAWL_MOVES[key]
        me["mt"] += dt
        if move["dash"] and (not move["hop"] or me["y"] < FLOOR - 1):   # jumping moves only travel in the air
            me["x"] += me["face"] * move["dash"] * dt
        for i, t in enumerate(move["hits"]):
            if me["mt"] >= t and i not in me["done"]:
                me["done"].append(i)
                self.try_hit(me, them, move)
        if move["shot"] and not me["shot_done"] and me["mt"] >= move["shot_at"]:
            me["shot_done"] = True
            sprite, speed, height, fall = move["shot"]
            self.shots.append(dict(owner=me, x=me["x"] + me["face"] * 16, y=me["y"] - height, vx=me["face"] * speed,
                                   vy=-fall * 0.6, fall=fall, sprite=sprite, damage=self.damage(me, move), low=move["low"],
                                   push=move["push"], age=0.0))
        if me["mt"] >= move["time"]:
            if move["golden"]:                       # the Golden Mode move (marked golden=True in the table)
                me["golden"], me["golden_used"] = GOLDEN_SECONDS, True
            me["move"] = None

    def damage(self, me, move):
        return move["damage"] * (GOLDEN_BONUS if me["golden"] > 0 else 1.0)

    def try_hit(self, me, them, move):
        rel = (them["x"] - me["x"]) * me["face"]
        low_miss = move["low"] and them["y"] < FLOOR - 4
        if move["reach"][0] - 6 <= rel <= move["reach"][1] + 6 and abs(them["y"] - me["y"]) < 34 and not low_miss:
            self.land(them, me["x"], self.damage(me, move), move["push"], move["knockdown"], blocked_from=me["face"])

    def land(self, victim, from_x, damage, push, knockdown, blocked_from=None):
        if victim["ko"] or victim["down"] > 0 or victim["getup"] > 0:
            return                                              # lying down / getting up: can't be hit
        away = 1 if victim["x"] >= from_x else -1
        blocked = victim["block"] and blocked_from is not None and victim["face"] == -away
        victim["hp"] = max(0.0, victim["hp"] - damage * (BLOCK_LETS_THROUGH if blocked else 1.0))
        victim["x"] += away * push * (0.3 if blocked else 1.0)
        self.sparks.append([victim["x"] - away * 6, victim["y"] - 26, 0.0])
        if blocked:
            return
        victim["move"], victim["jump_in"] = None, None
        if knockdown:
            victim["down"], victim["was_down"] = KNOCKDOWN_SECONDS, True
        else:
            victim["stun"] = 0.3

    def step_shots(self, dt):
        alive = []
        for s in self.shots:
            s["age"] += dt
            s["x"] += s["vx"] * dt
            s["vy"] += s["fall"] * dt
            s["y"] += s["vy"] * dt
            victim = self.p["guest"] if s["owner"] is self.p["host"] else self.p["host"]
            on_floor = victim["y"] >= FLOOR - 4
            if abs(s["x"] - victim["x"]) < 10 and victim["y"] - 38 < s["y"] < victim["y"] + 2 and (on_floor or not s["low"]):
                self.land(victim, s["x"] - s["vx"], s["damage"], s["push"], False, blocked_from=1)
                continue
            if -20 < s["x"] < W + 20 and s["y"] < FLOOR + 10:
                alive.append(s)
        # two shots that meet cancel each other out
        for a in list(alive):
            for b in list(alive):
                if a is not b and a["owner"] is not b["owner"] and abs(a["x"] - b["x"]) < 10 and abs(a["y"] - b["y"]) < 14:
                    alive = [s for s in alive if s is not a and s is not b]
        self.shots = alive

    # ---------- what both screens draw ----------
    def look(self, f):
        """(animation, frame) for one fighter."""
        if f["ko"]:
            return "ko", 0
        if f["down"] > 0:
            return "down", 0 if KNOCKDOWN_SECONDS - f["down"] < 0.25 else 1
        if f["getup"] > 0:
            return "getup", 0
        if f["move"]:
            name, idx = brawl_anim(f["move"])
            move = BRAWL_MOVES[f["move"]]
            return name, idx[min(len(idx) - 1, int(f["mt"] / move["time"] * len(idx)))]
        if f["stun"] > 0:
            return "hurt", 0
        if f["block"]:
            return "block", 0
        if f["y"] < FLOOR - 1:
            return "jump", 0
        if f["moving"]:
            return "walk", int(self.time * 8) % 4
        return "idle", int(self.time * 6) % 4

    def state(self):
        fighters = []
        for f in (self.p["host"], self.p["guest"]):
            anim, frame = self.look(f)
            fighters.append([round(f["x"], 1), round(f["y"], 1), f["face"], round(f["hp"], 1), anim, frame,
                             int(f["golden"] > 0)])
        shots = [[s["sprite"], round(s["x"], 1), round(s["y"], 1), int(s["age"] * 8), 1 if s["vx"] > 0 else -1]
                 for s in self.shots]
        return {"p": fighters, "s": shots, "k": [[round(x), round(y)] for x, y, _ in self.sparks],
                "t": int(self.LIMIT - self.time)}

    @staticmethod
    def draw(surface, s, role, font):
        import pygame
        pygame.draw.line(surface, GREY, (0, FLOOR + 1), (W, FLOOR + 1), 2)
        Brawl.draw_health(surface, s, role, font)
        for index, who in enumerate(("host", "guest")):
            x, y, face, hp, anim, frame, gold = s["p"][index]
            variant = ("blue_" if who == "guest" else "") + ("gold_" if gold and anim != "golden" else "")
            strip = frames(f"Brawler_{variant}{anim}", 64, face < 0)
            if strip:
                image = strip[min(frame, len(strip) - 1)]
                anchor = BRAWL_ANCHORS.get(anim, BRAWL_ANCHOR)
                anchor = anchor if face > 0 else 63 - anchor
                surface.blit(image, (int(x) - anchor, int(y) - 63))
            else:                                               # no art: the old shapes
                pygame.draw.rect(surface, role_color(who), (int(x) - 7, int(y) - 30, 14, 30))
            if who == role:
                you_marker(surface, font, x, y - 40)
        for sprite, x, y, frame, direction in s.get("s", []):
            width, count = BRAWL_SHOTS[sprite]
            strip = frames(f"Brawler_{sprite}", width, direction < 0)
            if strip:
                image = strip[frame % len(strip)]
                surface.blit(image, (int(x) - image.get_width() // 2, int(y) - image.get_height() // 2))
            else:
                pygame.draw.circle(surface, WHITE, (int(x), int(y)), 4)
        for x, y in s.get("k", []):                             # hit sparks: a crude white star
            for dx, dy in ((5, 0), (-5, 0), (0, 5), (0, -5), (3, 3), (-3, -3), (3, -3), (-3, 3)):
                pygame.draw.line(surface, WHITE, (x, y), (x + dx, y + dy))

    @staticmethod
    def draw_health(surface, s, role, font):
        """Yellow bars like an arcade fighting game: no numbers, red shows what is lost."""
        import pygame
        for index, who in enumerate(("host", "guest")):
            hp, gold = s["p"][index][3], s["p"][index][6]
            bar = pygame.Rect(8 if index == 0 else W - 8 - 136, 22, 136, 9)
            pygame.draw.rect(surface, (150, 20, 20), bar)
            filled = int(bar.width * max(0.0, hp) / BRAWL_HEALTH)
            yellow = pygame.Rect(bar.left if index == 0 else bar.right - filled, bar.top, filled, bar.height)
            pygame.draw.rect(surface, (255, 214, 0), yellow)
            pygame.draw.rect(surface, (255, 240, 150), (yellow.left, yellow.top, yellow.width, 2))
            pygame.draw.rect(surface, GOLD_FRAME if gold else WHITE, bar.inflate(2, 2), 1)
            label = ("YOU" if who == role else "") + ("  SUPER SAIYAN!" if gold else "")
            if label:
                image = font.render(label.strip(), False, (255, 214, 0) if gold else WHITE)
                surface.blit(image, (bar.left if index == 0 else bar.right - image.get_width(), bar.bottom + 3))

    @staticmethod
    def bot(s, role):
        """Computer player (tests only): walks in and fires random moves and combos."""
        me, them = s["p"][0 if role == "host" else 1], s["p"][1 if role == "host" else 0]
        plan = BOT_PLANS.setdefault(role, [])
        if plan:
            step = plan.pop(0)
            return Input(held=step[0], pressed=step[1])
        toward = "right" if me[2] > 0 else "left"
        distance = abs(them[0] - me[0])
        if distance > 36:
            return Input(held=[toward])
        key = random.choice(list(BRAWL_MOVES))
        arrows = {"F": toward, "B": "left" if toward == "right" else "right", "U": "up", "D": "down"}
        for k in BRAWL_MOVES[key]["keys"]:
            plan += [([], [arrows[k]]), ([], []), ([], [])]
        held = [toward] if key == "kick" else ["down"] if key == "sweep" else []
        if key == "jumpkick":
            plan += [([], ["up"])] + [([], [])] * 14
        plan += [(held, ["space"])] + [([], [])] * random.randrange(10, 40)
        return Input()


GOLD_FRAME = (255, 214, 0)


def draw_key_tokens(surface, font, x, y, tokens):
    """Little key caps with pixel arrows (the font has no arrow symbols). Returns the x after them."""
    import pygame
    for token in tokens:
        if token in ("F", "B", "U", "D"):
            cap = pygame.Rect(x, y, 9, 9)
            pygame.draw.rect(surface, WHITE, cap, border_radius=2)
            cx, cy = cap.center
            points = {"F": [(cx - 2, cy - 3), (cx + 2, cy), (cx - 2, cy + 3)], "B": [(cx + 2, cy - 3), (cx - 2, cy), (cx + 2, cy + 3)],
                      "U": [(cx - 3, cy + 2), (cx, cy - 2), (cx + 3, cy + 2)], "D": [(cx - 3, cy - 2), (cx, cy + 2), (cx + 3, cy - 2)]}[token]
            pygame.draw.polygon(surface, BLACK, points)
            x += 10
        else:
            label = font.render(token, False, BLACK)
            cap = pygame.Rect(x, y, label.get_width() + 4, 9)
            pygame.draw.rect(surface, YELLOW if token == "SPACE" else WHITE, cap, border_radius=2)
            surface.blit(label, (x + 2, y + 1))
            x += cap.width + 1
    return x


def brawl_move_list():
    """Every move as (key tokens, name), for the crowded intro screen."""
    rows = []
    for key, move in BRAWL_MOVES.items():
        basic = move.get("basic")
        if basic == "hold F":
            tokens = ["hold", "F", "SPACE"]
        elif basic == "hold D":
            tokens = ["hold", "D", "SPACE"]
        elif basic == "air":
            tokens = ["jump", "SPACE"]
        else:
            tokens = list(move["keys"]) + ["SPACE"]
        rows.append((tokens, move["name"]))
    rows += [(["hold", "D"], "Block"), (["U"], "Jump"), (["F"], "Walk")]
    return rows


def draw_brawl_moves(surface, top):
    """The intro's wall of moves: far too many to remember, on purpose."""
    import pygame
    tiny = draw_brawl_moves.__dict__.setdefault("font", pygame.font.Font(None, 12))
    rows = brawl_move_list()
    rows.insert(len(rows) * 2 // 3, (["vaccin"], VACCIN_COMMAND))     # secret: looks like just another move
    half = (len(rows) + 1) // 2
    for i, (tokens, name) in enumerate(rows):
        col, row = divmod(i, half)
        x, y = 6 + col * 160, top + row * 9
        end = draw_key_tokens(surface, tiny, x, y, tokens)
        surface.blit(tiny.render(name, False, GOLD_FRAME if "SAIYAN" in name else WHITE), (end + 3, y + 1))


class Maze:
    NAME = "MAZEWALKERS"
    HELP = "ARROWS push (ice!). Walls = out."
    INTRO = ["The same maze for both of you, on ice.", "Touch a wall and you are out.",
             "First to the yellow flag wins."]
    CONTROLS = [("ARROWS", "push yourself - you keep sliding!")]
    SIDE = {"host": "You are BLUE", "guest": "You are ORANGE"}
    COLS, ROWS, CELL = 7, 5, 32
    LIMIT = 60
    RADIUS = 3

    def __init__(self, seed, tier):
        self.rng = random.Random(seed)
        self.left = (W - self.COLS * self.CELL) // 2
        self.top = 34
        self.walls = self.build()
        start = self.center(0, 0)
        self.goal = self.center(self.COLS - 1, self.ROWS - 1)
        self.p = {role: {"x": start[0], "y": start[1], "vx": 0.0, "vy": 0.0, "out": False, "home": False}
                  for role in ("host", "guest")}
        self.time = 0.0
        self.winner = None

    def center(self, col, row):
        return (self.left + col * self.CELL + self.CELL / 2, self.top + row * self.CELL + self.CELL / 2)

    def build(self):
        """A random maze (the same on both Pis: same seed). Returns wall rectangles."""
        import pygame
        open_ = set()
        seen, stack = {(0, 0)}, [(0, 0)]
        while stack:
            col, row = stack[-1]
            options = [(col + dc, row + dr) for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1))
                       if 0 <= col + dc < self.COLS and 0 <= row + dr < self.ROWS and (col + dc, row + dr) not in seen]
            if not options:
                stack.pop()
                continue
            nxt = self.rng.choice(options)
            open_.add(frozenset(((col, row), nxt)))
            seen.add(nxt)
            stack.append(nxt)
        self.open = open_
        walls, c, t = [], self.CELL, 2
        x0, y0 = self.left, self.top
        walls.append(pygame.Rect(x0 - t, y0 - t, self.COLS * c + 2 * t, t))
        walls.append(pygame.Rect(x0 - t, y0 + self.ROWS * c, self.COLS * c + 2 * t, t))
        walls.append(pygame.Rect(x0 - t, y0 - t, t, self.ROWS * c + 2 * t))
        walls.append(pygame.Rect(x0 + self.COLS * c, y0 - t, t, self.ROWS * c + 2 * t))
        for col in range(self.COLS):
            for row in range(self.ROWS):
                if col + 1 < self.COLS and frozenset(((col, row), (col + 1, row))) not in open_:
                    walls.append(pygame.Rect(x0 + (col + 1) * c - t // 2, y0 + row * c - t // 2, t, c + t))
                if row + 1 < self.ROWS and frozenset(((col, row), (col, row + 1))) not in open_:
                    walls.append(pygame.Rect(x0 + col * c - t // 2, y0 + (row + 1) * c - t // 2, c + t, t))
        return walls

    def hits_wall(self, x, y):
        r = self.RADIUS
        for wall in self.walls:
            nearest_x = min(max(x, wall.left), wall.right)
            nearest_y = min(max(y, wall.top), wall.bottom)
            if (x - nearest_x) ** 2 + (y - nearest_y) ** 2 < r * r:
                return True
        return False

    def step(self, dt, inputs):
        import math
        self.time += dt
        for role in ("host", "guest"):
            me, keys = self.p[role], inputs[role]
            if me["out"] or me["home"]:
                continue
            me["vx"] += (keys.has("right") - keys.has("left")) * 94 * dt      # ice: you push, you slide
            me["vy"] += (keys.has("down") - keys.has("up")) * 94 * dt
            friction = 1 - 0.25 * dt
            me["vx"] *= friction
            me["vy"] *= friction
            speed = math.hypot(me["vx"], me["vy"])
            if speed > 60:
                me["vx"], me["vy"] = me["vx"] * 60 / speed, me["vy"] * 60 / speed
            me["x"] += me["vx"] * dt
            me["y"] += me["vy"] * dt
            if self.hits_wall(me["x"], me["y"]):
                me["out"] = True
            elif math.hypot(me["x"] - self.goal[0], me["y"] - self.goal[1]) < 8:
                me["home"] = True
        host, guest = self.p["host"], self.p["guest"]
        if host["home"] and guest["home"]:
            self.winner = "draw"
        elif host["home"] or guest["out"] and not host["out"]:
            self.winner = "host"
        elif guest["home"] or host["out"] and not guest["out"]:
            self.winner = "guest"
        elif host["out"] and guest["out"]:
            self.winner = "draw"
        elif self.time > self.LIMIT:
            self.winner = "draw"

    def state(self):
        return {"p": [[round(m["x"], 1), round(m["y"], 1), int(m["out"])] for m in (self.p["host"], self.p["guest"])],
                "t": int(self.LIMIT - self.time)}

    def draw_maze(self, surface):
        import pygame
        for wall in self.walls:
            pygame.draw.rect(surface, GREY, wall)
        pygame.draw.rect(surface, YELLOW, (int(self.goal[0]) - 5, int(self.goal[1]) - 5, 10, 10))

    @staticmethod
    def bot_path(maze):
        """Cells from start to goal (for the test opponent)."""
        from collections import deque
        start, goal = (0, 0), (maze.COLS - 1, maze.ROWS - 1)
        previous, queue = {start: None}, deque([start])
        while queue:
            cell = queue.popleft()
            for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nxt = (cell[0] + dc, cell[1] + dr)
                if nxt not in previous and frozenset((cell, nxt)) in maze.open:
                    previous[nxt] = cell
                    queue.append(nxt)
        path, cell = [], goal
        while cell:
            path.append(cell)
            cell = previous[cell]
        return path[::-1]


MAZE_CACHE = {}


def maze_for(seed):
    """Both sides build the same maze from the seed (only the positions travel over the network)."""
    if seed not in MAZE_CACHE:
        MAZE_CACHE[seed] = Maze(seed, 1)
    return MAZE_CACHE[seed]


def draw_maze_duel(surface, s, role, font, seed):
    import pygame
    maze = maze_for(seed)
    maze.draw_maze(surface)
    for index, who in enumerate(("host", "guest")):
        x, y, out = s["p"][index]
        color = DIM if out else role_color(who)
        pygame.draw.circle(surface, color, (int(x), int(y)), Maze.RADIUS + (1 if who == role else 0))
        if who == role:
            you_marker(surface, font, x, y - 2)


def maze_bot(s, role, seed):
    maze = maze_for(seed)
    me = s["p"][0 if role == "host" else 1]
    if not hasattr(maze, "path"):
        maze.path = Maze.bot_path(maze)
        maze.velocity = {}
    # find the path cell we're in, aim for the next one, slowly
    col = int((me[0] - maze.left) // maze.CELL)
    row = int((me[1] - maze.top) // maze.CELL)
    try:
        index = maze.path.index((col, row))
    except ValueError:
        index = 0
    target = maze.center(*maze.path[min(index + 1, len(maze.path) - 1)])
    last = maze.velocity.get(role, (me[0], me[1]))
    vx, vy = (me[0] - last[0]) * 30, (me[1] - last[1]) * 30          # about 30 updates a second
    maze.velocity[role] = (me[0], me[1])
    held = []
    for axis, position, speed, minus, plus in ((0, me[0], vx, "left", "right"), (1, me[1], vy, "up", "down")):
        wanted = max(-22, min(22, (target[axis] - position) * 1.5))
        if wanted - speed > 4:
            held.append(plus)
        elif wanted - speed < -4:
            held.append(minus)
    return Input(held)


class Hidnogg:
    NAME = "HIDNOGG"
    HELP = "SPACE stab, UP jump. Kill, then run!"
    INTRO = ["One stab kills. Then run to your side!", "Only whoever killed last may move on.",
             "Get through 2 more screens to win."]
    CONTROLS = [("LEFT / RIGHT", "run"), ("UP", "jump"), ("SPACE", "stab")]
    SIDE = {"host": "You are BLUE and run RIGHT >>>", "guest": "<<< You are ORANGE and run LEFT"}
    SCREENS = 5
    LIMIT = 90
    GOAL = {"host": 1, "guest": -1}       # host runs right, guest runs left

    def __init__(self, seed, tier):
        self.screen = self.SCREENS // 2
        self.way = None                  # who has the right of way (made the last kill)
        self.p = {"host": self.player(110, 1), "guest": self.player(210, -1)}
        self.time = 0.0
        self.winner = None

    @staticmethod
    def player(x, face):
        return {"x": float(x), "y": float(FLOOR), "vy": 0.0, "face": face, "alive": True, "respawn": 0.0,
                "atk": 0.0, "cd": 0.0, "moving": False}

    def spawn_point(self, role):
        """Respawn ahead of whoever has the way, blocking them."""
        if self.way is None:
            return (110, 1) if role == "host" else (210, -1)
        if self.GOAL[self.way] > 0:
            return (290, -1)
        return (30, 1)

    def sword(self, me):
        return (me["x"] + (7 if me["face"] > 0 else -25), me["y"] - 16, 18, 3)

    def step(self, dt, inputs):
        self.time += dt
        exits = None
        for role in ("host", "guest"):
            me, keys = self.p[role], inputs[role]
            if not me["alive"]:
                me["respawn"] -= dt
                if me["respawn"] <= 0:
                    x, face = self.spawn_point(role)
                    me.update({"x": float(x), "y": float(FLOOR), "vy": 0.0, "face": face, "alive": True, "atk": 0.0})
                continue
            me["cd"] = max(0.0, me["cd"] - dt)
            me["atk"] = max(0.0, me["atk"] - dt)
            move = keys.has("right") - keys.has("left")
            me["moving"] = bool(move)
            if move:
                me["face"] = move
            me["x"] += move * 95 * dt
            if keys.tap("up") and me["y"] >= FLOOR:
                me["vy"] = -260
            if keys.tap("space") and me["cd"] <= 0:
                me["atk"], me["cd"] = 0.2, 0.45
            me["vy"] += 700 * dt
            me["y"] = min(FLOOR, me["y"] + me["vy"] * dt)
            if me["y"] >= FLOOR:
                me["vy"] = 0.0
            # screen edges: only the player with the way may leave, and only towards their side
            goal = self.GOAL[role]
            if me["x"] > W - 6:
                if self.way == role and goal > 0:
                    exits = role
                else:
                    me["x"] = W - 6
            if me["x"] < 6:
                if self.way == role and goal < 0:
                    exits = role
                else:
                    me["x"] = 6.0
        self.fight()
        if exits:
            self.next_screen(exits)
        if self.winner is None and self.time > self.LIMIT:
            middle = self.SCREENS // 2
            self.winner = "host" if self.screen > middle else "guest" if self.screen < middle else "draw"

    def fight(self):
        import pygame
        host, guest = self.p["host"], self.p["guest"]
        if not (host["alive"] and guest["alive"]):
            return
        def body(p):
            return pygame.Rect(int(p["x"]) - 5, int(p["y"]) - 24, 10, 24)
        host_sword = pygame.Rect(self.sword(host)) if host["atk"] > 0 else None
        guest_sword = pygame.Rect(self.sword(guest)) if guest["atk"] > 0 else None
        if host_sword and guest_sword and host_sword.colliderect(guest_sword):
            for p in (host, guest):                        # swords clash: nobody dies, both bounce back
                p["x"] -= p["face"] * 20
                p["atk"] = 0.0
            return
        host_hits = host_sword is not None and host_sword.colliderect(body(guest))
        guest_hits = guest_sword is not None and guest_sword.colliderect(body(host))
        if host_hits and guest_hits:
            for p in (host, guest):
                p["x"] -= p["face"] * 20
            return
        for attacker, victim, hits in (("host", guest, host_hits), ("guest", host, guest_hits)):
            if hits:
                victim["alive"] = False
                victim["respawn"] = 2.5
                self.way = attacker

    def next_screen(self, role):
        self.screen += self.GOAL[role]
        if not 0 <= self.screen < self.SCREENS:
            self.winner = role
            self.screen = max(0, min(self.SCREENS - 1, self.screen))
            return
        me = self.p[role]
        me["x"] = 10.0 if self.GOAL[role] > 0 else W - 10.0
        other = self.p["guest" if role == "host" else "host"]
        if other["alive"]:                                 # the opponent appears ahead again
            x, face = self.spawn_point("guest" if role == "host" else "host")
            other.update({"x": float(x), "y": float(FLOOR), "face": face})

    def state(self):
        return {"sc": self.screen, "w": self.way,
                "p": [[round(p["x"], 1), round(p["y"], 1), p["face"], int(p["alive"]), int(p["atk"] > 0),
                       int(p["moving"]), 0 if p["alive"] else round(2.5 - p["respawn"], 2)]
                      for p in (self.p["host"], self.p["guest"])], "t": int(self.LIMIT - self.time)}

    @staticmethod
    def draw(surface, s, role, font):
        import pygame
        background = art(f"hidnogg_screen{s['sc']}")
        if background:
            surface.blit(background, (0, 0))
        else:
            shade = 16 + s["sc"] * 6
            surface.fill((shade, shade, shade + 8), (0, 18, W, FLOOR - 18))
            pygame.draw.line(surface, GREY, (0, FLOOR + 1), (W, FLOOR + 1), 2)
        for index in range(Hidnogg.SCREENS):                 # where are we: 5 boxes
            box = pygame.Rect(W // 2 - 50 + index * 20, FLOOR + 14, 16, 8)
            if index == 0:
                pygame.draw.rect(surface, GUEST_COLOR, box.move(-20, 0), 1)
            if index == Hidnogg.SCREENS - 1:
                pygame.draw.rect(surface, HOST_COLOR, box.move(20, 0), 1)
            pygame.draw.rect(surface, WHITE if index == s["sc"] else DIM, box)
        if s["w"]:
            arrow = "GO >>>" if s["w"] == "host" else "<<< GO"
            center_text(surface, font, arrow, FLOOR + 24, role_color(s["w"]))
        clock = pygame.time.get_ticks() / 1000.0
        for index, who in enumerate(("host", "guest")):
            x, y, face, alive, attacking, moving, dead_for = s["p"][index]
            if frames(f"hidnogg_{who}_idle", 48):
                Hidnogg.draw_fencer(surface, who, x, y, face, alive, attacking, moving, dead_for, clock)
            elif alive:
                body = pygame.Rect(int(x) - 5, int(y) - 24, 10, 24)
                pygame.draw.rect(surface, role_color(who), body)
                tip = 25 if attacking else 12
                pygame.draw.line(surface, WHITE, (int(x) + face * 4, int(y) - 15), (int(x) + face * tip, int(y) - 15), 2)
            if who == role and alive:
                you_marker(surface, font, x, y - 28)

    @staticmethod
    def draw_fencer(surface, who, x, y, face, alive, attacking, moving, dead_for, clock):
        """Pick the animation and frame; the feet stand on (x, y) like the game's hitbox."""
        flipped = face < 0
        if not alive:
            if dead_for > 1.2:                       # gone until they respawn
                return
            strip = frames(f"hidnogg_{who}_die", 48, flipped)
            frame = strip[0 if dead_for < 0.2 else 1 if dead_for < 0.4 else 2]
        elif attacking:
            frame = frames(f"hidnogg_{who}_stab", 48, flipped)[1]
        elif y < FLOOR - 1:
            frame = frames(f"hidnogg_{who}_jump", 48, flipped)[0]
        elif moving:
            strip = frames(f"hidnogg_{who}_run", 48, flipped)
            frame = strip[int(clock * 10) % len(strip)]
        else:
            strip = frames(f"hidnogg_{who}_idle", 48, flipped)
            frame = strip[int(clock * 2.5) % len(strip)]
        surface.blit(frame, (int(x) - 24, int(y) - 31))

    @staticmethod
    def bot(s, role):
        me, them = s["p"][0 if role == "host" else 1], s["p"][1 if role == "host" else 0]
        goal = Hidnogg.GOAL[role]
        held, pressed = [], []
        if them[3]:
            direction = 1 if them[0] > me[0] else -1     # (state: x, y, face, alive, attacking, moving, dead for)
            if abs(them[0] - me[0]) < 26 and direction == me[2]:
                pressed.append("space")
            elif s["w"] == role and random.random() < 0.5:
                held.append("right" if goal > 0 else "left")
            else:
                held.append("right" if direction > 0 else "left")
        else:
            held.append("right" if goal > 0 else "left")
        if random.random() < 0.01:
            pressed.append("up")
        return Input(held, pressed)


DUELS = {"hidnogg": Hidnogg, "pong": Pong, "penalty": Penalty, "brawl": Brawl, "maze": Maze}


def pick_duel():
    return random.choice(list(DUELS))


class Link:
    """One JSON message per line over TCP, never blocking the game loop."""

    def __init__(self, sock):
        import socket
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setblocking(False)
        self.sock = sock
        self.buffer = b""
        self.outgoing = b""
        self.closed = False

    def send(self, message):
        import json
        self.outgoing += (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        self.flush()

    def flush(self):
        """Send what the network takes now; keep the rest for later (never half a message lost)."""
        while self.outgoing and not self.closed:
            try:
                sent = self.sock.send(self.outgoing)
            except BlockingIOError:
                return
            except OSError:
                self.closed = True
                return
            self.outgoing = self.outgoing[sent:]

    def receive(self):
        import json
        self.flush()
        while True:
            try:
                data = self.sock.recv(65536)
            except BlockingIOError:
                break
            except OSError:
                self.closed = True
                break
            if not data:
                self.closed = True
                break
            self.buffer += data
        messages = []
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            try:
                messages.append(json.loads(line))
            except ValueError:
                pass
        return messages

    def close(self):
        """Make sure everything still waiting (like the final result) is sent, then hang up."""
        import socket
        try:
            if self.outgoing and not self.closed:
                self.sock.setblocking(True)
                self.sock.settimeout(2)
                self.sock.sendall(self.outgoing)
                self.outgoing = b""
            self.sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def read_keys(events):
    """(held, pressed) for the five duel keys."""
    import pygame
    names = {pygame.K_LEFT: "left", pygame.K_RIGHT: "right", pygame.K_UP: "up", pygame.K_DOWN: "down",
             pygame.K_SPACE: "space"}
    state = pygame.key.get_pressed()
    held = [name for key, name in names.items() if state[key]]
    pressed = [names[e.key] for e in events if e.type == pygame.KEYDOWN and e.key in names]
    return held, pressed


def duel_window():
    """A normal window, DUEL_SCALE times the 320 x 240 picture, enlarged by the graphics chip.
    SCALED on its own would pick the biggest size that fits the screen; we set the size after."""
    import pygame
    screen = pygame.display.set_mode((W, H), pygame.SCALED)
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from pygame._sdl2.video import Window
            # Keep this object for as long as the window lives: in pygame 2.6 (on the Pis),
            # throwing it away destroys the window and the next event crashes (segfault).
            duel_window.sdl_window = Window.from_display_module()
            duel_window.sdl_window.size = (W * DUEL_SCALE, H * DUEL_SCALE)
    except Exception:
        pass                         # older pygame: keep the size SCALED chose
    return screen


def run_duel(game, role, peer_ip, tier, seed, label, opponent, bot=False, fast=False, port=None):
    """Play one duel. Returns 'WIN', 'LOSE', 'DRAW' or 'CANCEL' (opponent never showed up).
    bot / fast are for testing: the computer plays, as fast as possible."""
    import socket
    import time
    import pygame
    port = port or DUEL_PORT
    cls = DUELS[game]
    pygame.display.init()
    pygame.font.init()
    # a normal window (not fullscreen): it can be dragged, several duels fit next to each other,
    # and the client stays usable. Drawn at 320 x 240; the GRAPHICS CHIP enlarges it (SCALED),
    # like in fullscreen, so the Pi's processor doesn't have to.
    screen = duel_window()
    pygame.display.set_caption(f"DUEL: {cls.NAME} vs {opponent}")

    def present():
        pygame.display.flip()
    SPRITES.update({key: sprite for key, sprite in (
        ("pong_paddle", load_sprite("pong_paddle", (6, Pong.PAD))),
        ("pong_ball", load_sprite("pong_ball", (6, 6))),
        ("hidnogg_host", load_sprite("hidnogg_host", (10, 24))),
        ("hidnogg_guest", load_sprite("hidnogg_guest", (10, 24))),
    ) if sprite})
    font = pygame.font.Font(None, 18)
    big = pygame.font.Font(None, 40)
    clock = pygame.time.Clock()

    def frame(lines, color=WHITE):
        screen.fill(BLACK)
        for number, line in enumerate(lines):
            center_text(screen, font, line, 70 + number * 20, color if number == 0 else WHITE)
        present()

    # ---- connect
    link, server, deadline = None, None, time.time() + DUEL_CONNECT_SECONDS
    if role == "host":
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", port))
        server.listen(2)
        server.setblocking(False)
    while link is None and time.time() < deadline:
        for event in pygame.event.get():
            if wants_out(event):
                deadline = 0
        frame([f"DUEL: {cls.NAME}", f"against {opponent}", f"the loser gets {label}", "", "waiting for the opponent..."],
              YELLOW)
        if role == "host":
            try:
                sock, address = server.accept()
                if address[0] == peer_ip or peer_ip == "*":
                    link = Link(sock)
                else:
                    sock.close()
            except BlockingIOError:
                time.sleep(0.05)
        else:
            try:
                link = Link(socket.create_connection((peer_ip, port), timeout=0.5))
            except OSError:
                time.sleep(0.3)
    if server:
        server.close()
    if link is None:
        pygame.quit()
        return "CANCEL"

    # ---- play
    game_state = cls(seed, tier) if role == "host" else None
    shown, countdown, result, frames = None, DUEL_COUNTDOWN, None, 0
    guest_held, guest_pressed = set(), set()
    while result is None:
        dt = 1 / 60 if fast else min(0.05, clock.tick(60) / 1000.0)
        if fast:
            clock.tick(400)                         # tests: about 6x real speed
        events = pygame.event.get()
        if any(wants_out(event) for event in events):
            result = "LOSE"                        # closing the window = giving up
            break
        if bot:
            keys = Input()
            if shown and countdown <= 0:
                keys = maze_bot(shown, role, seed) if cls is Maze else cls.bot(shown, role)
            held, pressed = keys.held, keys.pressed
        else:
            held, pressed = read_keys(events)
        messages = link.receive()
        if role == "host":
            for message in messages:
                if "h" in message:
                    guest_held = set(message["h"]) & set(KEYS)
                    guest_pressed |= set(message.get("p", [])) & set(KEYS)
            if countdown > 0:
                countdown -= dt
            else:
                game_state.step(dt, {"host": Input(held, pressed), "guest": Input(guest_held, guest_pressed)})
                guest_pressed = set()
            shown = game_state.state()
            frames += 1
            if game_state.winner:
                link.send({"s": shown, "end": game_state.winner})
                winner = game_state.winner
                result = "DRAW" if winner == "draw" else "WIN" if winner == role else "LOSE"
            else:
                link.send({"s": shown, "cd": round(countdown, 2)})     # every frame: smooth on the other Pi
            if link.closed and result is None:
                result = "WIN"                     # the opponent left
        else:
            link.send({"h": sorted(held), "p": sorted(pressed)})
            for message in messages:
                if "s" in message:
                    shown = message["s"]
                    countdown = message.get("cd", 0)
                if "end" in message:
                    winner = message["end"]
                    result = "DRAW" if winner == "draw" else "WIN" if winner == role else "LOSE"
            if link.closed and result is None:
                result = "WIN"
        # ---- draw
        screen.fill(BLACK)
        if countdown > 0:
            draw_intro(screen, cls.NAME, f"vs {opponent}  -  the loser gets {label}", cls.INTRO, cls.SIDE[role],
                       countdown, role_color(role), cls.CONTROLS)
        elif shown:
            if cls is Maze:
                draw_maze_duel(screen, shown, role, font, seed)
            else:
                cls.draw(screen, shown, role, font)
            center_text(screen, font, f"{cls.NAME}   vs {opponent}   {shown.get('t', '')}", 4, role_color(role))
        if not fast:
            present()
    link.close()
    if not fast:
        screen.fill(BLACK)
        center_text(screen, big, {"WIN": "YOU WIN", "LOSE": "YOU LOSE", "DRAW": "DRAW"}[result], 80,
                    {"WIN": GREEN, "LOSE": RED, "DRAW": YELLOW}[result])
        center_text(screen, font, {"WIN": f"{opponent} gets {label}", "LOSE": f"you get {label}",
                                   "DRAW": "nobody gets hit"}[result], 130)
        present()
        pygame.time.wait(2000)
    pygame.quit()
    return result


# =========================
# VIRUS OVERLAY (Tk) - started by the agent while a player is infected
# =========================
COLS, ROWS = 8, 6
RAISE_EVERY_MS = 2000   # keep the black blocks above newly opened windows


def run_overlay(demo=False):
    """Reads '<seed> <level>' lines from stdin. As the level rises from 0 to 1,
    more blocks of the screen turn black, in a random order fixed by the seed.
    When stdin closes (the agent stopped or crashed) the overlay quits."""
    import queue
    import threading
    import tkinter as tk

    def screen_size():
        # Tk remembers the size from when it started; ask through a new
        # connection, because the screen may have been turned since.
        try:
            probe = tk.Tk()
            probe.withdraw()
            size = (probe.winfo_screenwidth(), probe.winfo_screenheight())
            probe.destroy()
            return size
        except tk.TclError:
            return None

    root = tk.Tk()
    root.withdraw()
    state = {"size": (root.winfo_screenwidth(), root.winfo_screenheight()),
             "seed": None, "order": [], "blocks": []}
    inbox = queue.Queue()

    def geometry(index):
        width, height = state["size"]
        col, row = index % COLS, index // COLS
        x0, x1 = col * width // COLS, (col + 1) * width // COLS
        y0, y1 = row * height // ROWS, (row + 1) * height // ROWS
        return f"{x1 - x0}x{y1 - y0}+{x0}+{y0}"

    def make_block(index):
        block = tk.Toplevel(root)
        block.overrideredirect(True)
        block.configure(bg="black", cursor="none")
        block.geometry(geometry(index))
        try:
            block.attributes("-topmost", True)
        except tk.TclError:
            pass
        return block

    def show(seed, level):
        blocks = state["blocks"]
        if seed != state["seed"]:
            for block in blocks:
                block.destroy()
            blocks.clear()
            state["seed"] = seed
            state["order"] = list(range(COLS * ROWS))
            random.Random(seed).shuffle(state["order"])
        wanted = COLS * ROWS if level >= 1.0 else int(level * COLS * ROWS)
        while len(blocks) < wanted:
            blocks.append(make_block(state["order"][len(blocks)]))
        while len(blocks) > wanted:
            blocks.pop().destroy()

    def poll():
        try:
            while True:
                message = inbox.get_nowait()
                if message is None:
                    root.destroy()
                    return
                show(*message)
        except queue.Empty:
            pass
        root.after(100, poll)

    def keep_on_top():
        size = screen_size()
        if size and size != state["size"]:
            state["size"] = size
            for number, block in enumerate(state["blocks"]):
                block.geometry(geometry(state["order"][number]))
        for block in state["blocks"]:
            block.lift()
        root.after(RAISE_EVERY_MS, keep_on_top)

    def read_stdin():
        for line in sys.stdin:
            parts = line.split()
            if len(parts) == 2:
                try:
                    inbox.put((parts[0], max(0.0, min(1.0, float(parts[1])))))
                except ValueError:
                    pass
        inbox.put(None)

    def demo_feed():
        import time
        for step in range(COLS * ROWS + 1):
            inbox.put(("demo", step / (COLS * ROWS)))
            time.sleep(0.5)
        time.sleep(2)
        inbox.put(None)

    threading.Thread(target=demo_feed if demo else read_stdin, daemon=True).start()
    root.after(100, poll)
    root.after(RAISE_EVERY_MS, keep_on_top)
    root.mainloop()


def main():
    args = sys.argv[1:]
    if args[:1] == ["overlay"]:
        run_overlay(demo="--demo" in args)
        return
    if len(args) >= 2 and args[0] == "task" and args[1] in TASKS:
        tier = int(args[2]) if len(args) > 2 and args[2].isdigit() else 1
        seconds = float(args[3]) if len(args) > 3 else 60.0
        title = " ".join(args[4:])
        try:
            won = run_task(args[1], tier, seconds, title)
        except ImportError:
            print("NO_PYGAME")
            sys.exit(2)
        print("WIN" if won else "LOSE", flush=True)
        sys.exit(0 if won else 1)
    if len(args) >= 4 and args[0] == "bomb":
        # bomb <seed> <seconds left> <pass price> [<left name> <right name> [cut|nocut] [message...]]
        names = (args[4], args[5]) if len(args) >= 6 else ("-", "-")
        rest = args[6:]
        can_cut = True
        if rest[:1] in (["cut"], ["nocut"]):
            can_cut, rest = rest[0] == "cut", rest[1:]
        try:
            result = run_bomb(args[1], float(args[2]), int(args[3]), " ".join(rest), names=names, can_cut=can_cut)
        except ImportError:
            print("NO_PYGAME")
            sys.exit(2)
        print(result, flush=True)
        sys.exit(0)
    if len(args) >= 2 and args[0] == "vaccin":
        try:
            result = run_vaccin(int(args[1]) if args[1].lstrip("-").isdigit() else 0)
        except ImportError:
            print("NO_PYGAME")
            sys.exit(2)
        print(result, flush=True)
        sys.exit(0)
    if len(args) >= 8 and args[0] == "duel" and args[1] in DUELS and args[2] in ("host", "guest"):
        # duel <game> host|guest <peer ip> <difficulty> <seed> <attack label> <opponent name> [--bot] [--fast] [--port N]
        extra = args[8:]
        port = int(extra[extra.index("--port") + 1]) if "--port" in extra else None
        try:
            result = run_duel(args[1], args[2], args[3], int(args[4]), int(args[5]), args[6], args[7],
                              bot="--bot" in extra, fast="--fast" in extra, port=port)
        except ImportError:
            print("NO_PYGAME")
            sys.exit(2)
        print(result, flush=True)
        sys.exit({"WIN": 0, "LOSE": 1, "DRAW": 3, "CANCEL": 4}[result])
    print(__doc__)


if __name__ == "__main__":
    main()
