"""Zombies: everyone on one team against rounds of enemies that come for them. No pygame.

The map defines kinds of enemy (mapfile.Enemy: health, speed, size, attacks, who they chase) and where they come in
(Spawners of team ENEMY_SPAWN). Each round sends a number of them (MapSettings.zombie_count, a curve over the rounds),
tougher as the rounds go on (zombie_health), no more than max_alive at once, one every spawn_interval seconds (curves
too; more for more players: extra_per_player), each of a kind picked by the kinds' weights for the round. They
find their way to the players (pathing.py) and attack whoever they reach. Players earn money for every hit and kill.
When all of a round's enemies are dead the next round starts after the intermission, and the players who were knocked
out come back.

A player at 0 health goes down while someone else is still standing: they crawl, can still shoot (if the map says
so), and enemies leave them alone. A teammate holding the use key (E) beside them for a while revives them; otherwise
they bleed out and are out until the next round. When nobody is left standing, the game is over: after a moment a new
game starts at round 1. (Alone, going down is the end.)

Barricades (mapfile.Barricade) board up openings on their floor: players can never walk through one, enemies only
once its boards are all torn off; bullets go through. Barricades that touch (side by side or corner to corner, on one
floor) are one
(Level.barricade_groups), with one count of boards.

Doors (mapfile.Door) are walls (on their own floor) until they are opened, for good, by a player pressing the use key beside one and
paying its cost, or by a trigger. Doors that touch are one (Level.door_groups): they open together. Enemy spawn points can wait for a door (Spawner.door), so the rooms behind it only
fill with enemies once it is open. apply_doors keeps a world showing which doors are open.

Interact points (mapfile.Interact) are used by pressing the use key beside one (paying, and handing over items, if it
asks); the map's triggers (logic.Logic) make things happen when they are used, items are picked up, doors open,
rounds start, and so on: open doors, change counters, give things, send enemies, win the game. An enemy whose way leads through a boarded one stops at it and tears a board off every break_rate
seconds; a player holding the use key beside one puts a board back every repair_time seconds, for a reward (up to a
cap each round). apply_boards keeps a world (the host's and each joiner's own) showing the boards there are.

A player's kill may drop a power-up (MapSettings.drop_chance): max ammo, insta-kill, double points, nuke or
carpenter. It lies where the enemy died for a while, and the first player standing to walk into it picks it up for
everyone (see ZombieRound.power_up).

A round goes: "intermission" (counting down to the next round) -> "live" (enemies come in and attack) -> the
intermission again; "over" when every player is out.

ZombieRound stands in for Game.round (like bomb.Round). Enemies are targets the game's bullets and blasts strike
(targets, hurt_target). What a player is shown, the enemies included, is a ZombieView: the host makes one with
ZombieRound.view() and sends it to joiners as a dict.
"""
import functools
import math
from dataclasses import dataclass, field, replace

import numpy as np
from numba import njit

from character import (ACTIONS, ENEMY_SHIRT, SHIRTS, STRIKE, VIEWS, WINDUP, character_view, frame_row, player_actions,
                       player_look_row, player_pictures, player_sheet, pose, sheet_layouts)
from constants import CROUCH_MULTIPLIER, MOVE_SPEED, PLAYER_HEIGHT, PLAYER_RADIUS
from mapfile import ENEMY_SPAWN, MAX_MONEY, POWER_UP_LABELS, POWER_UPS, Enemy, curve_at
from entities import lose_perks
from logic import Logic
from mapfile import pickup_name
from particles import IDENTITY, Sprites, color_rows
from pathing import Pathing, STRAIGHT
from physics import CORNER_ARRAY, Player, _can_stand, spawn_at, step

RETHINK = 0.25                  # seconds between an enemy looking again at who to chase
SHIRT = ENEMY_SHIRT             # the character pictures' shirt color enemies are drawn in (green)
HIT_FLASH = 0.25                # seconds an enemy shows red after being hurt
PHASES = 240                    # steps of how far through an action a pose is, for picking frames by the array
STRIKE_SHOWN = 0.25             # seconds an enemy is drawn striking after an attack lands (or misses)
DEATH_HEIGHT = 0.6              # how far up an enemy's body (of its height) what it plays on dying comes from
DEATH_REACH = 20.0              # cells its death sound is heard up to
CROWD = 0.9                     # how hard enemies closer than their two radii push apart (share of the overlap a step)
NOTE_TIME = 3.0                 # seconds a message stays on screen
NO_WAY = 1e9                    # the cost of chasing a player there is no way to
REVIVE_REACH = 1.0              # how close (cells, across) a player has to be to a downed one to revive them
REVIVE_UP = 1.0                 # ... and how far above or below
TEAR_REACH = 0.95               # how close (cells) an enemy's middle has to be to a barricade's to tear at it
REPAIR_REACH = 1.3              # how close a player has to be to a barricade's middle to rebuild it
BREAK_COST = 30                 # the extra cost (pathing.STRAIGHT is one cell) of a way through a boarded barricade
DOOR_REACH = 1.0                # how close (cells) a player's middle has to be to a door to open it
INTERACT_REACH = 1.0            # ... and to an interact point to use it (across; and this far above or below)
DROP_REACH = 0.6                # how close (cells) a player's middle has to get to a power-up to pick it up ...
DROP_UP = 1.0                   # ... and how far above or below it they may be
DROP_SIZE = 0.4                 # a power-up's picture, in cells
DROP_LIFT = 0.3                 # ... floating this far above where the enemy died (bobbing up and down)
DROP_BLINK = 5.0                # the last seconds a power-up lies there it blinks
NUKE_MONEY = 400.0              # what every player earns when the nuke power-up is picked up
CARPENTER_MONEY = 200.0         # ... and the carpenter


@dataclass
class EnemyBody(Player):
    """An enemy's body: a player's, of its own height and radius."""
    tall: float = PLAYER_HEIGHT
    radius: float = PLAYER_RADIUS

    @property
    def height(self):
        return self.tall


@dataclass
class EnemyState:
    """One enemy in the map."""
    ident: int
    kind: int                   # index into enemy_kinds(level)
    body: EnemyBody
    health: float
    target: int = None          # the player id it chases
    rival: int = None           # sticky pathing: a nearer player it may switch to ...
    rival_for: float = 0.0      # ... who has been nearer for this long
    rethink: float = 0.0        # seconds until it looks again at who to chase
    attack: int = None          # the attack it is winding up (an index into its kind's attacks), or None
    attack_left: float = 0.0    # seconds until that attack lands
    cooldown: float = 0.0       # seconds until it can start another attack
    hit: float = 0.0            # seconds left of showing red
    struck: float = 0.0         # seconds left of showing it strike (STRIKE_SHOWN)
    tear: float = 0.0           # seconds into tearing the next board off a barricade


