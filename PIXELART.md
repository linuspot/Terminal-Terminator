# Pixel art list

All the images the games can use. Save them as PNG files in an `assets` folder next to `battle_games.py` (on every Pi), with exactly these file names. Anything missing is drawn with simple shapes, so you can add them one at a time.

## How to draw

- **Draw at exactly the size in the list.** The whole game is a 320 × 240 pixel canvas, blown up to fill the screen with sharp pixels. One pixel you draw = one pixel of the game.
- **Transparent background** (PNG with alpha) for everything except backgrounds.
- **Characters face right.** The game mirrors them when they face left.
- **Animations go in one strip**, frames side by side from left to right, all the same size. A 4-frame walk of 32 × 40 frames is one 128 × 40 image.
- **Feet at the bottom middle** of every character frame. That's the point the game stands on the floor.
- **Two players:** blue = the challenger, orange = the challenged player. Draw two versions (`_host` = blue, `_guest` = orange), or draw one and I can tint it.

**Status** says whether the game already uses the file:
- **done:** drawn, in `assets`, and used by the game. Paint over it in any pixel editor if you want: same name and size, and it shows up.
- **works now:** not drawn yet. Drop it in and it shows up.
- **needs code:** I wire it up once you've drawn it. The sizes are fixed already, so you can start.

**Current state (December 2026):**
- **Penalty and Hidnogg:** have their art (all their files below are done).
- **Brawl:** your own fighter (from your `Brawler_punch.png`), with every move, in four versions (see below).
- **Pong and Mazewalkers:** keep their simple shapes on purpose. Their files are listed in case you ever want to draw them yourself.

## Everywhere

| File | Size | What | Status |
|---|---|---|---|
| `intro_bg.png` | 320 × 240 | Background of the intro screen (name, explanation, controls, countdown). Keep it dark: white text goes on top | needs code |
| `task_bg.png` | 320 × 240 | Background behind the three tasks | needs code |
| `result_win.png` | 200 × 48 | Shown when you win a task or duel (replaces "SUCCESS" / "YOU WIN") | needs code |
| `result_lose.png` | 200 × 48 | Shown when you lose ("FAILED" / "YOU LOSE") | needs code |
| `result_draw.png` | 200 × 48 | Shown on a draw in a duel | needs code |

## Tasks

### Quicktime

| File | Size | What | Status |
|---|---|---|---|
| `qt_ring.png` | 150 × 150 | The circle the needle goes round. Centre of the image = centre of the circle. The yellow zone and the red needle are drawn on top by the game | needs code |

### Simon says

| File | Size | What | Status |
|---|---|---|---|
| `simon_off.png` | 70 × 70 | A dark square | works now |
| `simon_on.png` | 70 × 70 | The same square, lit up | works now |
| `simon_on_1.png` … `simon_on_4.png` | 70 × 70 | Optional: a different lit look for each of the 4 squares (top left, top right, bottom left, bottom right) | needs code |

### Basket

| File | Size | What | Status |
|---|---|---|---|
| `ball.png` | 16 × 16 | A falling ball | works now |
| `basket.png` | 19 × 13 | The basket | works now |
| `basket_bg.png` | 115 × 184 | The play field: 5 lanes × 8 rows of 23 × 23 pixels | needs code |

## Duels

### Pong

| File | Size | What | Status |
|---|---|---|---|
| `pong_paddle.png` | 6 × 34 | A paddle | works now |
| `pong_ball.png` | 6 × 6 | The ball | works now |
| `pong_bg.png` | 320 × 222 | The field (everything below the title line) | needs code |

### Penalty

| File | Size | What | Status |
|---|---|---|---|
| `penalty_bg.png` | 320 × 240 | The pitch | done |
| `penalty_goal.png` | 240 × 90 | The goal frame. The game draws the 2, 3 or 4 spots on top | done |
| `penalty_keeper.png` | 20 × 40 | The keeper, standing | done |
| `penalty_keeper_dive.png` | 40 × 24 | The keeper diving to the right (mirrored for left) | done |
| `penalty_shooter.png` | 20 × 30 | The shooter, at the bottom | done |
| `penalty_ball.png` | 10 × 10 | The ball | done |