@dataclass
class ZombieView:
    """What the players are shown of the zombies game: the round, the enemies and who is out. Made by the host
    (ZombieRound.view) and sent to joiners."""
    mode = "zombies"
    alive: set = field(default_factory=set)         # ids of the players not out
    teams: dict = field(default_factory=dict)       # player id -> team
    number: int = 0                                 # the round (0 before the first)
    phase: str = "intermission"
    clock: float = 0.0                              # seconds left of the intermission, or of the game over message
    left: int = 0                                   # enemies of this round still to kill (in the map or to come)
    message: str = ""
    message_left: float = 0.0
    enemies: list = field(default_factory=list)     # [kind, x, y, z, angle, red, pose (enemy_pose)] each
    downed: dict = field(default_factory=dict)      # player id -> (seconds until they bleed out, x, y, z, name)
    revives: dict = field(default_factory=dict)     # downed player id -> (reviver's id, seconds of reviving done)
    boards: list = field(default_factory=list)      # boards left on each group of barricades (barricade_groups)
    repairs: dict = field(default_factory=dict)     # player id -> (group index, seconds into the next board)
    doors: list = field(default_factory=list)       # whether each of the level's doors is open
    counters: dict = field(default_factory=dict)    # counter name -> its value (logic.Logic)
    used: list = field(default_factory=list)        # whether each of the level's interact points is used up
    crawl: float = 0.6                              # how fast the downed crawl (the map's downed_speed)
    can_buy: bool = True
    drops: list = field(default_factory=list)       # power-ups lying in the map: [kind, x, y, z, seconds left] each
    powers: dict = field(default_factory=dict)      # power-up kind -> seconds left of it (insta-kill, double points)
    removed: list = field(default_factory=list)     # whether each of the level's targets is taken out of the map

    def may_move(self, pid, body, use, level):
        """Whether a player may move this step: anyone not out (a downed player crawls: see restrict)."""
        return pid in self.alive

    def restrict(self, pid, wish, level):
        """The Inputs a player not out may use: all of them, but a downed player only crawls (see downed_inputs)."""
        return downed_inputs(wish, level.settings) if pid in self.downed else wish

    def speed_of(self, pid):
        return walking_speed(pid in self.downed, self.crawl)

    def to_dict(self):
        return {"mode": self.mode, "alive": sorted(self.alive), "number": self.number, "phase": self.phase,
                "clock": round(self.clock, 2), "left": self.left, "msg": self.message,
                "msg_left": round(self.message_left, 2), "crawl": self.crawl,
                "enemies": [[kind, round(x, 3), round(y, 3), round(z, 3), round(angle, 2), round(red, 2),
                             round(posed, 3)] for kind, x, y, z, angle, red, posed in self.enemies],
                "downed": [[pid, round(left, 2), round(x, 3), round(y, 3), round(z, 3), name]
                           for pid, (left, x, y, z, name) in sorted(self.downed.items())],
                "revives": [[pid, reviver, round(done, 2)] for pid, (reviver, done) in sorted(self.revives.items())],
                "boards": list(self.boards),
                "repairs": [[pid, index, round(done, 2)] for pid, (index, done) in sorted(self.repairs.items())],
                "doors": "".join("1" if opened else "0" for opened in self.doors),
                "removed": "".join("1" if gone else "0" for gone in self.removed),
                "counters": {name: round(value, 3) for name, value in self.counters.items()},
                "used": "".join("1" if gone else "0" for gone in self.used),
                "drops": [[kind, round(x, 3), round(y, 3), round(z, 3), round(left, 2)]
                          for kind, x, y, z, left in self.drops],
                "powers": {kind: round(left, 2) for kind, left in self.powers.items()}}

    @classmethod
    def from_dict(cls, data, teams=None):
        """The view in a snapshot; None if it is not one (it came off the network)."""
        try:
            enemies = [(int(kind), float(x), float(y), float(z), float(angle), float(red), float(posed))
                       for kind, x, y, z, angle, red, posed in data["enemies"]]
            downed = {int(pid): (float(left), float(x), float(y), float(z), str(name)[:32])
                      for pid, left, x, y, z, name in data["downed"]}
            revives = {int(pid): (int(reviver), float(done)) for pid, reviver, done in data["revives"]}
            boards = [max(0, int(n)) for n in data["boards"]]
            repairs = {int(pid): (int(index), float(done)) for pid, index, done in data["repairs"]}
            doors = [c == "1" for c in str(data["doors"])]
            removed = [c == "1" for c in str(data.get("removed", ""))]
            counters = {str(name)[:40]: float(value) for name, value in data["counters"].items()}
            used = [c == "1" for c in str(data["used"])]
            phase = data["phase"] if data["phase"] in ("intermission", "live", "over") else "intermission"
            drops = [(str(kind), float(x), float(y), float(z), float(left))
                     for kind, x, y, z, left in data.get("drops", []) if kind in POWER_UPS]
            powers = {str(kind): float(left) for kind, left in data.get("powers", {}).items() if kind in POWER_UPS}
            return cls({int(p) for p in data["alive"]}, dict(teams or {}), int(data["number"]), phase,
                       float(data["clock"]), int(data["left"]), str(data["msg"])[:80], float(data["msg_left"]),
                       enemies, downed, revives, boards, repairs, doors, counters, used,
                       max(0.0, min(3.0, float(data["crawl"]))), drops=drops, powers=powers, removed=removed)
        except (KeyError, IndexError, TypeError, ValueError):
            return None


def downed_inputs(wish, settings):
    """What a downed player may do of what they asked for: crawl (crouched: no jumping or sprinting), look around,
    and shoot, reload and switch guns if the map lets them (downed_can_shoot); not use anything or buy."""
    from game import Inputs                         # (game imports this module)
    shoot = settings.downed_can_shoot
    return Inputs(forward=wish.forward, strafe=wish.strafe, turn=wish.turn, tilt=wish.tilt, crouch=True,
                  fire=wish.fire and shoot, throw=wish.throw and shoot, reload=wish.reload and shoot,
                  equip=wish.equip if shoot else (), cycle=wish.cycle if shoot else 0)


def walking_speed(downed, crawl):
    """The speed physics.step is given for a player: MOVE_SPEED, or for a downed one (who is crouched, which slows
    them by CROUCH_MULTIPLIER) whatever makes them crawl at `crawl` cells per second."""
    return crawl / CROUCH_MULTIPLIER if downed else MOVE_SPEED


def apply_boards(world, level, boards):
    """Make `world` show the barricades of `level` with `boards` boards left on each group of them
    (Level.barricade_groups): each cell as a pane of its stage for how torn down the group is, filling the opening
    (or, without stages, of its tile as high as the share of boards left), none once they are all gone; bullets go
    through; always stopping players, stopping enemies while any boards are left, and costing enemies' pathing a
    detour (BREAK_COST) through them. Only what changed is touched, and the world's revision (pathing) only moves when
    a group opens up or closes."""
    shown = world.extras.setdefault("boards", {})
    for g, (group, left) in enumerate(zip(level.barricade_groups(), boards)):
        if shown.get(g) == left:
            continue
        before = shown.get(g)
        shown[g] = left
        total = level.barricades[group[0]].boards
        on = level.barricades[group[0]].floor               # (a group is all on one floor)
        cells = []
        for i in group:
            barricade = level.barricades[i]
            x, y = barricade.x, barricade.y
            if not (0 <= x < world.width and 0 <= y < world.height):
                continue
            cells.append((x, y))
            floor, ceiling = world.floor_of(on, x + 0.5, y + 0.5), world.ceil_of(on, x + 0.5, y + 0.5)
            if barricade.tall > 0:
                ceiling = floor + barricade.tall            # (its own height, under the room's ceiling or not)
            if left > 0 and barricade.stages:
                world.set_pane(x, y, barricade.stage_tile(left, total), ceiling, shoot_through=True, floor=on)
            elif left > 0:
                world.set_pane(x, y, barricade.tile, floor + (ceiling - floor) * left / max(1, total),
                               shoot_through=True, floor=on)
            else:
                world.set_pane(x, y, -1, 1e9)
        if before is None:
            world.set_cost(cells, BREAK_COST, floor=on)
        if before is None or (before > 0) != (left > 0):
            world.set_blocks(cells, players=True, enemies=left > 0, floor=on)


def apply_doors(world, level, opened):
    """Make `world` show the doors of `level` open or closed as `opened` (one flag each) says: a closed door is a wall
    of its tile on its floor of its cells, or on every floor of them (World.close_cells), or on the ground floor with
    a height of its own (Door.tall) a panel that high that stops walking and bullets below its top; an open one is
    what the level has there. Only what changed is touched."""
    shown = world.extras.setdefault("doors", {})
    for i, (door, is_open) in enumerate(zip(level.doors, opened)):
        if shown.get(i) == is_open:
            continue
        first = i not in shown
        shown[i] = is_open
        cells = [(x, y) for x, y in door.cells() if 0 <= x < world.width and 0 <= y < world.height]
        if door.tall <= 0 or door.all_floors or door.floor:
            floor = None if door.all_floors else door.floor
            if is_open:
                world.open_cells(cells, floor)
            else:
                world.close_cells(cells, door.tile, floor)
            continue
        for x, y in cells:
            if is_open:
                world.set_pane(x, y, -1, 1e9)
            else:
                world.set_pane(x, y, door.tile, world.floor_of(0, x + 0.5, y + 0.5) + door.tall)
        if not (first and is_open):
            world.set_blocks(cells, players=not is_open, enemies=not is_open)


def apply_removed(world, level, removed):
    """Make `world` show the targets of `level` named in `removed` taken out of the map (their walls erased:
    Level.without_targets) and the others' walls as the level has them. Only the cells of targets that changed are
    rebuilt, and nothing when none did."""
    removed = frozenset(removed)
    shown = world.extras.get("removed", frozenset())
    if removed == shown:
        return
    world.extras["removed"] = removed
    changed = shown ^ removed
    cells = sorted({tuple(c) for t in level.targets if t.name in changed for c in t.cells})
    world.rebuild_cells(level.without_targets(removed), cells)


def door_gap(door, x, y):
    """How far (x, y) is from the nearest point of a door's rectangle (0 inside it)."""
    dx = max(door.x - x, 0.0, x - (door.x + door.width))
    dy = max(door.y - y, 0.0, y - (door.y + door.height))
    return math.hypot(dx, dy)


def nearest_door(level, opened, x, y, floor=None):
    """The index of the closed door players can open (its group's first door says whether they can) nearest (x, y),
    within DOOR_REACH, on `floor` (None: on any); None for none."""
    near = [(door_gap(d, x, y), i) for i, d in enumerate(level.doors)
            if level.doors[level.door_leader(i)].buyable and i < len(opened) and not opened[i]
            and (floor is None or d.on_floor(floor))]
    near = [(gap, i) for gap, i in near if gap <= DOOR_REACH]
    return min(near)[1] if near else None


def door_price(door):
    """What a door's prompt says it costs: "$750", "40 score", or "" when it is free."""
    if door.cost_kind == "free" or door.cost <= 0:
        return ""
    return f"${door.cost:g}" if door.cost_kind == "money" else f"{door.cost:g} score"


def nearest_interact(level, used, body):
    """The index of the interact point (not used up) nearest a player's body, within INTERACT_REACH; None for none."""
    near = [(math.hypot(i.x - body.x, i.y - body.y), k) for k, i in enumerate(level.interacts)
            if not (k < len(used) and used[k]) and i.span == body.span]
    near = [(d, k) for d, k in near if d <= INTERACT_REACH]
    return min(near)[1] if near else None


def interact_needs(interact, stats, inventory):
    """What a player is short of to use an interact point ("$500", "2 x Fuse"), or "" when they have it all."""
    missing = []
    if interact.cost_kind != "free" and interact.cost > 0:
        have = stats.money if interact.cost_kind == "money" else stats.score
        if have < interact.cost:
            missing.append(f"${interact.cost:g}" if interact.cost_kind == "money" else f"{interact.cost:g} score")
    if interact.needs and inventory.count(interact.needs) < interact.needs_amount:
        missing.append(f"{interact.needs_amount:g} x {interact.needs}")
    return " and ".join(missing)


def interact_sprites(level, world, used):
    """The renderer's sprites of the interact points that have a picture and are not used up."""
    out = []
    for k, i in enumerate(level.interacts):
        if i.tile < 0 or (k < len(used) and used[k]) or not world.span_on[min(i.span, world.floors - 1),
                                                                          int(i.y), int(i.x)]:
            continue
        out.append((i.x, i.y, world.floor_of(min(i.span, world.floors - 1), i.x, i.y), i.size, i.tile))
    return out


def drop_sprites(level, drops, clock):
    """The renderer's sprites of the power-ups lying in the map ([kind, x, y, z, seconds left] each, see ZombieView):
    glowing, bobbing, and blinking in their last DROP_BLINK seconds."""
    out = []
    for kind, x, y, z, left in drops:
        tile = getattr(level.settings, f"{kind}_tile", -1)
        if tile < 0 or (left < DROP_BLINK and int(left * 4) % 2):
            continue
        bob = 0.08 * math.sin((clock + x * 0.37 + y * 0.71) * math.tau * 0.6)
        out.append((x, y, z + DROP_LIFT + bob, DROP_SIZE, tile, 0.0, 1.0, 1.0))
    return out


def nearest_group(level, groups, boards, x, y, floor=0):
    """The index of the group of barricades on `floor` missing boards with a cell within REPAIR_REACH of (x, y), the
    nearest such cell's; None for none."""
    best = None
    for g, group in enumerate(groups):
        first = level.barricades[group[0]]
        if g >= len(boards) or boards[g] >= first.boards or first.floor != floor:
            continue
        for i in group:
            b = level.barricades[i]
            distance = math.hypot(b.x + 0.5 - x, b.y + 0.5 - y)
            if distance <= REPAIR_REACH and (best is None or distance < best[0]):
                best = (distance, g)
    return None if best is None else best[1]


DEFAULT_KINDS = [Enemy()]


def enemy_kinds(level):
    """The kinds of enemy that come in on `level`: its own, or a plain Zombie when it defines none."""
    return level.enemies or DEFAULT_KINDS


def enemy_tint(color, red):
    """The color matrix of an enemy drawn in `color` ([r, g, b] 0-255), turning red while `red` (0 to 1) lasts."""
    from game import HIT_TINT                       # (game imports this module)
    r, g, b = (c / 255 for c in color)
    own = (r, 0.0, 0.0, 0.0, g, 0.0, 0.0, 0.0, b)
    if red <= 0.0:
        return None if own == IDENTITY else own
    return tuple(o + (t - o) * red for o, t in zip(own, HIT_TINT))


def enemy_tile(first_tile, enemy, viewer_angle=None, angle=None, posed=0.0):
    """The picture of an enemy facing `angle` seen looking along `viewer_angle`, in pose `posed` (enemy_pose): from
    its kind's sprite sheet, which follows the players' pictures (character.sheet_tiles); without one here, the
    players' character in SHIRT's color."""
    view = 0 if viewer_angle is None or angle is None else character_view(viewer_angle, angle)
    first, actions = _sheet_tile(first_tile, enemy.sheet, player_sheet())
    return first + frame_row(actions, posed) * VIEWS + view


@functools.lru_cache(maxsize=None)
def _sheet_tile(first_tile, sheet, players):
    """(the first picture, the rows of each of character.ACTIONS) of the enemies drawn from sprite sheet `sheet`
    (see enemy_tile), the players being drawn from sheet `players` (character.player_sheet: theirs come first)."""
    first = first_tile + len(SHIRTS) * player_pictures()
    for name, rows, actions in sheet_layouts():
        if name == sheet:
            return first, actions
        first += rows * VIEWS
    ahead = player_look_row(0.0)                    # (the players' pictures looking ahead: enemies do not look up)
    return (first_tile + (SHIRT % len(SHIRTS)) * player_pictures(),
            tuple(tuple(ahead + row for row in rows) for rows in player_actions()))


@functools.lru_cache(maxsize=None)
def _kind_look(first_tile, sheet, height, color, players):
    """(front picture, height, color matrix or None: see enemy_tint, the row of each pose: [action, step of PHASES])
    of an enemy kind drawn from `sheet`, `height` tall, in `color` (a tuple), while it is not hurt (the players drawn
    from sheet `players`)."""
    first, actions = _sheet_tile(first_tile, sheet, players)
    rows = np.array([[frame_row(actions, action + step / PHASES) for step in range(PHASES)]
                     for action in range(len(ACTIONS))], np.int64)
    return first, height, enemy_tint(color, 0.0), rows


def kind_looks(level, first_tile):
    """_kind_look of each of the enemy kinds of `level` (worked out once for each look: a map being edited can change
    its kinds' look at any time)."""
    players = player_sheet()
    return [_kind_look(first_tile, k.sheet, k.height, tuple(k.color), players) for k in enemy_kinds(level)]


def enemy_sprites(level, enemies, first_tile, viewer_angle=None):
    """The renderer's sprites of `enemies` ([kind, x, y, z, angle, red, pose] each, see ZombieView) seen by someone
    looking along `viewer_angle`: pictures from the kind's sprite sheet (enemy_tile), as tall as the kind, tinted its
    color."""
    if first_tile is None:
        return []
    looks, kinds = kind_looks(level, first_tile), enemy_kinds(level)
    out = []
    for kind, x, y, z, angle, red, posed in enemies:
        if not 0 <= kind < len(looks):
            continue
        tile, height, tint, rows = looks[kind]
        tile += _row(rows, posed) * VIEWS
        if viewer_angle is not None and angle is not None:
            tile += character_view(viewer_angle, angle)
        if red > 0.0:
            tint = enemy_tint(kinds[kind].color, red)
        out.append((x, y, z, height, tile) + (() if tint is None else (0.0, 1.0, 0.0, tint)))
    return out