### Brawl (your fighter)

Frames are **64 × 64**, like your `Brawler_punch.png`, feet on the bottom row. He stands at x = 12 in the frame (the game puts that point on the floor where he is).

Every animation exists in four versions, made from the same art; only these pixels differ:

| Files | Who |
|---|---|
| `Brawler_<move>.png` | player 1 (white headband, red gloves) |
| `Brawler_gold_<move>.png` | player 1 in Super Saiyan (only the hair is gold) |
| `Brawler_blue_<move>.png` | player 2 (blue headband, blue gloves; trousers stay white) |
| `Brawler_blue_gold_<move>.png` | player 2 in Super Saiyan |

| Move | Frames | | Move | Frames |
|---|---|---|---|---|
| `punch` (yours: punch, kick ×2, sweep ×2, jump kick) | 6 | | `idle` (the shuffle) | 4 |
| `walk` | 4 | | `jump`, `block`, `hurt`, `getup`, `ko` | 1 each |
| `down` (falling, lying) | 2 | | `fireball`, `baseball`, `golden`, `noodle`, `worm`, `spin` | 4 each |
| `dance` | 6 | | `flykick`, `shrug`, `hip`, `uppercut`, `headbutt`, `bellyflop`, `sneeze`, `mulekick`, `stomp`, `bow` | 3 each |

Flying things: `Brawler_fireball_shot.png` (3 frames of 18 × 14), `Brawler_baseball_ball.png` (9 × 9), `Brawler_sneeze_cloud.png` (2 frames of 18 × 12), `Brawler_shockwave.png` (2 frames of 24 × 11).

Status: **done**. Paint over any of them: keep the size and the number of frames.

### Mazewalkers

| File | Size | What | Status |
|---|---|---|---|
| `maze_floor.png` | 32 × 32 | One floor tile (one maze cell). The walls are thin lines the game draws between cells | needs code |
| `maze_flag.png` | 12 × 14 | The finish flag | needs code |
| `maze_ball_host.png` | 8 × 8 | Blue player | needs code |
| `maze_ball_guest.png` | 8 × 8 | Orange player | needs code |
| `maze_crash.png` | 12 × 12 | Shown where a player hit a wall | needs code |

### Hidnogg

Frames are **48 × 32**: the body in the middle (around x = 24), feet at the bottom, with room for the sword to stick out to the right. One set for blue (`hidnogg_host_…`) and one for orange (`hidnogg_guest_…`).

| File | Frames | Strip size | What |
|---|---|---|---|
| `hidnogg_host_idle.png` | 2 | 96 × 32 | Standing, sword ready |
| `hidnogg_host_run.png` | 4 | 192 × 32 | Running |
| `hidnogg_host_jump.png` | 1 | 48 × 32 | In the air |
| `hidnogg_host_stab.png` | 2 | 96 × 32 | Stabbing forward (sword fully out in frame 2) |
| `hidnogg_host_die.png` | 3 | 144 × 32 | Falling over |
| *(the same 5 files with `guest` instead of `host`)* | | | |

The five screens of the stage, **320 × 240** each, floor at y = 200:

| File | Where |
|---|---|
| `hidnogg_screen0.png` | Far left: the orange player's finish |
| `hidnogg_screen1.png` | Left |
| `hidnogg_screen2.png` | Middle: where both start |
| `hidnogg_screen3.png` | Right |
| `hidnogg_screen4.png` | Far right: the blue player's finish |

Status: **done**. All 10 animation strips and the 5 screens are drawn and used by the game.

## Virus (optional)

| File | Size | What | Status |
|---|---|---|---|
| `virus_block.png` | 40 × 30 | One of the 48 blocks that black out an infected screen (instead of plain black). Shown 6 × bigger on a 1080p screen, so keep it chunky | needs code |

## Suggested order

Hidnogg and Penalty are done. What's left is optional: the **result** images, the **intro** and **task** backgrounds, the task pictures, and the virus block. Pong and the maze stay as shapes unless you decide otherwise.

Total: 36 single images (4 of them the optional Simon colours) and 24 animation strips (12 per player colour). That's 60 files, or 48 if you draw the characters once and let me tint them.