def enemy_arrays(level, enemies, first_tile, viewer_angle=None):
    """enemy_sprites as particles.Sprites, the arrays the renderer is handed a crowd as (Renderer.draw), or None when
    there are none to draw."""
    if first_tile is None or not len(enemies):
        return None
    looks, kinds = kind_looks(level, first_tile), enemy_kinds(level)
    shown = np.array(enemies, np.float64).reshape(-1, 7)
    kind = shown[:, 0].astype(np.int64)
    shown, kind = shown[(kind >= 0) & (kind < len(looks))], kind[(kind >= 0) & (kind < len(looks))]
    if not len(kind):
        return None
    action = np.clip(shown[:, 6].astype(np.int64), 0, len(ACTIONS) - 1)
    step = np.clip(((shown[:, 6] - action) * PHASES).astype(np.int64), 0, PHASES - 1)
    rows = np.stack([r for _, _, _, r in looks])[kind, action, step]
    tiles = np.array([tile for tile, _, _, _ in looks], np.int64)[kind] + rows * VIEWS
    if viewer_angle is not None:                    # (character_view, for all of them)
        turn = (shown[:, 4] - viewer_angle - math.pi) % math.tau
        tiles += np.round(turn / (math.tau / VIEWS)).astype(np.int64) % VIEWS
    matrices = np.array([color_rows(IDENTITY if tint is None else tint) for _, _, tint, _ in looks], np.float64)
    colors = matrices.reshape(-1, 3, 4)[kind]
    red = shown[:, 5]
    hurt = red > 0.0
    if hurt.any():                                  # (red while hurt: enemy_tint, for all of them)
        from game import HIT_TINT                   # (game imports this module)
        own =np.array([color_rows(enemy_tint(k.color, 0.0) or IDENTITY) for k in kinds], np.float64)
        own = own.reshape(-1, 3, 4)[kind[hurt]]
        hit = np.reshape(color_rows(HIT_TINT), (3, 4))
        colors[hurt] = own + (hit - own) * red[hurt, None, None]
    n = len(kind)
    return Sprites(shown[:, 1], shown[:, 2], shown[:, 3], np.array([h for _, h, _, _ in looks], np.float64)[kind],
                   tiles, np.ones(n), np.zeros(n), colors)


class ZombieRound:
    """The rounds, the enemies and who is out, of one zombies game (see the module's description)."""

    def __init__(self, game):
        self.game = game
        self.number = 0
        self.phase = "intermission"
        self.clock = game.level.settings.intermission
        self.to_spawn = 0                       # enemies of this round still to come in
        self.spawn_wait = 0.0                   # seconds until the next can
        self.enemies = {}                       # ident -> EnemyState
        self.next_ident = 1
        self.message, self.message_left = "", 0.0
        self.paths = {}                         # body height -> Pathing (the places differ with height)
        self.spawn_turn = 0                     # which spawner the next enemy comes in at
        self.spawned = {}                       # kind index -> how many of it came in this round
        self.downed = {}                        # player id -> seconds until they bleed out
        self.revives = {}                       # downed player id -> [reviver's id, seconds of reviving done]
        self.grace = {}                         # player id -> seconds enemies cannot hurt them (just revived)
        self.groups = game.level.barricade_groups()     # the barricades that act as one
        self.boards = [game.level.barricades[g[0]].boards for g in self.groups]    # boards left on each group
        self.repairs = {}                       # player id -> [group index, seconds into the next board]
        self.repaid = {}                        # player id -> what rebuilding has earned them this round
        self.doors = [d.open_at_start for d in game.level.doors]       # which doors are open
        self.logic = Logic(self)                # the map's triggers and counters
        self.started = False                    # game_start has been fired
        self.sent = []                          # kinds (indices) of enemies triggers sent, coming in first
        self.holding = set()                    # players who held the use key last step (to tell a press)
        self.drops = []                         # power-ups lying in the map: [kind, x, y, z, seconds left] each
        self.powers = {}                        # power-up kind -> seconds left of it (insta-kill, double points)
        apply_doors(game.world, game.level, self.doors)
        self.barricade_cells = {(b.floor, b.x, b.y): g for g, group in enumerate(self.groups)
                                for b in (game.level.barricades[i] for i in group)}    # (floor, x, y) -> its group
        apply_boards(game.world, game.level, self.boards)
        self.show_removed()

    # ------------------------------------------------------------------ what Game asks of a round

    def view(self):
        players = self.game.players
        used = [k in self.logic.used for k in range(len(self.game.level.interacts))]
        downed = {pid: (left, players[pid].body.x, players[pid].body.y, players[pid].body.z, players[pid].name)
                  for pid, left in self.downed.items()}
        return ZombieView({pid for pid, s in players.items() if s.alive}, {pid: s.team for pid, s in players.items()},
                          self.number, self.phase, self.clock, self.to_spawn + len(self.enemies), self.message,
                          self.message_left, self.shown_enemies(), downed,
                          {pid: tuple(entry) for pid, entry in self.revives.items()}, list(self.boards),
                          {pid: tuple(entry) for pid, entry in self.repairs.items()}, list(self.doors),
                          dict(self.logic.counters), used, self.game.level.settings.downed_speed,
                          drops=[tuple(d) for d in self.drops], powers=dict(self.powers),
                          removed=[t.name in self.logic.removed for t in self.game.level.targets])

    def can_buy(self):
        return True

    def sprites(self, clock):
        used = [k in self.logic.used for k in range(len(self.game.level.interacts))]
        return (interact_sprites(self.game.level, self.game.world, used)
                + drop_sprites(self.game.level, self.drops, clock))

    def enemy_sprites(self, first_tile, viewer_angle=None):
        return enemy_sprites(self.game.level, self.shown_enemies(), first_tile, viewer_angle)

    def enemy_arrays(self, first_tile, viewer_angle=None):
        return enemy_arrays(self.game.level, self.shown_enemies(), first_tile, viewer_angle)

    def act(self, pid, wish, dt):
        """The Inputs a player may use this step: only looking around while out, crawling while down, and not
        shooting while reviving someone (holding the use key beside them, which this step counts toward)."""
        from game import Inputs                         # (game imports this module)
        if not self.game.players[pid].alive:
            return Inputs(turn=wish.turn, tilt=wish.tilt)
        if pid in self.downed:
            return downed_inputs(wish, self.game.level.settings)
        pressed = wish.use and pid not in self.holding
        (self.holding.add if wish.use else self.holding.discard)(pid)
        if self.revive_step(pid, wish.use, dt):
            self.repairs.pop(pid, None)
            wish = replace(wish, fire=False, throw=False)   # (hands busy)
        elif self.repair_step(pid, wish.use, dt):
            wish = replace(wish, fire=False, throw=False)
        elif pressed and not self.try_interact(pid):
            self.try_door(pid)
        return wish

    # ------------------------------------------------------------------ interact points and triggers

    def try_interact(self, pid):
        """A player pressed the use key: use the interact point beside them if they have what it asks for (paying
        it, and handing over the items it needs if it takes them), else say what they are short of. True if there
        was one beside them."""
        state = self.game.players[pid]
        level = self.game.level
        used = [k in self.logic.used for k in range(len(level.interacts))]
        index = nearest_interact(level, used, state.body)
        if index is None:
            return False
        interact = level.interacts[index]
        missing = interact_needs(interact, state.stats, state.inventory)
        if missing:
            self.game.notes.setdefault(pid, []).append(f"To {interact.label()} you need {missing}")
            return True
        if interact.cost_kind == "money":
            state.stats.money -= interact.cost
        elif interact.cost_kind == "score":
            state.stats.score -= interact.cost
        if interact.needs and interact.consume:
            from logic import give_item
            give_item(state.inventory, interact.needs, -int(interact.needs_amount))
        if interact.once:
            self.logic.used.add(index)
        self.logic.fire(f"used:{interact.name}", pid)
        return True

    def picked(self, pid, entity):
        """A player picked up (or bought) an item: its pickup event, for an "Add to a counter" item its amount
        added to its counter (if the map has that counter), and a "Next round" item skips to the next round."""
        name = pickup_name(entity)
        if name:
            self.logic.fire(f"picked:{name}", pid)
        if entity.effect == "next_round":
            self.skip_round()
        if entity.effect == "counter" and self.game.level.counter_named(entity.counter) is not None:
            value = self.logic.counters.get(entity.counter, 0.0) + entity.amount
            self.logic.set_counter(entity.counter, value, pid)

    def send_enemies(self, count, kind_name=""):
        """A trigger sends `count` more enemies into this round, of the kind named (any kind for "" or a name the map
        does not have). Between rounds they wait for the next one."""
        kinds = enemy_kinds(self.game.level)
        kind = next((i for i, k in enumerate(kinds) if k.name == kind_name), None)
        self.sent += [kind] * count
        if self.phase == "live":
            self.to_spawn += count

    def skip_round(self):
        """A trigger or a "Next round" item skips to the next round: the round under way ends at once, its enemies (in
        the map, still to come and sent by triggers) gone, and counts as survived (see end_round); between rounds
        the coming one is skipped (the next to start is a round later). Nothing once the game is over."""
        if self.phase == "live":
            self.enemies, self.to_spawn, self.sent = {}, 0, []
            self.end_round()
        elif self.phase == "intermission":
            self.number += 1
            self.say(f"Round {self.number} skipped")

    def win(self, text):
        """A trigger won the game: everyone is told, and a new game starts after the game over pause."""
        if self.phase != "over":
            self.phase = "over"
            self.clock = self.game.level.settings.game_over_time
            self.say(text, self.clock)

    # ------------------------------------------------------------------ doors

    def try_door(self, pid):
        """A player pressed the use key: open the door beside them (and those it touches) if they can pay its
        group's cost, else say what it needs."""
        state = self.game.players[pid]
        index = nearest_door(self.game.level, self.doors, state.body.x, state.body.y, state.body.span)
        if index is None:
            return
        door = self.game.level.doors[self.game.level.door_leader(index)]       # (the group's settings)
        have = state.stats.money if door.cost_kind == "money" else state.stats.score
        if door.cost_kind != "free" and have < door.cost:
            self.game.notes.setdefault(pid, []).append(f"Opening {door.label()} needs {door_price(door)}")
            return
        if door.cost_kind == "money":
            state.stats.money -= door.cost
        elif door.cost_kind == "score":
            state.stats.score -= door.cost
        self.game.notes.setdefault(pid, []).append(f"Opened {door.label()}")
        self.open_door(index, True, pid)

    def open_door(self, index, is_open=True, pid=None):
        """Open (or close) a door and every door it touches, for everyone; the enemies' ways change with it. Each door
        opened sets off its "door:<name>" event."""
        if not 0 <= index < len(self.doors):
            return
        group = next(g for g in self.game.level.door_groups() if index in g)
        changed = [i for i in group if self.doors[i] != is_open]
        if changed:
            for i in group:
                self.doors[i] = is_open
            apply_doors(self.game.world, self.game.level, self.doors)
            if is_open:
                for i in changed:
                    self.logic.fire(f"door:{self.game.level.doors[i].name}", pid)

    def speed_of(self, pid):
        return walking_speed(pid in self.downed, self.game.level.settings.downed_speed)

    def show_removed(self):
        """Make the world show the targets the triggers removed (logic.Logic.remove) gone, and the rest there."""
        apply_removed(self.game.world, self.game.level, self.logic.removed)

    def struck_item(self, index, damage, pid=None, gun=""):
        """A bullet or a swing (of player `pid`'s gun `gun`, for `damage`) struck shootable item `index`
        (logic.Logic.strike_item)."""
        self.logic.strike_item(index, damage, pid, gun)

    def struck(self, x, y, floor, damage, pid=None, gun=""):
        """A bullet or a swing (of player `pid`, for `damage`) struck something solid in cell (x, y) on `floor`: every
        target with that cell is shot (logic.Logic.strike)."""
        level = self.game.level
        for i in level.targets_struck(x, y, floor):
            self.logic.strike(level.targets[i].name, damage, pid, gun)

    def killed(self, pid):
        """A player's health ran out: down, while anyone else is standing to revive them; else out until the next
        round starts (and the game is over if nobody is left standing). Going down loses every perk; one with the
        quick revive perk and nobody else standing goes down anyway and gets back up by themselves after the map's
        revive time (see bleed)."""
        if pid in self.downed:
            return                                  # (already down: hurting them more changes nothing)
        stats = self.game.players[pid].stats
        alone = not any(other != pid for other in self.standing())
        rise = alone and "quick_revive" in stats.perks
        lose_perks(stats)
        if rise:
            self.revives.pop(next((d for d, (r, _) in self.revives.items() if r == pid), None), None)
            self.downed[pid] = self.game.level.settings.revive_time
            self.revives[pid] = [pid, 0.0]          # (reviving themselves: nobody else can)
        elif not alone:
            self.downed[pid] = self.game.level.settings.bleed_out
            self.revives.pop(next((d for d, (r, _) in self.revives.items() if r == pid), None), None)
        else:
            self.game.players[pid].alive = False
        self.check_over()

    # ------------------------------------------------------------------ going down and reviving

    def in_reach(self, body, other):
        return (math.hypot(other.x - body.x, other.y - body.y) <= REVIVE_REACH
                and abs(other.z - body.z) <= REVIVE_UP)

    def revive_step(self, pid, use, dt):
        """A standing player's step toward reviving the downed player beside them while they hold the use key (faster
        with the quick revive perk). True while they are reviving someone."""
        mine = next((d for d, (r, _) in self.revives.items() if r == pid), None)
        players = self.game.players
        body = players[pid].body
        if mine is not None and (not use or mine not in self.downed or not self.in_reach(body, players[mine].body)):
            del self.revives[mine]                  # (let go, or moved away: it starts over)
            mine = None
        if not use:
            return False
        if mine is None:
            free = [d for d in self.downed if d not in self.revives and d in players
                    and self.in_reach(body, players[d].body)]
            if not free:
                return False
            mine = min(free, key=lambda d: math.hypot(players[d].body.x - body.x, players[d].body.y - body.y))
            self.revives[mine] = [pid, 0.0]
        self.revives[mine][1] += dt * max(1.0, players[pid].stats.perks.get("quick_revive", 1.0))  # (quick revive)
        if self.revives[mine][1] >= self.game.level.settings.revive_time:
            self.revive(mine, pid)
        return True

    # ------------------------------------------------------------------ barricades

    def repair_step(self, pid, use, dt):
        """A standing player's step toward putting a board back on the barricade beside them (the nearest missing
        some: a group of them is rebuilt as one) while they hold the use key. True while they are rebuilding."""
        body = self.game.players[pid].body
        level = self.game.level
        if not use or body.span < 0:
            self.repairs.pop(pid, None)
            return False
        index = nearest_group(level, self.groups, self.boards, body.x, body.y, body.span)
        if index is None:
            self.repairs.pop(pid, None)
            return False
        entry = self.repairs.get(pid)
        if entry is None or entry[0] != index:
            entry = self.repairs[pid] = [index, 0.0]
        entry[1] += dt
        barricade = level.barricades[self.groups[index][0]]                 # (the group's settings)
        if entry[1] >= barricade.repair_time:
            entry[1] = 0.0
            self.boards[index] += 1
            apply_boards(self.game.world, level, self.boards)
            amount = max(0.0, min(barricade.reward, barricade.reward_cap - self.repaid.get(pid, 0.0)))
            self.repaid[pid] = self.repaid.get(pid, 0.0) + amount
            amount = self.doubled(amount)                                    # (double points)
            stats = self.game.players[pid].stats
            if barricade.reward_kind == "score":
                stats.score += amount
            else:
                self.pay(pid, amount)
            if self.boards[index] >= barricade.boards:
                self.repairs.pop(pid, None)
        return True

    def tear(self, enemy, kind, goal, dt):
        """If `enemy`'s way to `goal` (a body) goes next through a boarded barricade it is at, tear at it (a board off
        every break_rate seconds) and say so (True): it stays where it is meanwhile."""
        paths = self.pathing(kind.height)
        here = paths.place_of(enemy.body)
        to = paths.next_place(paths.field(paths.place_of(goal)), here)
        index = self.barricade_cells.get(tuple(int(v) for v in to)) if to is not None else None
        if index is None or self.boards[index] <= 0:
            enemy.tear = 0.0
            return False
        cx, cy = to[1] + 0.5, to[2] + 0.5                   # (the cell of the group in its way)
        if math.hypot(cx - enemy.body.x, cy - enemy.body.y) > TEAR_REACH + kind.radius:
            return False
        enemy.body.angle = math.atan2(cy - enemy.body.y, cx - enemy.body.x)
        enemy.tear += dt
        if enemy.tear >= kind.break_rate:
            enemy.tear = 0.0
            self.boards[index] -= 1
            apply_boards(self.game.world, self.game.level, self.boards)
        return True

    def revive(self, pid, reviver=None):
        """A downed player gets up: with the map's revive_health, safe from enemies for a moment, and the one who
        revived them is paid."""
        settings = self.game.level.settings
        state = self.game.players[pid]
        self.downed.pop(pid, None)
        self.revives.pop(pid, None)
        state.stats.health = min(state.stats.max_health, settings.revive_health)
        self.grace[pid] = settings.revive_grace
        if reviver is not None:
            self.pay(reviver, settings.revive_reward)
            self.game.notes.setdefault(reviver, []).append(f"Revived {state.name or 'a teammate'}")

    def bleed(self, dt):
        """Downed players' time runs out: out until the next round, or for one reviving themselves (quick revive), back
        up. Grace after a revive runs out too."""
        for pid in list(self.downed):
            self.downed[pid] -= dt
            if self.downed[pid] <= 0 and self.self_reviving(pid):
                self.revive(pid)
            elif self.downed[pid] <= 0:
                del self.downed[pid]
                self.revives.pop(pid, None)
                self.game.players[pid].alive = False
        for pid in list(self.grace):
            self.grace[pid] -= dt
            if self.grace[pid] <= 0:
                del self.grace[pid]
        self.check_over()

    def joined(self, pid):
        self.game.players[pid].alive = self.phase != "over"

    def left(self, pid):
        self.holding.discard(pid)
        self.repairs.pop(pid, None)
        self.downed.pop(pid, None)
        self.grace.pop(pid, None)
        self.revives = {d: entry for d, entry in self.revives.items() if pid not in (d, entry[0])}

    def after_leaving(self):
        self.check_over()

    def targets(self):
        return [(("z", e.ident), e.body) for e in self.enemies.values()]

    def hurt_target(self, target, damage, attacker, push, zone=""):
        """A bullet or blast of `attacker`'s hurt an enemy: it loses the health (all of it under insta-kill, and is
        thrown by a blast), and the attacker earns the kind's hit reward, or its kill reward when that killed it
        (its head kill reward for a bullet to the head, `zone` "head" on a map with hit zones; twice as much under
        double points). A bullet to the head does the kind's head_mult times the damage too. A kill may drop a
        power-up. Returns whether it killed it."""
        enemy = self.enemies.get(target[1]) if isinstance(target, tuple) and len(target) == 2 else None
        if enemy is None or damage <= 0:
            return False
        kind = enemy_kinds(self.game.level)[enemy.kind]
        if zone == "head":
            damage *= kind.head_mult
        enemy.health -= enemy.health if "insta_kill" in self.powers else damage
        enemy.hit = HIT_FLASH
        if push is not None:
            enemy.body.vx += push[0]
            enemy.body.vy += push[1]
            enemy.body.vz += push[2]
            enemy.body.on_ground = False
        killed = enemy.health <= 0
        if killed:
            del self.enemies[enemy.ident]
            self.died(enemy, kind, attacker)
            if attacker in self.game.players:
                self.drop(enemy.body)
        reward = (kind.head_kill_reward if zone == "head" else kind.kill_reward) if killed else kind.hit_reward
        self.pay(attacker, self.doubled(reward))
        return killed

    def died(self, enemy, kind, attacker=None):
        """Play what `kind` plays when one of it dies (Enemy.death_effects, death_lights, death_sound) where `enemy`
        was, DEATH_HEIGHT up its body: the effects sprayed away from player `attacker`, or up when no player killed
        it (a nuke). Like any effect, the players' machines play it and it changes nothing in the game."""
        game, body = self.game, enemy.body
        x, y, z = body.x, body.y, body.z + kind.height * DEATH_HEIGHT
        direction = (0.0, 0.0, 1.0)
        killer = game.players.get(attacker)
        if killer is not None:
            away_x, away_y = x - killer.body.x, y - killer.body.y
            length = math.hypot(away_x, away_y, 0.35)
            if math.hypot(away_x, away_y) > 1e-6:
                direction = (away_x / length, away_y / length, 0.35 / length)   # (away, and a little up)
        for effect in kind.death_effects:
            game.fx.append((effect, x, y, z) + direction)
        for light in kind.death_lights:
            game.flashes.append((light, x, y, z))
        if kind.death_sound:
            game.sound(kind.death_sound, (x, y, z), DEATH_REACH)

    # ------------------------------------------------------------------ power-ups

    def drop(self, body):
        """An enemy a player killed may drop a power-up where it died (the map's drop_chance), one picked at random
        of those the map lets drop (with a picture; the carpenter only where there are barricades)."""
        settings = self.game.level.settings
        if settings.drop_chance <= 0 or self.game.rng.random() * 100.0 >= settings.drop_chance:
            return
        kinds = [k for k in POWER_UPS if getattr(settings, f"{k}_tile") >= 0 and (k != "carpenter" or self.groups)]
        if kinds:
            self.drops.append([self.game.rng.choice(kinds), body.x, body.y, body.z, settings.drop_time])

    def doubled(self, amount):
        """What a hit, a kill or a board earns: twice `amount` under double points."""
        return amount * 2 if "double_points" in self.powers else amount

    def step_drops(self, dt):
        """The power-ups lying in the map run out, or are picked up by the first player standing to walk into one;
        insta-kill and double points wear off."""
        standing = self.standing()
        for d in list(self.drops):
            d[4] -= dt
            who = next((pid for pid, s in sorted(standing.items())
                        if math.hypot(s.body.x - d[1], s.body.y - d[2]) <= DROP_REACH
                        and abs(s.body.z - d[3]) <= DROP_UP), None)
            if who is not None or d[4] <= 0:
                self.drops.remove(d)
            if who is not None:
                self.power_up(d[0])
        for kind in list(self.powers):
            self.powers[kind] -= dt
            if self.powers[kind] <= 0:
                del self.powers[kind]

    def power_up(self, kind):
        """Power-up `kind` was picked up: it works for every player, and everyone is told.
        max_ammo       every player's guns get their spare rounds back (Inventory.top_up)
        insta_kill     for the map's power_time, any hit kills (see hurt_target)
        double_points  for the map's power_time, hits, kills and boards earn twice as much
        nuke           every enemy in the map dies, and every player earns NUKE_MONEY
        carpenter      every barricade is boarded up again, and every player earns CARPENTER_MONEY"""
        players = self.game.players
        if kind == "max_ammo":
            for state in players.values():
                state.inventory.top_up()
        elif kind in ("insta_kill", "double_points"):
            self.powers[kind] = self.game.level.settings.power_time
        elif kind == "nuke":
            kinds = enemy_kinds(self.game.level)
            for enemy in self.enemies.values():
                if 0 <= enemy.kind < len(kinds):
                    self.died(enemy, kinds[enemy.kind])
            self.enemies = {}
            for pid in players:
                self.pay(pid, NUKE_MONEY)
        elif kind == "carpenter":
            self.boards = [self.game.level.barricades[g[0]].boards for g in self.groups]
            self.repairs = {}
            apply_boards(self.game.world, self.game.level, self.boards)
            for pid in players:
                self.pay(pid, CARPENTER_MONEY)
        self.say(f"{POWER_UP_LABELS[kind]}!")

    # ------------------------------------------------------------------ the rounds

    def say(self, text, seconds=NOTE_TIME):
        self.message, self.message_left = text, seconds

    def pay(self, pid, amount):
        state = self.game.players.get(pid)
        if state is not None and amount > 0:
            state.stats.money = min(MAX_MONEY, state.stats.money + amount)

    def standing(self):
        """{player id: PlayerState} of the players not out or down."""
        return {pid: s for pid, s in self.game.players.items() if s.alive and pid not in self.downed}

    def self_reviving(self, pid):
        """Whether downed player `pid` is getting back up by themselves (the quick revive perk)."""
        return self.revives.get(pid, (None,))[0] == pid

    def check_over(self):
        if (self.phase != "over" and self.game.players and not self.standing()
                and not any(self.self_reviving(pid) for pid in self.downed)):
            self.phase = "over"
            self.clock = self.game.level.settings.game_over_time
            rounds = max(0, self.number - 1)
            self.say(f"Game over - you survived {rounds} round{'' if rounds == 1 else 's'}", self.clock)

    def start_round(self):
        settings = self.game.level.settings
        self.number += 1
        self.phase = "live"
        self.repaid = {}
        self.to_spawn = round(curve_at(settings.zombie_count, self.number) * self.player_scale())
        if not any(k.in_waves for k in enemy_kinds(self.game.level)):
            self.to_spawn = 0                   # (no kind comes with the rounds: only what triggers send)
        self.spawned = {}                       # kind index -> how many of it came in this round
        self.spawn_wait = 0.0
        self.to_spawn += len(self.sent)         # (sent by triggers between rounds)
        self.say(f"Round {self.number}")
        self.logic.fire("round_start")

    def end_round(self):
        """Every enemy of the round is dead: every player is paid the map's round_money, the downed get up, the
        players who were out come back (with only what a new player carries, unless the map keeps their guns), and
        the intermission starts."""
        settings = self.game.level.settings
        self.phase = "intermission"
        self.clock = settings.intermission
        self.say(f"Round {self.number} survived")
        for pid in self.game.players:
            self.pay(pid, settings.round_money)
        for pid in list(self.downed):
            self.revive(pid)
        for state in self.game.players.values():
            if not state.alive:
                kept = state.inventory
                self.game.respawn(state)
                if settings.keep_guns:
                    state.inventory = kept
                state.alive = True

    def new_game(self):
        """After a game over: no enemies, round 0, everyone back in with the map's starting money."""
        game = self.game
        self.enemies = {}
        self.number = 0
        self.phase = "intermission"
        self.clock = game.level.settings.intermission
        self.to_spawn = 0
        self.downed, self.revives, self.grace = {}, {}, {}
        self.boards = [game.level.barricades[g[0]].boards for g in self.groups]
        self.repairs, self.repaid = {}, {}
        apply_boards(game.world, game.level, self.boards)
        self.doors = [d.open_at_start for d in game.level.doors]
        apply_doors(game.world, game.level, self.doors)
        self.logic.reset()
        self.show_removed()
        self.started, self.sent = False, []
        self.drops, self.powers = [], {}
        game.spawns.restart()
        for state in game.players.values():
            state.stats.money = game.level.settings.start_money
            state.stats.score = 0.0
            game.respawn(state)
            state.alive = True

    def update(self, dt):
        self.message_left = max(0.0, self.message_left - dt)
        self.logic.step()
        if not self.started and self.phase != "over":
            self.started = True
            self.logic.fire("game_start")
        if self.phase == "over":
            self.clock -= dt
            if self.clock <= 0:
                self.new_game()
            return
        self.bleed(dt)
        if self.phase == "over":
            return
        self.step_drops(dt)
        if self.phase == "intermission":
            self.clock -= dt
            if self.clock <= 0 and self.game.players:
                if self.spawners():
                    self.start_round()
                else:
                    self.say("This map has no enemy spawn points", 1.0)     # (said again for as long as that lasts)
            return
        self.spawn(dt)
        self.move_enemies(dt)
        if not self.enemies and self.to_spawn <= 0:
            self.end_round()

    # ------------------------------------------------------------------ enemies

    def spawners(self):
        """The enemy spawn points in use: those that wait for no door, or for one that is open."""
        level = self.game.level
        names = {d.name: i for i, d in enumerate(level.doors)}
        return [s for s in level.spawners if s.team == ENEMY_SPAWN
                and (not s.door or s.door not in names or self.doors[names[s.door]])]

    def player_scale(self):
        """How many times a round's enemies (and the most at once) the players face: 1 for one player, and the map's
        extra_per_player more for each player beyond."""
        return 1.0 + self.game.level.settings.extra_per_player * max(0, len(self.game.players) - 1)

    def pick_kind(self):
        """The index of the kind the next enemy is: the next a trigger sent, else picked by the weights for this round
        of the kinds the rounds send (in_waves), leaving out kinds that have come in their max_per_round times
        already. When every weight is 0, the first of them not at its most; when every one is, the first of them."""
        kinds = enemy_kinds(self.game.level)
        if self.sent:                                   # (those triggers sent come first)
            kind = self.sent.pop(0)
            if kind is not None and kind < len(kinds):
                return kind
        waves = [i for i, k in enumerate(kinds) if k.in_waves]
        open_ = [i for i in waves if kinds[i].max_per_round <= 0 or self.spawned.get(i, 0) < kinds[i].max_per_round]
        weights = [(i, curve_at(kinds[i].weight, self.number)) for i in open_]
        total = sum(w for _, w in weights)
        if total <= 0:
            return open_[0] if open_ else (waves[0] if waves else 0)
        roll = self.game.rng.random() * total
        for i, w in weights:
            roll -= w
            if roll < 0 and w > 0:
                return i
        return next(i for i, w in reversed(weights) if w > 0)

    def spawn(self, dt):
        """Bring in the round's next enemies, one every spawn_interval, while fewer than max_alive are in the map."""
        settings = self.game.level.settings
        self.spawn_wait -= dt
        places = self.spawners()
        most = max(1, round(curve_at(settings.max_alive, self.number) * self.player_scale()))
        while self.to_spawn > 0 and self.spawn_wait <= 0 and len(self.enemies) < most and places:
            spot = places[self.spawn_turn % len(places)]
            self.spawn_turn += 1
            kind_index = self.pick_kind()
            self.spawned[kind_index] = self.spawned.get(kind_index, 0) + 1
            self.add_enemy(kind_index, spot.x, spot.y, spot.span, spot.angle)
            self.to_spawn -= 1
            self.spawn_wait += curve_at(settings.spawn_interval, self.number)
        if self.spawn_wait < 0:
            self.spawn_wait = 0.0

    def add_enemy(self, kind_index, x, y, span, angle):
        """Put an enemy of kind `kind_index` in the map, standing at (x, y) on floor `span`, with the health of its kind
        in this round."""
        kind = enemy_kinds(self.game.level)[kind_index]
        start = spawn_at(self.game.world, x, y, span, angle)
        body = EnemyBody(start.x, start.y, start.z, angle=start.angle, span=start.span, tall=kind.height,
                         radius=kind.radius)
        health = kind.health * max(0.01, curve_at(self.game.level.settings.zombie_health, max(1, self.number)))
        enemy = EnemyState(self.next_ident, kind_index, body, health, rethink=self.game.rng.uniform(0.0, RETHINK))
        self.enemies[enemy.ident] = enemy
        self.next_ident += 1
        return enemy

    def go_to_round(self, number):
        """Start round `number` at once (the /round command): the enemies of the one under way, and those still to
        come, are gone; the round starts as a round does (its enemies, the round_start triggers)."""
        self.enemies, self.to_spawn, self.sent = {}, 0, []
        self.number = max(0, number - 1)
        self.start_round()

    def pathing(self, height):
        paths = self.paths.get(height)
        if paths is None:
            paths = self.paths[height] = Pathing(self.game.world.for_enemies(), height)
        return paths

    def choose_target(self, enemy, kind, dt):
        """Who `enemy` chases: the standing player nearest along the way, and with sticky pathing the one it already
        chases until another has been nearer by more than switch_margin cells for switch_delay seconds."""
        standing = self.standing()
        if enemy.target not in standing:
            enemy.target, enemy.rival, enemy.rethink = None, None, 0.0
        enemy.rethink -= dt
        if enemy.rival is not None:
            enemy.rival_for += dt
        if enemy.rethink > 0 and enemy.target is not None:
            return
        enemy.rethink = RETHINK
        paths = self.pathing(kind.height)
        here = paths.place_of(enemy.body)

        def cost(pid):
            body = standing[pid].body
            found = paths.field(paths.place_of(body))
            if found.reachable(*here):
                return float(found.at(*here))
            # No way there: chosen only if nobody can be reached, then the nearest as the crow flies.
            return NO_WAY + math.hypot(body.x - enemy.body.x, body.y - enemy.body.y) * STRAIGHT

        if not standing:
            return
        costs = {pid: cost(pid) for pid in standing}
        best = min(costs, key=lambda pid: (costs[pid], pid))
        if enemy.target is None or kind.pathing == "nearest":
            enemy.target, enemy.rival = best, None
            return
        if best != enemy.target and costs[best] + kind.switch_margin * STRAIGHT < costs[enemy.target]:
            if enemy.rival != best:
                enemy.rival, enemy.rival_for = best, 0.0
            if enemy.rival_for >= kind.switch_delay:
                enemy.target, enemy.rival = best, None
        else:
            enemy.rival = None

    def reach(self, enemy, kind, attack, body):
        """True if `attack` of `enemy` reaches a player's `body`: within its range edge to edge, at a height where
        the two bodies overlap (give or take the range)."""
        gap = math.hypot(body.x - enemy.body.x, body.y - enemy.body.y) - kind.radius - PLAYER_RADIUS
        return (gap <= attack.range and body.z < enemy.body.z + kind.height + attack.range
                and enemy.body.z < body.z + body.height + attack.range)

    def move_enemies(self, dt):
        game, level = self.game, self.game.level
        world = game.world.for_enemies()
        for enemy in list(self.enemies.values()):
            kind = enemy_kinds(level)[enemy.kind]
            enemy.hit = max(0.0, enemy.hit - dt)
            enemy.struck = max(0.0, enemy.struck - dt)
            enemy.cooldown = max(0.0, enemy.cooldown - dt)
            self.choose_target(enemy, kind, dt)
            target = game.players.get(enemy.target)
            forward = 0
            if target is not None:
                body = target.body
                if enemy.attack is not None:            # winding up: it lands, or misses if they got away
                    enemy.attack_left -= dt
                    attack = kind.attacks[enemy.attack] if enemy.attack < len(kind.attacks) else None
                    if enemy.attack_left <= 0:
                        if (attack is not None and self.reach(enemy, kind, attack, body)
                                and enemy.target not in self.grace and enemy.target in self.standing()):
                            game.hurt(enemy.target, attack.damage)
                        enemy.cooldown = attack.cooldown if attack is not None else 0.0
                        enemy.attack, enemy.struck = None, STRIKE_SHOWN
                else:
                    ready = next((i for i, a in enumerate(kind.attacks) if self.reach(enemy, kind, a, body)), None)
                    if ready is not None and enemy.cooldown <= 0:
                        enemy.attack, enemy.attack_left = ready, kind.attacks[ready].windup
                    elif ready is None and self.tear(enemy, kind, body, dt):
                        pass                            # (tearing the boards off a barricade on its way)
                    elif ready is None:
                        point = self.pathing(kind.height).steer(enemy.body, body)
                        if point is not None:
                            enemy.body.angle = math.atan2(point[1] - enemy.body.y, point[0] - enemy.body.x)
                            forward = 1
                    if ready is not None:               # (facing whoever it attacks)
                        enemy.body.angle = math.atan2(body.y - enemy.body.y, body.x - enemy.body.x)
            step(world, enemy.body, forward, 0, 0.0, False, dt, speed=kind.speed)
        self.crowd(world)

    def crowd(self, world):
        """Push enemies that overlap apart (only where they can stand), so a crowd spreads out instead of piling into
        one spot. Neighbors are found by cell, so it is not every enemy against every other (see _crowd)."""
        bodies = [e.body for e in self.enemies.values()]
        if len(bodies) < 2:
            return
        xs = np.array([b.x for b in bodies], np.float64)
        ys = np.array([b.y for b in bodies], np.float64)
        _crowd(xs, ys, np.array([b.z for b in bodies], np.float64),
               np.array([b.radius for b in bodies], np.float64), np.array([b.height for b in bodies], np.float64),
               np.array([-1 if b.span is None else b.span for b in bodies], np.int64),
               np.array([b.on_ground for b in bodies], np.bool_),
               np.array([e.ident for e in self.enemies.values()], np.int64), CROWD, CORNER_ARRAY,
               *world.move_arrays())
        for body, x, y in zip(bodies, xs.tolist(), ys.tolist()):
            body.x, body.y = x, y

    def shown_enemies(self):
        """[kind, x, y, z, angle, red, pose] of every enemy, as a ZombieView carries them."""
        kinds = enemy_kinds(self.game.level)
        return [(e.kind, e.body.x, e.body.y, e.body.z, e.body.angle, min(1.0, e.hit / HIT_FLASH),
                 enemy_pose(e, kinds[e.kind] if 0 <= e.kind < len(kinds) else None))
                for e in self.enemies.values()]


def enemy_pose(enemy, kind=None):
    """The pose an enemy (an EnemyState, of `kind`) is drawn in (see character.py): striking for STRIKE_SHOWN after an
    attack lands, winding up while it gets ready to (for its attack's windup), else as a player would be (walking or
    standing); each with how far through it the enemy is."""
    if enemy.struck > 0.0:
        return STRIKE + min(0.999, 1.0 - enemy.struck / STRIKE_SHOWN)
    if enemy.attack is not None:
        attacks = kind.attacks if kind is not None else ()
        windup = attacks[enemy.attack].windup if enemy.attack < len(attacks) else 0.0
        return WINDUP + (min(0.999, max(0.0, 1.0 - enemy.attack_left / windup)) if windup > 0.0 else 0.999)
    return pose(enemy.body.crouched, enemy.body.walked, enemy.body.walking)


def _row(rows, posed):
    """The row of rows ([action, step of PHASES], see _kind_look) showing pose `posed`."""
    action = min(len(ACTIONS) - 1, max(0, int(posed)))
    return int(rows[action, min(PHASES - 1, max(0, int((posed - action) * PHASES)))])


@njit(cache=True)
def _crowd(xs, ys, zs, radius, height, span, grounded, ident, share, corners, blocked, wall_on, span_on, floor_plane,
           ceil_plane, barrier, team, has_barriers, pane_block, mover_block):
    """ZombieRound.crowd, compiled: push the bodies (xs, ys moved in place) that overlap apart, by `share` of the
    overlap between them, each only where it can stand (span -1 for none; the rest as World.move_arrays gives them).
    The bodies are put in cells by where they start; the cells are gone through in the order their first body comes,
    each body in one against those in it and the eight around with a higher ident, as they stand by then."""
    n = xs.shape[0]
    cx = np.empty(n, np.int64)
    cy = np.empty(n, np.int64)
    for i in range(n):
        cx[i], cy[i] = int(math.floor(xs[i])), int(math.floor(ys[i]))
    x0, y0 = cx.min() - 1, cy.min() - 1                      # a grid of the cells they are in, with a border
    rows = cy.max() + 2 - y0
    cells = (cx.max() + 2 - x0) * rows
    cell = (cx - x0) * rows + (cy - y0)
    count = np.zeros(cells + 1, np.int64)
    for i in range(n):
        count[cell[i] + 1] += 1
    start = np.cumsum(count)                                 # the bodies in cell c: members[start[c]:start[c + 1]]
    fill = start[:-1].copy()
    members = np.empty(n, np.int64)
    order = np.empty(n, np.int64)                            # the cells in the order their first body comes
    cells_seen = 0
    for i in range(n):
        c = cell[i]
        if fill[c] == start[c]:
            order[cells_seen] = c
            cells_seen += 1
        members[fill[c]] = i
        fill[c] += 1
    for k in range(cells_seen):
        c = order[k]
        for m in range(start[c], start[c + 1]):
            a = members[m]
            for ox in range(-1, 2):
                for oy in range(-1, 2):
                    near = c + ox * rows + oy
                    for mb in range(start[near], start[near + 1]):
                        b = members[mb]
                        if ident[b] <= ident[a] or abs(zs[a] - zs[b]) > 0.5:
                            continue
                        dx, dy = xs[b] - xs[a], ys[b] - ys[a]
                        distance = math.hypot(dx, dy)
                        overlap = radius[a] + radius[b] - distance
                        if overlap <= 0:
                            continue
                        if distance < 1e-6:
                            dx, dy, distance = 1.0, 0.0, 1.0
                        push = overlap * share / 2
                        for body, sign in ((a, -1.0), (b, 1.0)):
                            nx, ny = xs[body] + sign * dx / distance * push, ys[body] + sign * dy / distance * push
                            if _can_stand(nx, ny, zs[body], span[body], grounded[body], height[body], corners,
                                          blocked, wall_on, span_on, floor_plane, ceil_plane, barrier, team,
                                          has_barriers, pane_block, mover_block):
                                xs[body], ys[body] = nx, ny
