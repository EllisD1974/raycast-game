"""Map data and file format, shared by the game (main.py) and the editor (map_editor.py).

A map is a set of same-sized grids ("layers"), one value per cell. A map has one or more
*floors*, named by you ("Ground", "Mezzanine", ...), stacked from the bottom up. Floor 0 (the
ground floor) is open in every cell that is not a wall. Every higher floor exists only in the
cells where you give it a room; between two floors lies solid material (the floor slab).

    walls         tile id of a solid wall; 0 = open space. Which floors of the cell it fills is
                  up to wall_floors (or, for older walls, wall_floor).
    wall_h        height of that wall above the lowest floor beside it; 0 = full height, up to
                  the ceiling. A positive height shorter than the room makes a short wall you can
                  see over. Like walls, it is shared by every floor.
    wall_floor    the lowest floor the wall reaches. Only a wall from the ground floor can be short
                  or see-through.
    wall_floors   the floors the wall fills, as bits (bit N: floor N), so a wall painted on floor 1
                  stands from floor 1's floor up to floor 2's floor and leaves floor 2 free for a
                  room over it. 0 (walls from older maps) = floor wall_floor and every floor above
                  it. A wall painted in the editor fills only the floor being edited; painting the
                  same cell on another floor adds that floor.
    wall_ceil     the ceiling over a wall that is not full height (a short or see-through wall);
                  0 = automatic: the highest ceiling of the open cells beside it.

    per floor (floor 0's grids have plain names; floor N's names end in N + 1, e.g. floor_h2):
    floor_h       floor height
    ceil_h        ceiling height
    floor_tex     tile id of the floor (also the riser of steps up to it)
    ceil_tex      tile id of the ceiling (also the drop where a ceiling gets lower); SKY (0) for open sky: no
                  ceiling is drawn there, only the sky, and above it there is only more sky (the ceiling's height
                  still stops jumps and bullets)
    ramp          0 = none, else the direction the floor rises: 1 east, 2 west, 3 south, 4 north
    site          0 = none, else the bomb site the floor belongs to (bomb defusal): 1 A, 2 B. The bomb can be
                  planted standing on it. 3 (HILL_SITE): the capture point of King of the Hill. 4 / 5
                  (BARRIER_SITES, ground floor only): a barrier only team 1 / team 2, and its bullets, get through
                  (spawn protection; see world.World). 6 (CLIMB_SITE, zombies): enemies standing on it may climb up
                  onto a floor beside it too high to step onto: a wall's top, a ledge, a window up the side of a
                  building (see pathing.py; Enemy.climb_speed).

Entities (items in the world) are not a grid: the level keeps a list of them, each with a position,
the floor it stands on, a sprite tile, what happens when the player touches it and how it behaves
afterwards (see Entity). They are saved under "entities" in the map file.

A higher floor has a room in a cell where its ceil_h > floor_h (the default 0 / 0 means none).
Floors must be in height order: where several floors have a room in the same cell, each floor
must start at or above the ceiling of the one below it.
Tile ids are 1-based atlas positions, read row by row (id 1 is the top-left tile).

Ramps: a run of ramp cells in a row slopes smoothly from the floor height of the cell just
before the run to the floor height of the cell just after it, whatever its length. A ramp that
climbs to a higher floor ends in a cell whose *lower* floor is raised to that height; that cell
touches a neighboring cell's room on the higher floor, which is how you step across.
"""
import json
import math
import os
from dataclasses import asdict, dataclass, field, replace

from constants import MAX_TILE, PLAYER_HEIGHT
from sound import NAME as SOUND_NAME

MAP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "maps", "map.json")
FORMAT_VERSION = 7
MAX_NAME_LENGTH = 24
MIN_WALL_GAP = 0.05             # a wall this close to the ceiling is just a full-height wall

SPAN_LAYERS = ("floor_tex", "ceil_tex", "floor_h", "ceil_h", "ramp", "site")
SKY = 0                                                         # the ceil_tex of open sky (tile ids start at 1)
SITE_NAMES = {1: "A", 2: "B", 3: "Hill", 4: "Barrier 1", 5: "Barrier 2", 6: "Climb"}   # site layer values (0: none)
BOMB_SITES = (1, 2)                                             # ... where the bomb can be planted
HILL_SITE = 3                                                   # ... King of the Hill's capture point
BARRIER_SITES = {4: 1, 5: 2}                                    # ... and barriers: value -> the team they let through
CLIMB_SITE = 6                                                  # ... and where enemies may climb up from
SIDES = "nesw"                                                  # the four sides of a cell: north, east, south, west
SIDE_LAYERS = tuple(f"side_{side}" for side in SIDES)           # a wall's own texture on one side (0: the wall's tile)
# The heights above the wall's base that a side's own texture covers, from and to (to 0: up to the top).
SIDE_BAND_LAYERS = tuple(f"side_{side}_{end}" for side in SIDES for end in ("from", "to"))
SHARED_LAYERS = ("walls", "wall_h", "wall_ceil", "wall_floor", "wall_floors") + SIDE_LAYERS + SIDE_BAND_LAYERS  # one grid for all floors
SIDE_VECTORS = {"n": (0, -1), "e": (1, 0), "s": (0, 1), "w": (-1, 0)}  # which way each side faces on the map
WALL_LABELS = {"": "Free standing", "n": "North wall", "e": "East wall", "s": "South wall", "w": "West wall"}
MAX_ELEVATION = 8.0             # furthest a placed item may be raised or lowered from where its settings put it
WALL_GAP = 0.04                 # how far in front of a wall's face an item hung on it is, in cells
EDIT_LAYERS = ("walls",) + SPAN_LAYERS + ("wall_h",)            # what the editor lets you switch between
RAMP_DIRS = {1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}      # id -> (dx, dy) the floor rises toward
SOLID_OUTSIDE = 1       # walls value reported outside the grid: a wall

_GROUND_DEFAULTS = {"walls": 0, "wall_h": 0.0, "wall_ceil": 0.0, "wall_floor": 0, "wall_floors": 0, "floor_tex": 5, "ceil_tex": 6,
                    "floor_h": 0.0, "ceil_h": 1.0, "ramp": 0, "site": 0, **{name: 0 for name in SIDE_LAYERS},
                    **{name: 0.0 for name in SIDE_BAND_LAYERS}}
_UPPER_DEFAULTS = {"floor_tex": 3, "ceil_tex": 6, "floor_h": 0.0, "ceil_h": 0.0, "ramp": 0, "site": 0}


ENTITY_MODES = ("once", "respawn", "persistent", "scenery")
PREFAB_FIELDS = ("tile", "tiles_across", "tiles_down", "mode", "effect", "amount", "respawn", "size", "lift", "item", "gun", "ammo", "price", "use_key",
                 "shown", "emits", "emits_override", "emits_offset_x", "emits_offset_y", "emits_offset_z", "light",
                 "counter", "box_guns", "box_spin", "box_wait", "punch_levels", "punch_repeat", "glow",
                 "color", "hue", "tint_r", "tint_g", "tint_b", "shootable", "target_health", "target_weapons",
                 "damaged_effects", "damaged_stack")
ENTITY_EFFECTS = ("none", "score", "health", "money", "item", "gun", "ammo", "throwable", "counter", "next_round",
                  "box", "punch", "juggernaut", "quick_revive", "double_tap", "fast_hands")
PERKS = ("juggernaut", "quick_revive", "double_tap", "fast_hands")     # the effects that give a perk (see Entity)
PERK_TILES = {"juggernaut": 64, "quick_revive": 65, "double_tap": 66, "fast_hands": 67}   # each perk's HUD icon
                                                # by default: its atlas tile (make_atlas.py). MapSettings.<perk>_tile
MODE_LABELS = {"once": "Pick up once", "respawn": "Respawns", "persistent": "Stays", "scenery": "Scenery"}
EFFECT_LABELS = {"none": "None", "score": "Score", "health": "Health", "money": "Money", "item": "Inventory item",
                 "gun": "Give a gun", "ammo": "Give ammo", "throwable": "Give throwables",
                 "counter": "Add to a counter", "next_round": "Next round",
                 "box": "Mystery box",
                 "punch": "Mo-powa-baby o punch", "juggernaut": "Juggernaut",
                 "quick_revive": "Quick revive", "double_tap": "Double tap",
                 "fast_hands": "Fast hands"}
MAX_SPRITE_TILES = 8                            # most atlas tiles an item's picture may be across or down
MAX_BOX_GUNS = 32                               # guns a mystery box may choose from
BOX_SPIN = (0.5, 60.0)                          # a mystery box's spin time, seconds: (lowest, highest)
BOX_WAIT = (1.0, 600.0)                         # ... and how long its gun waits to be taken
POWA_STATS = {                                  # a gun's settings the mo-powa-baby o punch boosts: (lowest, highest,
    "damage": (0.0, 10000.0, float, 1),         # type, 1 if a boost raises it or -1 if it lowers it)
    "fire_rate": (0.1, 100.0, float, 1),
    "mag_size": (1, 1000, int, 1),
    "start_ammo": (0, 100000, int, 1),
    "reload_time": (0.0, 60.0, float, -1),
    "spread": (0.0, 45.0, float, -1),
    "reach": (0.2, 10.0, float, 1),
    "blast_mult": (0.0, 1000.0, float, 1),
}
POWA_BOOST = (0.0, 1000.0)                      # a gun's mo-powa boost, percent: (lowest, highest)
SCOPE_ZOOM = (1.5, 20.0)                        # how many times a gun's scope magnifies the view: (lowest, highest)
ZONE_MULT = (0.0, 100.0)                        # a gun's head and legs damage multipliers: (lowest, highest)
MAX_POWA_LEVELS = 10                            # the most levels a mo-powa-baby o punch may list (the first too)
MAX_REPEAT_LEVEL = 99                           # ... and the highest a gun goes when its last level repeats
POWA_PURPLE = (150, 60, 230)                    # the purple a punched gun turns toward (mopowa.POWA_COLOR)
LEVEL_TINTS = ((255, 150, 40), (230, 40, 50), (40, 200, 255), (80, 230, 90), (255, 230, 60), (255, 90, 200))
                                                # what a mo-powa punch's new levels turn a gun toward, in turn
GUN_MODES = ("single", "semi", "auto")
GUN_MODE_LABELS = {"single": "Single shot", "semi": "Semi-auto", "auto": "Full auto"}
SHOT_TYPES = ("single", "multi", "projectile", "melee")
SHOT_LABELS = {"single": "Single bullet", "multi": "Multi bullet", "projectile": "Projectile", "melee": "Melee (swing)"}
MIN_AMBIENT = 0.02                              # the darkest a map can be made
EFFECT_KINDS = ("burst", "stream")
EFFECT_COLORS = ("original", "hue", "rgb")
EFFECT_COLOR_LABELS = {"original": "Original", "hue": "Hue shift", "rgb": "RGB tint"}
EFFECT_AIMS = ("auto", "custom")
EFFECT_AIM_LABELS = {"auto": "Automatic", "custom": "Custom"}
EFFECT_KIND_LABELS = {"burst": "Burst", "stream": "Stream"}
MAX_HIT_NAMES = 8                               # effects (and lights) an ammo type plays for one kind of hit
MAX_NAME = 24                                   # longest name of an item, gun or particle effect
ANIMATION_KINDS = ("float", "rotate")
ANIMATION_LABELS = {"float": "Float", "rotate": "Rotate"}


MAX_SPAWN_ORDER = 99
T_TEAM, CT_TEAM = 1, 2                          # bomb defusal: team 1 attacks (plants), team 2 defends (defuses)
TEAM_NAMES = {T_TEAM: "T", CT_TEAM: "CT"}
TEAM_TITLES = {T_TEAM: "Terrorists", CT_TEAM: "Counter-Terrorists"}
SPAWN_TEAMS = (0, T_TEAM, CT_TEAM)
SPAWN_TEAM_LABELS = {0: "Any team", T_TEAM: "T", CT_TEAM: "CT"}
ENEMY_SPAWN = 3                                 # a spawner's team for where enemies come in (zombies), never players
SPAWNER_TEAMS = SPAWN_TEAMS + (ENEMY_SPAWN,)
KOTH_NAMES = {T_TEAM: "RED", CT_TEAM: "BLU"}    # King of the Hill: team 1 is RED, team 2 BLU (as in Team Fortress 2)


@dataclass
class Spawner:
    """A place players come into the game at (joining, after being knocked out, after a map reload).

    x, y     position on the map, in cells (the middle of a cell is .5); span is the floor it stands on
    angle    the way a player there faces, radians (0 faces +x)
    order    which spawners are used first: every player comes in at a spawner of the lowest order that has
             one not yet used in this round, picked at random among those; when all have been used the round
             starts over (see game.SpawnOrder). A map without spawners uses its start instead.
    team     0: anyone comes in here; T_TEAM / CT_TEAM: in a mode with teams, only that team's players (and a
             team with no spawn points of its own uses the others); ENEMY_SPAWN: enemies come in here (zombies),
             players never do
    door     zombies: the name of a Door that has to be open before enemies come in here ("" for always), so the
             rooms behind a door only fill with enemies once the players have opened it
    name     what triggers call it ("" for nothing): the "enable_spawner" and "disable_spawner" actions turn every
             spawn point of that name on or off, so several can share one and go together
    enabled  whether it is on when a game starts; one that is off is not used (by players or enemies) until a
             trigger turns it on"""
    x: float
    y: float
    span: int = 0
    angle: float = 0.0
    order: int = 0
    team: int = 0
    door: str = ""
    name: str = ""
    enabled: bool = True

    @classmethod
    def from_dict(cls, data):
        team = data.get("team", 0)
        return cls(float(data["x"]), float(data["y"]), max(0, int(data.get("span", 0))),
                   float(data.get("angle", 0.0)), max(0, min(MAX_SPAWN_ORDER, int(data.get("order", 0)))),
                   team if team in SPAWNER_TEAMS else 0, str(data.get("door", ""))[:MAX_NAME],
                   str(data.get("name", ""))[:MAX_NAME], bool(data.get("enabled", True)))


DOOR_TILE = 2                                   # the atlas's wood (make_atlas.py): what a door looks like by default
MAX_DOORS = 64
MAX_DOOR_SIZE = 32                              # cells a door may span across or down


@dataclass
class Door:
    """A door in zombies mode: a rectangle of cells (x, y, width by height) that is a wall on its floor while it is
    closed, stopping players, enemies and bullets alike, and open cells once it is opened. It opens for good (until a
    new game) when a player buys it, pressing the use key (E) beside it, or when a trigger opens it.

    floor          the floor it stands on (the one it was placed on in the editor); the floors above and below
                   its cells stay as they are
    all_floors     instead a wall filling every floor of its cells

    name           what it is called (spawners and triggers name it)
    tile           the atlas tile it is drawn with while closed
    buyable        whether players can open it themselves; if not, only a trigger can
    cost, cost_kind   what opening it costs: money, score, or free
    prompt         what the HUD says it is ("" for "the door")
    tall           how tall it is: 0 for a wall up to the ceiling of its floor; above 0, a panel that high, which can
                   be seen (not climbed or shot) over (on the ground floor only: on a higher floor, or filling every
                   floor, a door is always a wall up to the ceiling)
    open_at_start  open when a game starts (a trigger may close it)
    kind           the DoorKind it is placed from ("" for its own settings): its tile, buyable, cost, cost_kind,
                   prompt and tall come from that type

    Doors that touch (side by side or corner to corner, on a floor they share) are one door (Level.door_groups):
    opening one opens them all, and the first of them in the map's list says whether players can open it, what it
    costs and what it is called."""
    name: str = "Door"
    x: int = 0
    y: int = 0
    width: int = 1
    height: int = 1
    tile: int = DOOR_TILE
    buyable: bool = True
    cost: float = 750.0
    cost_kind: str = "money"
    prompt: str = ""
    open_at_start: bool = False
    tall: float = 0.0
    kind: str = ""
    floor: int = 0
    all_floors: bool = False

    def cells(self):
        return [(x, y) for y in range(self.y, self.y + self.height) for x in range(self.x, self.x + self.width)]

    def on_floor(self, floor):
        """True if the door is (a wall) on `floor` of its cells."""
        return self.all_floors or self.floor == floor

    def shares_floor(self, other):
        return self.all_floors or other.all_floors or self.floor == other.floor

    def label(self):
        return self.prompt or "the door"

    @classmethod
    def from_dict(cls, data):
        def size(key):
            value = data.get(key, 1)
            return max(1, min(MAX_DOOR_SIZE, int(value))) if isinstance(value, (int, float)) else 1
        cost = data.get("cost", 750.0)
        return cls(str(data.get("name", ""))[:MAX_NAME] or "Door", max(0, int(data["x"])), max(0, int(data["y"])),
                   size("width"), size("height"), max(0, min(MAX_TILE, int(data.get("tile", DOOR_TILE)))),
                   bool(data.get("buyable", True)),
                   max(0.0, min(1000000.0, float(cost))) if isinstance(cost, (int, float)) else 750.0,
                   data.get("cost_kind") if data.get("cost_kind") in ("free", "money", "score") else "money",
                   str(data.get("prompt", ""))[:MAX_NAME * 2], bool(data.get("open_at_start", False)),
                   read_tall(data.get("tall")), str(data.get("kind", ""))[:MAX_NAME],
                   max(0, int(data.get("floor", 0))) if isinstance(data.get("floor", 0), (int, float)) else 0,
                   bool(data.get("all_floors", False)))


MAX_TALL = 8.0                                  # the tallest a door or barricade can be made (0: to the ceiling)


def read_tall(value):
    """A door's or barricade's height from a file: 0 (to the ceiling) up to MAX_TALL."""
    return max(0.0, min(MAX_TALL, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) \
        else 0.0


DOOR_KIND_FIELDS = ("tile", "buyable", "cost", "cost_kind", "prompt", "tall")


@dataclass
class DoorKind:
    """A saved door (a type of door): a name and the settings of a Door that are not its place or own name. Doors
    placed from it (Door.kind) take its settings (Level.apply_door_kinds), so changing it changes them all; it can be
    brought into another map with the editor's Import."""
    name: str = "Door"
    tile: int = DOOR_TILE
    buyable: bool = True
    cost: float = 750.0
    cost_kind: str = "money"
    prompt: str = ""
    tall: float = 0.0

    def clone(self):
        return replace(self)

    @classmethod
    def from_door(cls, name, door):
        return cls(name, **{key: getattr(door, key) for key in DOOR_KIND_FIELDS})

    @classmethod
    def from_dict(cls, data):
        settings = Door.from_dict(dict(data, x=0, y=0, name="x"))
        return cls.from_door(str(data.get("name", ""))[:MAX_NAME] or "Door", settings)


ATTACK_KINDS = ("melee",)
ATTACK_KIND_LABELS = {"melee": "Melee (swing / bite)"}
ENEMY_PATHING = ("sticky", "nearest")
ENEMY_PATHING_LABELS = {"sticky": "Nearest player, sticky", "nearest": "Nearest player"}
MAX_ATTACKS = 4                                 # attacks an enemy kind may have
MAX_ENEMIES = 32                                # enemy kinds a map may define
# Enemy and attack numbers: (lowest, highest).
ENEMY_NUMBERS = {"health": (1.0, 100000.0), "speed": (0.1, 12.0), "height": (0.2, 3.0), "radius": (0.1, 1.0),
                 "switch_margin": (0.0, 50.0), "switch_delay": (0.0, 30.0), "kill_reward": (0.0, 1000000.0),
                 "hit_reward": (0.0, 1000000.0), "break_rate": (0.1, 60.0), "max_per_round": (0.0, 10000.0),
                 "climb_speed": (0.0, 12.0), "head_mult": (0.0, 100.0), "head_kill_reward": (0.0, 1000000.0)}
ATTACK_NUMBERS = {"damage": (0.0, 100000.0), "range": (0.05, 10.0), "windup": (0.0, 10.0), "cooldown": (0.0, 60.0)}


def clamped_numbers(cls, data, ranges):
    """{field: value} of `ranges`' fields read from `data`, each held between its (lowest, highest), and the class's
    default where it is missing or not a number."""
    base = cls()
    out = {}
    for key, (low, high) in ranges.items():
        try:
            out[key] = max(low, min(high, float(data.get(key, getattr(base, key)))))
        except (TypeError, ValueError):
            out[key] = getattr(base, key)
    return out


@dataclass
class Attack:
    """One of an enemy's attacks (Enemy.attacks).

    kind      melee: a swing of the arms or a bite at whoever it chases, once they are within `range`
    damage    health it takes off the player it lands on
    range     cells between the enemy's body and the player's (edge to edge) it reaches across
    windup    seconds from starting the attack to it landing: a player who gets out of range by then is missed
    cooldown  seconds after an attack lands (or misses) before the next can start"""
    kind: str = "melee"
    damage: float = 25.0
    range: float = 0.5
    windup: float = 0.4
    cooldown: float = 1.0

    @classmethod
    def from_dict(cls, data):
        return cls(kind=data.get("kind") if data.get("kind") in ATTACK_KINDS else "melee",
                   **clamped_numbers(cls, data, ATTACK_NUMBERS))


DEFAULT_ENEMY_COLOR = (150, 210, 140)           # a sickly green
DEFAULT_ENEMY_SHEET = "zombie"                  # assets/zombie.png (character.sheet_names)


@dataclass
class Enemy:
    """A kind of enemy a map defines (zombies mode). They come in at Spawners of team ENEMY_SPAWN.

    name           what it is called
    health         health in the first round (later rounds multiply it: MapSettings.zombie_health)
    speed          walking speed, cells per second (a player walks at 3)
    height, radius the size of its body: what bullets strike and what has to fit under a ceiling
    attacks        what it does to a player it reaches (Attack); the first that is ready is used
    pathing        who it chases: nearest: whichever standing player is nearest along the way, at every moment;
                   sticky: the same, but it keeps chasing the one it has unless another is nearer by more than
                   switch_margin cells for switch_delay seconds (two players walking past each other do not
                   make it turn back and forth)
    kill_reward, hit_reward   money for the player who kills it, and for each bullet or blast of theirs that hurts it
    head_mult, head_kill_reward   on a map with hit zones (MapSettings.hit_zones): what a bullet striking its head
                   does is multiplied by this as well as by the gun's own head_mult (below 1: a helmeted kind), and
                   a kill by a shot to the head earns head_kill_reward instead of kill_reward
    break_rate     seconds it takes to tear one board off a barricade
    climb_speed    cells per second it climbs up a wall where the map lets enemies climb (the site layer's
                   CLIMB_SITE cells); 0 for a kind that never climbs
    color          [red, green, blue] 0-255 its picture is tinted with (white: as drawn)
    sheet          the sprite sheet it is drawn from: the name of a picture in assets/ laid out like character.png
                   (character.sheet_names), or "" for the players' own character in a green shirt
    weight         a curve (see curve_at) of round -> how likely each enemy coming in is to be this kind, against the
                   other kinds' weights that round: 0 for none (a tough kind can start at 0 and only rise later)
    max_per_round  at most this many of it in one round (0: no limit)
    in_waves       whether the rounds send it (by its weight); if not, it only comes when a trigger sends it
                   ("Send enemies now"), as a boss or an ambush does
    death_effects, death_lights
                   names of the map's particle effects and lights played where one of it dies (killed, or by a nuke),
                   at the middle of its body, the effects sprayed away from whoever killed it (up when no one did):
                   a burst of blood, say
    death_sound    the sound played there ("" for none)"""
    name: str = "Zombie"
    health: float = 100.0
    speed: float = 1.8
    height: float = 0.8
    radius: float = 0.25
    attacks: list = field(default_factory=lambda: [Attack()])
    pathing: str = "sticky"
    switch_margin: float = 3.0
    switch_delay: float = 1.5
    kill_reward: float = 60.0
    hit_reward: float = 10.0
    head_mult: float = 1.0
    head_kill_reward: float = 100.0
    break_rate: float = 1.0
    climb_speed: float = 1.0
    color: list = field(default_factory=lambda: list(DEFAULT_ENEMY_COLOR))
    sheet: str = DEFAULT_ENEMY_SHEET
    weight: list = field(default_factory=lambda: [[1, 1.0]])
    max_per_round: float = 0.0
    in_waves: bool = True
    death_effects: tuple = ()
    death_lights: tuple = ()
    death_sound: str = ""

    def clone(self):
        return replace(self, attacks=[replace(a) for a in self.attacks], color=list(self.color),
                       weight=[list(p) for p in self.weight])

    @classmethod
    def from_dict(cls, data):
        attacks, color = data.get("attacks"), data.get("color")

        def names(key):
            value = data.get(key)
            return tuple(n[:MAX_NAME] for n in value if isinstance(n, str) and n)[:MAX_HIT_NAMES] \
                if isinstance(value, (list, tuple)) else ()
        good_color = (isinstance(color, list) and len(color) == 3
                      and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in color))
        return cls(name=str(data.get("name", ""))[:MAX_NAME] or "Zombie",
                   attacks=[Attack.from_dict(a) for a in attacks if isinstance(a, dict)][:MAX_ATTACKS]
                   if isinstance(attacks, list) else [Attack()],
                   pathing=data.get("pathing") if data.get("pathing") in ENEMY_PATHING else "sticky",
                   color=[max(0, min(255, int(c))) for c in color] if good_color else list(DEFAULT_ENEMY_COLOR),
                   sheet=str(data.get("sheet", DEFAULT_ENEMY_SHEET))[:MAX_NAME],
                   weight=read_curve(data.get("weight"), [[1, 1.0]], *CURVE_LIMITS["weight"]),
                   in_waves=bool(data.get("in_waves", True)),
                   death_effects=names("death_effects"), death_lights=names("death_lights"),
                   death_sound=str(data.get("death_sound", ""))[:MAX_NAME],
                   **clamped_numbers(cls, data, ENEMY_NUMBERS))


# --------------------------------------------------------------------------- zombies: interact points and triggers

MAX_INTERACTS = 64
MAX_TRIGGERS = 128
MAX_COUNTERS = 32
MAX_CONDITIONS = 8
MAX_ACTIONS = 16
MAX_TEXT = 60                                   # characters in a trigger's message or an event's name


def text_field(data, key, default="", length=MAX_NAME):
    value = data.get(key, default)
    return str(value)[:length] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else default


def number_field(data, key, default, low, high):
    value = data.get(key, default)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return default
    return max(low, min(high, float(value)))


@dataclass
class Interact:
    """A place in zombies mode a player uses by pressing the use key (E) beside it: a button, a lever, a generator.
    Using it fires the event "used:<name>" for triggers (see Trigger).

    x, y, span    where it is (the middle of a cell, on floor span)
    prompt        what the HUD calls it ("Press E to <prompt>"; "" for "use <name>")
    cost, cost_kind   what using it costs: money, score, or free
    needs, needs_amount   an inventory item the player must carry that many of to use it ("" for none) ...
    consume       ... taken from them when they do
    once          it can be used once a game (it then disappears)
    tile, size    the atlas tile it is drawn with (-1 for nothing), and how big, in cells"""
    name: str = "Button"
    x: float = 0.5
    y: float = 0.5
    span: int = 0
    prompt: str = ""
    cost: float = 0.0
    cost_kind: str = "free"
    needs: str = ""
    needs_amount: float = 1.0
    consume: bool = True
    once: bool = False
    tile: int = -1
    size: float = 0.5

    def label(self):
        return self.prompt or f"use {self.name}"

    @classmethod
    def from_dict(cls, data):
        return cls(text_field(data, "name", "Button") or "Button", float(data["x"]), float(data["y"]),
                   max(0, int(data.get("span", 0))), text_field(data, "prompt", "", MAX_TEXT),
                   number_field(data, "cost", 0.0, 0.0, 1000000.0),
                   data.get("cost_kind") if data.get("cost_kind") in ("free", "money", "score") else "free",
                   text_field(data, "needs"), number_field(data, "needs_amount", 1.0, 1.0, 1000.0),
                   bool(data.get("consume", True)), bool(data.get("once", False)),
                   int(number_field(data, "tile", -1, -1, MAX_TILE)), number_field(data, "size", 0.5, 0.1, 3.0))


@dataclass
class Counter:
    """A number zombies mode keeps through a game, that triggers add to and test (fuses found, switches on).

    start      what it is when a game starts
    goal       what it is counting up to (0: none), shown as "label 2/4"
    show       whether the HUD shows it
    label      what the HUD calls it ("" for its name)"""
    name: str = "Counter"
    start: float = 0.0
    goal: float = 0.0
    show: bool = True
    label: str = ""

    @classmethod
    def from_dict(cls, data):
        return cls(text_field(data, "name", "Counter") or "Counter", number_field(data, "start", 0.0, -1e6, 1e6),
                   number_field(data, "goal", 0.0, 0.0, 1e6), bool(data.get("show", True)),
                   text_field(data, "label", "", MAX_TEXT))


CONDITION_KINDS = ("counter_at_least", "counter_below", "round_at_least", "player_has", "team_has", "door_open",
                   "door_closed", "target_destroyed", "target_intact", "target_health_below", "player_has_gun")
CONDITION_LABELS = {"counter_at_least": "Counter at least", "counter_below": "Counter below",
                    "round_at_least": "Round at least", "player_has": "The player carries",
                    "team_has": "The team carries", "door_open": "Door open", "door_closed": "Door closed",
                    "target_destroyed": "Target destroyed", "target_intact": "Target not destroyed",
                    "target_health_below": "Target's health below", "player_has_gun": "The player carries a gun"}


@dataclass
class Condition:
    """One of a trigger's conditions: kind (CONDITION_KINDS) about `name` (a counter, an inventory item, a door, a
    target or a gun) and `amount` (the number reached, round, how many of the item, or a target's health)."""
    kind: str = "counter_at_least"
    name: str = ""
    amount: float = 1.0

    @classmethod
    def from_dict(cls, data):
        return cls(data.get("kind") if data.get("kind") in CONDITION_KINDS else "counter_at_least",
                   text_field(data, "name"), number_field(data, "amount", 1.0, -1e6, 1e6))


ACTION_KINDS = ("open_door", "close_door", "add_counter", "set_counter", "give_money", "give_score", "give_item",
                "take_item", "message", "effect", "light", "spawn_enemies", "next_round", "event", "win",
                "damage_target", "repair_target", "remove_target", "give_gun", "take_gun", "give_throwable",
                "take_throwable", "give_ammo", "give_health", "explode", "remove_item", "remove_target_cell", "enable_spawner",
                "disable_spawner")
ACTION_LABELS = {"open_door": "Open a door", "close_door": "Close a door", "add_counter": "Add to a counter",
                 "set_counter": "Set a counter", "give_money": "Give money", "give_score": "Give score",
                 "give_item": "Give an item", "take_item": "Take an item", "message": "Show a message",
                 "effect": "Play an effect", "light": "Flash a light", "spawn_enemies": "Send enemies now",
                 "next_round": "Skip to the next round",
                 "event": "Fire an event", "win": "Win the game", "damage_target": "Damage a target",
                 "repair_target": "Repair a target", "remove_target": "Remove a target", "give_gun": "Give a gun",
                 "take_gun": "Take a gun", "give_throwable": "Give throwables", "take_throwable": "Take throwables",
                 "give_ammo": "Give ammo", "give_health": "Give health", "explode": "Make an explosion",
                 "remove_item": "Remove the item shot",
                 "remove_target_cell": "Remove the target cell shot", "enable_spawner": "Turn spawn points on",
                 "disable_spawner": "Turn spawn points off"}
SHOT_ITEM = "@shot"                             # Action.at: the shootable item whose strike set the trigger off
SHOT_SPOT = "@hit"                              # Action.at: where the bullet or swing that set the trigger off struck
ACTION_WHO = ("player", "everyone")
EXPLODE_HURTS = ("everyone", "enemies", "players", "nobody")       # who an explosion action hurts and throws
EXPLODE_HURTS_LABELS = {"everyone": "Everyone in reach", "enemies": "Only enemies", "players": "Only players",
                        "nobody": "Nobody (only looks)"}
EXPLODE_NUMBERS = {"radius": (0.1, 20.0), "knockback": (0.0, 50.0)}
ACTION_WHO_LABELS = {"player": "The player who set it off", "everyone": "Everyone"}


@dataclass
class Action:
    """One of a trigger's actions (ACTION_KINDS): `name` is the door, counter, item, effect, light, kind of enemy
    ("" any), target, gun, throwable, ammo type ("" for every gun carried) or event it is about; `amount` how much
    (negative takes away; for a target, the damage, or the health a repair gives back, 0 for all of it; for
    throwables, 0 for as many as can be carried, or all of them taken; for ammo, spare rounds, 0 to fill every gun
    of that ammo type); `text` a message (or the winning one);
    `who` gets it: the player who set the trigger off, or everyone; for "enable_spawner" and "disable_spawner",
    `name` is the spawn points' (Spawner.name: every one of that name); `at` is the interact point or target an effect,
    light or explosion plays at ("" for where the player is; SHOT_ITEM for the shootable item that set the trigger
    off, see Entity.shootable; SHOT_SPOT for the spot the bullet or swing that set it off struck, a target or a
    shootable item). "remove_item" takes that item out of the map until a new game, and "remove_target_cell" the cell
    of the target that set it off that the shot struck (its walls erased there, as "remove_target" does all of them).

    An explosion ("explode") does `amount` damage at its center, fading to nothing at `radius` cells, and throws
    what it reaches at `knockback` cells a second at the center, as an exploding bullet does (walls shield); `hurts`
    says who it hurts (EXPLODE_HURTS); it plays the `effects` and flashes the `lights` (names) and plays `sound`
    ("" for the stock explosion)."""
    kind: str = "message"
    name: str = ""
    amount: float = 1.0
    text: str = ""
    who: str = "player"
    at: str = ""
    radius: float = 3.0
    knockback: float = 5.0
    hurts: str = "everyone"
    effects: tuple = ()
    lights: tuple = ()
    sound: str = ""

    def blast(self):
        """The explosion of an "explode" action, as the AmmoType an exploding bullet has (explosions.blast_results)."""
        return AmmoType(explodes=True, blast_radius=self.radius, blast_damage=max(0.0, self.amount),
                        knockback=self.knockback, explosion_effects=self.effects, explosion_lights=self.lights,
                        explosion_sound=self.sound)

    @classmethod
    def from_dict(cls, data):
        def names(key):
            value = data.get(key)
            return tuple(str(n)[:MAX_NAME] for n in value if isinstance(n, str) and n)[:MAX_HIT_NAMES] \
                if isinstance(value, list) else ()
        return cls(data.get("kind") if data.get("kind") in ACTION_KINDS else "message", text_field(data, "name"),
                   number_field(data, "amount", 1.0, -1e6, 1e6), text_field(data, "text", "", MAX_TEXT),
                   data.get("who") if data.get("who") in ACTION_WHO else "player", text_field(data, "at"),
                   *(number_field(data, key, getattr(cls, key), low, high)
                     for key, (low, high) in EXPLODE_NUMBERS.items()),
                   data.get("hurts") if data.get("hurts") in EXPLODE_HURTS else "everyone",
                   names("effects"), names("lights"), sound_from(data.get("sound")))


@dataclass
class Trigger:
    """When the event `on` happens and every condition holds, run the actions in order (zombies mode). Events:
    "game_start", "round_start", "used:<interact>", "picked:<item>", "door:<door>" (opened), "counter:<counter>"
    (changed), "shot:<target>" (struck by a bullet or a swing), "destroyed:<target>" (its health ran out), or any
    name an "event" action fires. `once`: only the first time in a game."""
    name: str = "Trigger"
    on: str = "game_start"
    conditions: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    once: bool = False

    def clone(self):
        return replace(self, conditions=[replace(c) for c in self.conditions],
                       actions=[replace(a) for a in self.actions])

    @classmethod
    def from_dict(cls, data):
        conditions, actions = data.get("conditions"), data.get("actions")
        return cls(text_field(data, "name", "Trigger") or "Trigger", text_field(data, "on", "game_start", MAX_TEXT),
                   [Condition.from_dict(c) for c in conditions if isinstance(c, dict)][:MAX_CONDITIONS]
                   if isinstance(conditions, list) else [],
                   [Action.from_dict(a) for a in actions if isinstance(a, dict)][:MAX_ACTIONS]
                   if isinstance(actions, list) else [],
                   bool(data.get("once", False)))


MAX_TARGETS = 64
MAX_TARGET_CELLS = 1024                         # cells one target may have
MAX_TARGET_HEALTH = 1000000.0


@dataclass
class Target:
    """A group of cells in zombies mode that can be shot (a target): anything solid in one of its cells (a wall, a
    closed door, the floor or ceiling) struck by a bullet or a melee swing strikes the whole group. Each strike takes
    the bullet's damage off the group's health and fires "shot:<name>" for the triggers; when the health runs out the
    target is destroyed, which fires "destroyed:<name>" (once: a destroyed target is not struck again until a trigger
    repairs it or a new game starts). What being destroyed does is up to the triggers: their "remove_target" action
    takes its walls out of the map (Level.without_targets) until a new game, opening a door over its cells, a
    message...

    cells          [[x, y], ...] the cells it is made of, in any shape
    floor          the floor its cells are on (the one it was made on in the editor) ...
    all_floors     ... or every floor of them
    health         what it takes to destroy it (0: it is never destroyed, every strike only fires "shot:<name>")
    weapons        the names of the guns (and melee weapons) that can strike it (empty: any); a strike of any other,
                   or of no gun at all (a thrown thing), does nothing to it, not even its shot event
    damaged_effects  the particle Effects it sends out (from the middle of its cells, half way up its floor's
                   room) from the first strike that counts until it is destroyed, removed or repaired whole: smoke
                   from a damaged wall ...
    damaged_stack  ... once, or (true) once more for every strike that counts, on top of the others (up to
                   MAX_DAMAGE_STACK), each a little way from the last: thicker smoke the more it is hit"""
    name: str = "Target"
    cells: list = field(default_factory=list)
    floor: int = 0
    all_floors: bool = False
    health: float = 100.0
    weapons: tuple = ()
    damaged_effects: tuple = ()
    damaged_stack: bool = False

    def hurt_by(self, gun):
        """Whether a strike of the gun called `gun` ("" for none) counts on it."""
        return not self.weapons or gun in self.weapons

    def clone(self):
        return replace(self, cells=[list(c) for c in self.cells])

    def has(self, x, y, floor=None):
        """True if cell (x, y) is one of its cells, on `floor` (None: on any)."""
        return [x, y] in self.cells and (floor is None or self.on_floor(floor))

    def on_floor(self, floor):
        return self.all_floors or self.floor == floor

    def shares_floor(self, other):
        return self.all_floors or other.all_floors or self.floor == other.floor

    @classmethod
    def from_dict(cls, data):
        cells = data.get("cells")
        kept = []
        for cell in cells if isinstance(cells, list) else []:
            if (isinstance(cell, (list, tuple)) and len(cell) == 2
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in cell)):
                cell = [max(0, int(cell[0])), max(0, int(cell[1]))]
                if cell not in kept:
                    kept.append(cell)
        floor = data.get("floor", 0)
        return cls(text_field(data, "name", "Target") or "Target", kept[:MAX_TARGET_CELLS],
                   max(0, int(floor)) if isinstance(floor, (int, float)) and not isinstance(floor, bool) else 0,
                   bool(data.get("all_floors", False)),
                   number_field(data, "health", 100.0, 0.0, MAX_TARGET_HEALTH), weapon_names(data.get("weapons")),
                   damaged_effects_from(data), data.get("damaged_stack") is True)


MAX_DAMAGE_STACK = 16                           # the most times a stacking While damaged effect plays at once
MAX_DAMAGED_EFFECTS = 8                         # effects a target (or shootable item) may play while damaged


def damaged_effects_from(data):
    """A target's (or shootable item's) While damaged effects from a file: its list of effect names, or the one
    effect a map saved before there could be several names (damaged_effect)."""
    names = data.get("damaged_effects")
    if not isinstance(names, list):
        names = [data.get("damaged_effect")]
    return tuple(dict.fromkeys(str(n)[:MAX_NAME] for n in names if isinstance(n, str) and n))[:MAX_DAMAGED_EFFECTS]


MAX_TARGET_WEAPONS = 16                         # weapons a target (or shootable item) may be limited to


def weapon_names(value):
    """A target's weapons from a file: gun names, at most MAX_TARGET_WEAPONS, each once."""
    if not isinstance(value, list):
        return ()
    return tuple(dict.fromkeys(str(n)[:MAX_NAME] for n in value if isinstance(n, str) and n))[:MAX_TARGET_WEAPONS]


RAIL_TILE = 2                                   # the atlas's wood (make_atlas.py): what a railing looks like by default
MAX_RAILS = 4096                                # railing pieces a map may have
MAX_RAIL_KINDS = 32
MAX_RAIL_MIDDLES = 8                            # middle tiles a railing type may vary between
RAIL_HEIGHT = (0.05, 8.0)                       # how tall a railing may be: (lowest, highest)
RAIL_SIDES = ("h", "v")                         # a piece along the top of its cell, or along its left side


@dataclass
class RailKind:
    """A type of thin wall (a railing, a fence, a low glass screen): a flat picture standing on the edge between two
    cells, seen from both sides, that players and enemies cannot walk through (a railing no taller than a step they
    step over) and bullets and swings cannot pass unless `shoot_through`. Pieces of a type (Rail) that touch end to end
    on a floor, around corners too, are one railing: from either side, the piece at its left end shows `left`, the
    one at its right end `right`, and every piece between them one of `middle` (picked by where it is, so it stays
    the same). A railing of one piece shows `left`. Each picture fills its piece: a cell wide, `height` tall.

    left, right    atlas tiles (0-based) of the end pieces
    middle         atlas tiles of the pieces between, one or more (1 to MAX_RAIL_MIDDLES)
    height         how tall it stands above the floor, in cells
    shoot_through  bullets and swings pass it (it still stops walking)"""
    name: str = "Railing"
    left: int = RAIL_TILE
    right: int = RAIL_TILE
    middle: tuple = (RAIL_TILE,)
    height: float = 0.6
    shoot_through: bool = False

    def clone(self):
        return replace(self)

    def tile_at(self, x, y, side):
        """The middle tile of the piece at (x, y, side): one of `middle`, the same each time for that place."""
        middle = self.middle or (self.left,)
        return middle[(x * 73856093 ^ y * 19349663 ^ (side == "v")) % len(middle)]

    @classmethod
    def from_dict(cls, data):
        def tile(value, default):
            return max(0, min(MAX_TILE, int(value))) if isinstance(value, (int, float)) and not isinstance(
                value, bool) else default
        middle = data.get("middle")
        middle = tuple(tile(t, RAIL_TILE) for t in middle if isinstance(t, (int, float)) and not isinstance(t, bool)
                       )[:MAX_RAIL_MIDDLES] if isinstance(middle, list) else ()
        left = tile(data.get("left"), RAIL_TILE)
        return cls(text_field(data, "name", "Railing") or "Railing", left, tile(data.get("right"), left),
                   middle or (left,), number_field(data, "height", 0.6, *RAIL_HEIGHT),
                   bool(data.get("shoot_through", False)))


@dataclass
class Rail:
    """One piece of a thin wall (see RailKind): the edge it stands on, on floor `floor`, of the type `kind`.

    x, y, side   "h": the top (north) edge of cell (x, y), from map point (x, y) to (x + 1, y); "v": its left (west)
                 edge, from (x, y) to (x, y + 1). x runs to the map's width and y to its height, so the map's far
                 edges can have railings too"""
    x: int = 0
    y: int = 0
    side: str = "h"
    floor: int = 0
    kind: str = ""

    def ends(self):
        """Its two ends, as map points (x, y)."""
        return ((self.x, self.y), (self.x + 1, self.y) if self.side == "h" else (self.x, self.y + 1))

    def key(self):
        return (self.floor, self.x, self.y, self.side)

    @classmethod
    def from_dict(cls, data):
        def whole(key):
            value = data.get(key, 0)
            return max(0, int(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
        return cls(whole("x"), whole("y"), data.get("side") if data.get("side") in RAIL_SIDES else "h", whole("floor"),
                   text_field(data, "kind"))


def rail_fits(level, rail):
    """True if the piece's edge is on the map (the far edges count)."""
    if rail.side == "h":
        return 0 <= rail.x < level.width and 0 <= rail.y <= level.height
    return 0 <= rail.x <= level.width and 0 <= rail.y < level.height


def pickup_name(entity):
    """The name an item's pickup event is about ("picked:<name>"): its inventory item, else its prefab or own name."""
    if entity.effect == "item" and entity.item:
        return entity.item
    return entity.prefab or entity.name


REWARD_KINDS = ("money", "score")
REWARD_KIND_LABELS = {"money": "Money", "score": "Score"}
BARRICADE_TILE = 2                              # the atlas's wood (make_atlas.py): what boards look like by default
MAX_BARRICADE_BOARDS = 20
MAX_BARRICADE_STAGES = 12
BARRICADE_NUMBERS = {"repair_time": (0.1, 30.0), "reward": (0.0, 1000000.0), "reward_cap": (0.0, 1000000.0)}


@dataclass
class Barricade:
    """A boarded-up opening in zombies mode: an open cell (x, y) of a floor (`floor`: the ground floor, or a higher
    one where it has a room) that players can never walk through on that floor and enemies only once every board is
    torn off; the floors above and below it stay open. Enemies coming that way stop to tear the boards off; players
    rebuild them by holding the use key (E) beside it. Bullets and blasts go through it.

    Barricades in cells that touch (side by side or corner to corner) on the same floor are one barricade
    (Level.barricade_groups): torn down and rebuilt together,
    with the boards, rebuild time and reward of the first of them in the map's list; each cell shows its own
    pictures for how far the whole is torn down.

    boards       how many boards it has when whole
    repair_time  seconds of holding E to put one board back
    reward, reward_kind   what each board put back earns (money or score) ...
    reward_cap   ... up to this much per player per round (so a window cannot be farmed)
    tile         the atlas tile the boards are drawn with when it has no stages: a pane as tall as the share of
                 boards left
    stages       atlas tiles it is drawn with as it is torn down, whole first and most damaged last, each filling
                 the opening (give them transparent pixels where boards are missing, to see through the gaps).
                 The share of boards gone picks the stage (see stage_tile); it can only be walked through once
                 every board is gone, whatever the picture shows
    tall         how tall its boards are: 0 for up to the ceiling; above 0, that high (seen over, never climbed)"""
    x: int = 0
    y: int = 0
    boards: int = 6
    repair_time: float = 1.0
    reward: float = 10.0
    reward_kind: str = "money"
    reward_cap: float = 100.0
    tile: int = BARRICADE_TILE
    stages: list = field(default_factory=list)
    kind: str = ""                              # the BarricadeKind it is placed from ("" for its own settings)
    tall: float = 0.0
    floor: int = 0                              # the floor it stands on (its place, like x and y: not its type's)

    def stage_tile(self, left, boards=None):
        """The tile it shows with `left` of `boards` (its own, unless given: a group's) on, left above 0: with stages,
        the one for the share of boards torn off (all on: the first; one left: the last); without, its tile."""
        if not self.stages:
            return self.tile
        boards = max(1, self.boards if boards is None else boards)
        gone = max(0, boards - left)
        return self.stages[min(len(self.stages) - 1, gone * len(self.stages) // boards)]

    @classmethod
    def from_dict(cls, data):
        stages = data.get("stages")
        return cls(max(0, int(data["x"])), max(0, int(data["y"])),
                   boards=max(1, min(MAX_BARRICADE_BOARDS, int(data.get("boards", 6)))),
                   reward_kind=data.get("reward_kind") if data.get("reward_kind") in REWARD_KINDS else "money",
                   tile=max(0, min(MAX_TILE, int(data.get("tile", BARRICADE_TILE)))),
                   stages=read_stages(data.get("stages")), kind=str(data.get("kind", ""))[:MAX_NAME],
                   tall=read_tall(data.get("tall")),
                   floor=max(0, int(data.get("floor", 0))) if isinstance(data.get("floor", 0), (int, float)) else 0,
                   **clamped_numbers(cls, data, BARRICADE_NUMBERS))


def read_stages(stages):
    """A barricade's stage tiles from a file: atlas tile indices, at most MAX_BARRICADE_STAGES."""
    if not isinstance(stages, list):
        return []
    return [max(0, min(MAX_TILE, int(t))) for t in stages
            if isinstance(t, (int, float)) and not isinstance(t, bool)][:MAX_BARRICADE_STAGES]


BARRICADE_KIND_FIELDS = ("boards", "repair_time", "reward", "reward_kind", "reward_cap", "tile", "stages", "tall")


@dataclass
class BarricadeKind:
    """A saved barricade (a type of barricade): a name and every setting of a Barricade but its place. Barricades
    placed from it (Barricade.kind) take its settings (Level.apply_barricade_kinds), so changing it changes them
    all; it can be brought into another map with the editor's Import."""
    name: str = "Barricade"
    boards: int = 6
    repair_time: float = 1.0
    reward: float = 10.0
    reward_kind: str = "money"
    reward_cap: float = 100.0
    tile: int = BARRICADE_TILE
    stages: list = field(default_factory=list)
    tall: float = 0.0

    def clone(self):
        return replace(self, stages=list(self.stages))

    @classmethod
    def from_barricade(cls, name, barricade):
        return cls(name, **{key: getattr(barricade, key) for key in BARRICADE_KIND_FIELDS}).clone()

    @classmethod
    def from_dict(cls, data):
        settings = Barricade.from_dict(dict(data, x=0, y=0))
        return cls.from_barricade(str(data.get("name", ""))[:MAX_NAME] or "Barricade", settings)


MAX_CURVE_POINTS = 24
MAX_CURVE_X = 999                               # the last round a curve's point can be at


def curve_at(points, x):
    """The value of a curve at `x`: points are [x, value] pairs in rising order of x, joined by straight lines;
    before the first point it is the first value, after the last it carries on along the last line (or stays level
    with only one point). Never below 0."""
    if not points:
        return 0.0
    if x <= points[0][0] or len(points) == 1:
        return max(0.0, float(points[0][1] if x <= points[0][0] else points[-1][1]))
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return max(0.0, y0 + (y1 - y0) * (x - x0) / (x1 - x0))
    (x0, y0), (x1, y1) = points[-2], points[-1]
    return max(0.0, y1 + (y1 - y0) * (x - x1) / (x1 - x0))


def read_curve(data, default, low, high, max_x=MAX_CURVE_X):
    """A curve (see curve_at) from a file: [x, value] pairs, x whole numbers 1 to max_x in rising order (a point
    not past the one before is dropped), values held between low and high; `default` when no point is usable. A
    lone number (what a setting that became a curve was) is that value for every round."""
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        data = [[1, data]]
    out = []
    for point in data if isinstance(data, list) else []:
        if (isinstance(point, list) and len(point) == 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point)):
            x = max(1, min(max_x, int(point[0])))
            if not out or x > out[-1][0]:
                out.append([x, max(low, min(high, float(point[1])))])
    return out[:MAX_CURVE_POINTS] or [list(p) for p in default]


@dataclass
class Light:
    """A light that things in the world can carry. The map keeps a list of them (the editor's Lights
    section) and guns, ammo types, particle effects, items and wall tiles refer to them by name, so
    one light is designed once and used anywhere. Like particles, lights only change how things look and
    are worked out on each player's own machine.

    name           what it is called (also how things refer to it)
    r, g, b        its color, 0 to 255 each
    intensity      how bright it is (1 lights a surface next to it as much as it was; more overexposes it)
    radius         how far it reaches, in cells; the light fades smoothly to nothing at that distance
    flicker        0 steady, up to 1 for a light that wobbles all the way down to nothing
    flicker_speed  how fast it wobbles, per second
    duration       a light that flashes once (a gun's muzzle) fades out over this many seconds
    wall_tile      the wall tile (atlas index, -1 for none) that glows with this light: every wall made
                   from it lights up the open cells beside it

    Walls stop light, so a lit room does not light the room behind its wall. Lights do not know about
    floors above or below, so a light reaches through the floor a little."""
    name: str = "Light"
    r: int = 255
    g: int = 200
    b: int = 120
    intensity: float = 1.5
    radius: float = 4.0
    flicker: float = 0.0
    flicker_speed: float = 8.0
    duration: float = 0.12
    wall_tile: int = -1

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, r=number("r", 0, 255, int), g=number("g", 0, 255, int), b=number("b", 0, 255, int),
                   intensity=number("intensity", 0.0, 20.0), radius=number("radius", 0.5, 20.0),
                   flicker=number("flicker", 0.0, 1.0), flicker_speed=number("flicker_speed", 0.1, 60.0),
                   duration=number("duration", 0.02, 5.0), wall_tile=number("wall_tile", -1, MAX_TILE, int))


@dataclass
class Glow:
    """A glow effect: a soft halo of one color around a picture, which also lights the picture itself. The map
    defines them (the editor's Effects section, under the particle effects); a
    gun's Glow and an item's Glow name the one they always have (Gun.glow, Entity.glow), and a gun's Mo-powa glow the
    one for when the mo-powa-baby o punch has punched it (see Gun.powa_glow).

    name        what it is called (how a gun refers to it)
    r, g, b     its color
    strength    how solid the halo is where it is thickest (0 is not there, 1 solid)
    size        how far the halo reaches out round the picture, as a fraction of the picture's height
    self_light  how much the glowing picture lights itself (0..1: never darker than that much of its own colors)
    pulse       pulses a second (0: steady); each pulse fades the halo by `pulse_amount` (0..1) and back"""
    name: str = "Glow"
    r: int = 190
    g: int = 90
    b: int = 255
    strength: float = 0.6
    size: float = 0.08
    self_light: float = 0.6
    pulse: float = 0.0
    pulse_amount: float = 0.5

    def fade(self, clock):
        """How much of its strength the halo has at game time `clock` (1 when steady; down to 1 - pulse_amount)."""
        if self.pulse <= 0.0:
            return 1.0
        return 1.0 - self.pulse_amount * (0.5 - 0.5 * math.cos(math.tau * self.pulse * clock))

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, r=number("r", 0, 255, int), g=number("g", 0, 255, int), b=number("b", 0, 255, int),
                   strength=number("strength", 0.0, 1.0), size=number("size", *GLOW_SIZE),
                   self_light=number("self_light", 0.0, 1.0), pulse=number("pulse", *GLOW_PULSE),
                   pulse_amount=number("pulse_amount", 0.0, 1.0))


DEFAULT_GLOW = "*"                              # a gun's powa_glow for the built-in MOPOWA_GLOW ("" for no glow)
MOPOWA_GLOW = Glow(name="Mo-powa purple")       # the glow a punched gun has unless it names another
GLOW_SIZE = (0.0, 1.0)                          # a glow's size: (lowest, highest)
GLOW_PULSE = (0.0, 20.0)                        # ... and its pulses a second


def glow_from(value):
    """A gun's powa_glow from a file: a glow's name, DEFAULT_GLOW, or "" for none (older files said true or false)."""
    if isinstance(value, bool):
        return DEFAULT_GLOW if value else ""
    return str(value)[:MAX_NAME] if isinstance(value, str) else DEFAULT_GLOW


def picture_color_from(data):
    """A gun's or item's color settings (color, hue, tint_r, tint_g, tint_b) from a file, the original colors for
    anything unusable."""
    def number(key, low, high, default):
        try:
            return max(low, min(high, float(data.get(key, default))))
        except (TypeError, ValueError):
            return default
    return {"color": data.get("color") if data.get("color") in EFFECT_COLORS else "original",
            "hue": number("hue", -180.0, 180.0, 0.0),
            **{key: int(number(key, 0, 255, 255)) for key in ("tint_r", "tint_g", "tint_b")}}


def own_glow_from(value):
    """A gun's or item's own glow from a file: a glow's name, DEFAULT_GLOW, or "" for none (the default)."""
    return str(value)[:MAX_NAME] if isinstance(value, str) else ""


@dataclass
class Effect:
    """A particle effect: what an emitter sends out. The map keeps a list of them (the editor's Effects
    section) and guns, ammo types and items refer to them by name, so one effect is designed once and
    used anywhere. Effects only make things look good: they are worked out on each player's own
    machine and never change the game.

    name         what it is called (also how guns, ammo and items refer to it)
    tile         atlas tile every particle is drawn with (tiles with transparent pixels work best)
    kind         burst: `count` particles at once (a puff, a muzzle flash, an impact);
                 stream: `rate` particles a second (smoke, sparks, a trail)
    count        burst: how many particles
    rate         stream: particles per second
    duration     stream played once (a muzzle flash): seconds it runs (0 is a short default). Streams that
                 stay attached (a trail, an item that emits) run for as long as they are attached
    interval     burst that stays attached (an item that emits): seconds between repeats (0 plays it once)
    life         seconds a particle lives; life_var is how much that varies, as a fraction (0.5 = +-50%)
    speed        cells per second a particle starts with; speed_var varies it the same way
    spread       half angle in degrees of the cone the particles leave in, around the emitter's direction
                 (up for an item, the aim for a gun, backwards for a trail); 180 is every direction
    radius       particles start up to this far (in cells) from the emitter
    gravity      cells per second squared pulling them down (negative: they float up)
    drag         how fast they slow down, per second (0 none, 1 loses most speed in a second)
    size_start, size_end    size in cells at birth and at death (they change smoothly)
    alpha_start, alpha_end  how solid they are at birth and at death (1 opaque, 0 invisible)
    color       original: the particle picture as drawn; hue: its colors turned round the color wheel by `hue`;
                 rgb: its colors multiplied by the tint (tint_r, tint_g, tint_b)
    hue          degrees (-180 to 180) for color "hue": 0 leaves the colors, a red flame at 120 is green
    tint_r, tint_g, tint_b
                 color (0 to 255 each) for color "rgb": 255 each leaves the picture as drawn, a lower channel
                 takes that color out of it, all of them lower darkens it
    collide      particles end when they hit a wall, floor or ceiling
    light        name of the Light every particle carries ("" for none); it fades with the particle, and the
                 particles are drawn at full brightness so they glow in a dark map
    offset_x, offset_y, offset_z
                 where the particles start, in cells, from the point the effect is played at (the muzzle, the
                 bullet, the item); offset_z is height
    aim          auto: leave in the direction the effect is played in (up from an item, along the aim from a
                 gun, back along the path from a bullet); custom: leave in the direction dir_x, dir_y, dir_z
                 (only which way it points matters, not how long it is; all zero means automatic)
    relative     false: the offset and custom direction are along the map's axes (x east, y south, z up);
                 true: x is along the automatic direction's heading and y to the right of it (an item has no
                 heading, so there they are still the map's axes)"""
    name: str = "Effect"
    tile: int = 14
    kind: str = "burst"
    count: int = 12
    rate: float = 30.0
    duration: float = 0.0
    interval: float = 0.0
    life: float = 0.6
    life_var: float = 0.3
    speed: float = 2.0
    speed_var: float = 0.4
    spread: float = 40.0
    radius: float = 0.0
    gravity: float = 0.0
    drag: float = 0.0
    size_start: float = 0.15
    size_end: float = 0.0
    alpha_start: float = 1.0
    alpha_end: float = 0.0
    color: str = "original"
    hue: float = 0.0
    tint_r: int = 255
    tint_g: int = 255
    tint_b: int = 255
    collide: bool = True
    light: str = ""
    offset_x: float = 0.0
    offset_y: float = 0.0
    offset_z: float = 0.0
    aim: str = "auto"
    dir_x: float = 0.0
    dir_y: float = 0.0
    dir_z: float = 1.0
    relative: bool = False

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, tile=number("tile", 0, MAX_TILE, int),
                   kind=data.get("kind") if data.get("kind") in EFFECT_KINDS else base.kind,
                   count=number("count", 1, 200, int), rate=number("rate", 0.5, 500.0),
                   duration=number("duration", 0.0, 60.0), interval=number("interval", 0.0, 600.0),
                   life=number("life", 0.05, 30.0), life_var=number("life_var", 0.0, 1.0),
                   speed=number("speed", 0.0, 50.0), speed_var=number("speed_var", 0.0, 1.0),
                   spread=number("spread", 0.0, 180.0), radius=number("radius", 0.0, 5.0),
                   gravity=number("gravity", -50.0, 50.0), drag=number("drag", 0.0, 20.0),
                   size_start=number("size_start", 0.0, 3.0), size_end=number("size_end", 0.0, 3.0),
                   alpha_start=number("alpha_start", 0.0, 1.0), alpha_end=number("alpha_end", 0.0, 1.0),
                   color=data.get("color") if data.get("color") in EFFECT_COLORS else base.color,
                   hue=number("hue", -180.0, 180.0), tint_r=number("tint_r", 0, 255, int),
                   tint_g=number("tint_g", 0, 255, int), tint_b=number("tint_b", 0, 255, int),
                   collide=bool(data.get("collide", base.collide)), light=str(data.get("light", ""))[:MAX_NAME],
                   offset_x=number("offset_x", -10.0, 10.0), offset_y=number("offset_y", -10.0, 10.0),
                   offset_z=number("offset_z", -10.0, 10.0),
                   aim=data.get("aim") if data.get("aim") in EFFECT_AIMS else base.aim,
                   dir_x=number("dir_x", -100.0, 100.0), dir_y=number("dir_y", -100.0, 100.0),
                   dir_z=number("dir_z", -100.0, 100.0), relative=bool(data.get("relative", base.relative)))


@dataclass
class AmmoType:
    """A kind of ammunition. Guns that name the same type share one pool of spare rounds, and what
    they shoot looks and flies like this type says.

    name         what it is called (also how a pickup and a gun refer to it)
    tile         atlas tile of the bullet that flies out
    size         size of that bullet in cells
    speed        how fast it flies, in cells per second
    range        how far it flies before it disappears, in cells
    damage_mult  multiplies the damage of the gun that fires it (1.0 leaves it as it is)
    trail        name of the Effect that follows the bullet through the air ("" for none)
    light        name of the Light the bullet carries as it flies ("" for none)
    player_hit_effects, player_hit_lights
                 names of the Effects played and Lights flashed where the bullet strikes a player (any number,
                 all at once)
    world_hit_effects, world_hit_lights
                 the same where it strikes anything else: a wall, floor, ceiling or glass
    trail_override, trail_offset_x, trail_offset_y, trail_offset_z
                 true: the trail starts at this offset (x along the bullet's heading, y to its right, z up, in
                 cells) instead of the effect's own start offset
    explodes     true: where the bullet strikes anything (or anyone) it explodes, hurting and throwing every player
                 in reach, the one who fired it included; walls shield from the blast
    blast_radius how far the explosion reaches, in cells; damage and knockback fade to nothing at the edge
    blast_damage damage at the very center of the explosion (a player the bullet hits directly takes this on
                 top of the bullet's own damage, so a direct hit does the most)
    knockback    speed in cells per second given to a player at the center of the explosion, along the line from
                 the blast to them; it fades with distance like the damage (about 5 is a rocket jump)
    air_knockback_mult
                 multiplies the knockback of a player who is in the air when it reaches them
    self_damage_mult, self_knockback_mult
                 multiply the damage and the knockback the player who fired it takes from its explosion
    explosion_effects, explosion_lights
                 names of the Effects played and Lights flashed at the explosion (any number, all at once)
    world_hit_sound, player_hit_sound, explosion_sound
                 the sounds (assets/sounds/<name>.wav, see sound.py) played where it strikes anything but a player or
                 an enemy, where it strikes one, and where it explodes ("" for the stock impact, hit and explosion)"""
    name: str = "Bullet"
    tile: int = 14
    size: float = 0.1
    speed: float = 18.0
    range: float = 20.0
    damage_mult: float = 1.0
    trail: str = ""
    light: str = ""
    trail_override: bool = False
    trail_offset_x: float = 0.0
    trail_offset_y: float = 0.0
    trail_offset_z: float = 0.0
    player_hit_effects: tuple = ()
    player_hit_lights: tuple = ()
    world_hit_effects: tuple = ()
    world_hit_lights: tuple = ()
    explodes: bool = False
    blast_radius: float = 3.0
    blast_damage: float = 50.0
    knockback: float = 5.0
    air_knockback_mult: float = 1.5
    self_damage_mult: float = 0.25
    self_knockback_mult: float = 1.0
    explosion_effects: tuple = ()
    explosion_lights: tuple = ()
    world_hit_sound: str = ""
    player_hit_sound: str = ""
    explosion_sound: str = ""

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)

        def names(key, old_key):
            """A list of effect or light names. A map from when there was just one `hit_effect` / `hit_light`
            (for any hit) gives that one to both kinds of hit."""
            value = data.get(key)
            if isinstance(value, (list, tuple)):
                return tuple(n[:MAX_NAME] for n in value if isinstance(n, str) and n)[:MAX_HIT_NAMES]
            old = data.get(old_key)
            return (old[:MAX_NAME],) if key not in data and isinstance(old, str) and old else ()
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, tile=number("tile", 0, MAX_TILE, int), size=number("size", 0.01, 2.0),
                   speed=number("speed", 0.5, 200.0), range=number("range", 0.5, 200.0),
                   damage_mult=number("damage_mult", 0.0, 100.0), trail=str(data.get("trail", ""))[:MAX_NAME],
                   light=str(data.get("light", ""))[:MAX_NAME], trail_override=bool(data.get("trail_override", False)),
                   trail_offset_x=number("trail_offset_x", -10.0, 10.0), trail_offset_y=number("trail_offset_y", -10.0, 10.0),
                   trail_offset_z=number("trail_offset_z", -10.0, 10.0),
                   player_hit_effects=names("player_hit_effects", "hit_effect"),
                   player_hit_lights=names("player_hit_lights", "hit_light"),
                   world_hit_effects=names("world_hit_effects", "hit_effect"),
                   world_hit_lights=names("world_hit_lights", "hit_light"),
                   explodes=bool(data.get("explodes", False)), blast_radius=number("blast_radius", 0.1, 20.0),
                   blast_damage=number("blast_damage", 0.0, 1000.0), knockback=number("knockback", 0.0, 50.0),
                   air_knockback_mult=number("air_knockback_mult", 0.0, 10.0),
                   self_damage_mult=number("self_damage_mult", 0.0, 10.0),
                   self_knockback_mult=number("self_knockback_mult", 0.0, 10.0),
                   explosion_effects=names("explosion_effects", ""), explosion_lights=names("explosion_lights", ""),
                   world_hit_sound=sound_from(data.get("world_hit_sound")),
                   player_hit_sound=sound_from(data.get("player_hit_sound")),
                   explosion_sound=sound_from(data.get("explosion_sound")))


def sound_from(value):
    """A sound's name from a map file ("" for the stock sound, or for anything that is not a sound's name)."""
    return value if isinstance(value, str) and SOUND_NAME.fullmatch(value) else ""


THROW_GRAVITY = 12.0                            # how fast a throwable of weight 1 falls, cells a second per second
THROWABLE_HITS = ("bounce", "explode")          # what a throwable does when it hits a player, or a wall or floor
THROWABLE_HIT_LABELS = {"bounce": "Bounces off", "explode": "Goes off"}
CLOUD_KINDS = ("none", "smoke", "fire")         # what a throwable leaves where it goes off (Throwable.cloud)
CLOUD_LABELS = {"none": "None", "smoke": "Smoke (blocks sight)", "fire": "Fire (hurts over time)"}
MAX_CARRY = 99                                  # the most of one throwable a map lets a player carry
# A throwable's settings that are numbers: (lowest, highest).
THROWABLE_NUMBERS = {"size": (0.02, 2.0), "throw_strength": (0.5, 100.0), "throw_lift": (-30.0, 60.0),
                     "weight": (0.1, 10.0), "bounce": (0.0, 1.0), "fuse": (0.0, 30.0), "throw_delay": (0.0, 10.0),
                     "damage": (0.0, 10000.0), "blast_radius": (0.1, 20.0), "blast_damage": (0.0, 10000.0),
                     "knockback": (0.0, 50.0), "air_knockback_mult": (0.0, 10.0), "self_damage_mult": (0.0, 10.0),
                     "self_knockback_mult": (0.0, 10.0), "cloud_radius": (0.25, 10.0), "cloud_time": (0.5, 120.0),
                     "cloud_damage": (0.0, 1000.0), "blind_time": (0.0, 30.0), "blind_radius": (0.5, 100.0)}


@dataclass
class Throwable:
    """Something a player carries a number of and throws (Q): a grenade, a smoke, a flash, a molotov, a snowball.
    It is no gun and takes no ammunition: how many a player has is how many they can throw. The map defines them
    (in the editor's Guns section); items, the starting loadout and the buy menu hand them out.

    name         what it is called (also how an item, the loadout or the buy menu refers to it)
    tile         atlas tile of it flying; icon_tile the one shown on the HUD (-1: the same)
    size         how big it is, in cells
    max_carry    the most of it a player can carry (more picked up is left)
    throw_delay  seconds after a throw before another can be thrown
    throw_strength, throw_lift, weight
                 how it is thrown: it leaves along the aim tipped `throw_lift` degrees up, at throw_strength cells a
                 second for a weight of 1. A heavier one leaves slower and falls faster, a lighter one further and
                 flatter: its speed is throw_strength / sqrt(weight), its gravity THROW_GRAVITY * sqrt(weight)
    bounce       share of its speed it keeps off a bounce (0 to 1)
    fuse         seconds from the throw until it goes off (0: no timer: it goes off once it lies still, unless
                 hitting something sets it off first)
    on_player, on_world
                 what it does hitting a player (or an enemy), and a wall, floor or ceiling: bounce: bounces off;
                 explode: goes off there and then
    damage       damage to a player it hits (bouncing off them or going off on them), as a snowball does
    explodes, blast_radius, blast_damage, knockback, air_knockback_mult, self_damage_mult, self_knockback_mult
                 going off it explodes, hurting and throwing everyone in reach as an exploding ammo type does (see
                 AmmoType)
    cloud        what it leaves where it goes off: none; smoke, a cloud that hides what is in and behind it; fire, a
                 patch on the floor that hurts whoever stands in it
    cloud_radius, cloud_time
                 how far the cloud reaches (and, for smoke, how tall it is), in cells, and seconds it lasts
    cloud_damage fire: damage a second to everyone standing in it (the thrower too; teammates as friendly fire says)
    cloud_tile, cloud_r, cloud_g, cloud_b
                 atlas tile of the puffs the cloud is drawn with (-1: none) and the color they are tinted (0 to 255)
    cloud_effect name of an Effect played from the cloud for as long as it lasts (a stream, or a burst again every
                 interval; "" for none)
    blind_time, blind_radius
                 a flash: going off, every player who can see it within `blind_radius` cells has their screen whited
                 out, for up to `blind_time` seconds (0: no flash): all of it looking straight at it up close, less
                 from further away or looking aside, little with their back to it
    trail, light name of the Effect that follows it through the air and of the Light it carries ("" for none)
    explosion_effects, explosion_lights
                 names of the Effects played and Lights flashed where it goes off (any number, all at once)
    throw_sound, bounce_sound, hit_sound, explosion_sound
                 the sounds (assets/sounds/<name>.wav, see sound.py) played as it is thrown, bounces off a wall or
                 floor, hits a player, and goes off ("" for the stock swing, impact, hit, and explosion when it
                 explodes or impact when it does not)"""
    name: str = "Grenade"
    tile: int = 14
    icon_tile: int = -1
    size: float = 0.15
    max_carry: int = 3
    throw_delay: float = 0.8
    throw_strength: float = 9.0
    throw_lift: float = 10.0
    weight: float = 1.0
    bounce: float = 0.4
    fuse: float = 2.0
    on_player: str = "bounce"
    on_world: str = "bounce"
    damage: float = 0.0
    explodes: bool = True
    blast_radius: float = 3.0
    blast_damage: float = 80.0
    knockback: float = 5.0
    air_knockback_mult: float = 1.5
    self_damage_mult: float = 1.0
    self_knockback_mult: float = 1.0
    cloud: str = "none"
    cloud_radius: float = 2.5
    cloud_time: float = 15.0
    cloud_damage: float = 10.0
    cloud_tile: int = -1
    cloud_r: int = 200
    cloud_g: int = 200
    cloud_b: int = 200
    cloud_effect: str = ""
    blind_time: float = 0.0
    blind_radius: float = 12.0
    trail: str = ""
    light: str = ""
    explosion_effects: tuple = ()
    explosion_lights: tuple = ()
    throw_sound: str = ""
    bounce_sound: str = ""
    hit_sound: str = ""
    explosion_sound: str = ""

    @property
    def icon(self):
        """The atlas tile shown for it on the HUD and in menus: its icon, else its picture flying."""
        return self.icon_tile if self.icon_tile >= 0 else self.tile

    @property
    def speed(self):
        """How fast it leaves the hand, cells a second."""
        return self.throw_strength / math.sqrt(self.weight)

    @property
    def gravity(self):
        """How fast it falls, cells a second per second."""
        return THROW_GRAVITY * math.sqrt(self.weight)

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, cast=float):
            low, high = THROWABLE_NUMBERS[key]
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)

        def whole(key, low, high):
            try:
                return int(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)

        def names(key):
            value = data.get(key)
            if not isinstance(value, (list, tuple)):
                return ()
            return tuple(n[:MAX_NAME] for n in value if isinstance(n, str) and n)[:MAX_HIT_NAMES]

        def choice(key, choices):
            return data.get(key) if data.get(key) in choices else getattr(base, key)
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, tile=whole("tile", 0, MAX_TILE), icon_tile=whole("icon_tile", -1, MAX_TILE),
                   max_carry=whole("max_carry", 1, MAX_CARRY), on_player=choice("on_player", THROWABLE_HITS),
                   on_world=choice("on_world", THROWABLE_HITS), explodes=data.get("explodes", base.explodes) is True,
                   cloud=choice("cloud", CLOUD_KINDS), cloud_tile=whole("cloud_tile", -1, MAX_TILE),
                   cloud_r=whole("cloud_r", 0, 255), cloud_g=whole("cloud_g", 0, 255), cloud_b=whole("cloud_b", 0, 255),
                   cloud_effect=str(data.get("cloud_effect", ""))[:MAX_NAME],
                   trail=str(data.get("trail", ""))[:MAX_NAME], light=str(data.get("light", ""))[:MAX_NAME],
                   explosion_effects=names("explosion_effects"), explosion_lights=names("explosion_lights"),
                   throw_sound=sound_from(data.get("throw_sound")), bounce_sound=sound_from(data.get("bounce_sound")),
                   hit_sound=sound_from(data.get("hit_sound")), explosion_sound=sound_from(data.get("explosion_sound")),
                   **{key: number(key) for key in THROWABLE_NUMBERS})


@dataclass
class Gun:
    """A weapon the player can pick up, keep in the inventory and equip. The map defines the guns
    (the editor's Guns section); entities hand them out.

    name        what it is called (also how an item that gives it or its ammo refers to it)
    tile        atlas tile drawn at the bottom of the screen while it is equipped (its in-hand picture)
    icon_tile   atlas tile that stands for it everywhere else it is shown: the HUD's weapon list, the buy menu.
                -1: its in-hand picture (`tile`)
    size        scale of that picture: 1.0 draws the 32 pixel tile at 1 / 8 of the screen's height
    mode        single: one round per trigger pull, reloaded after every shot (the magazine is one
                round); semi: one round per trigger pull, as fast as the fire rate allows;
                auto: keeps firing at the fire rate while the trigger is held
    damage      damage of one round (what hits will do)
    head_mult, legs_mult
                on a map with hit zones (MapSettings.hit_zones): what its damage is multiplied by when a bullet of
                it strikes the head, or the legs, of a player or an enemy (see projectiles.hit_zone; the body takes
                the damage as it is). A melee swing and an explosion strike no zone
    blast_mult  multiplies the blast damage of its ammo's explosion (AmmoType.blast_damage); 1 leaves it, and the
                mo-powa-baby o punch boosts it like the damage
    fire_rate   rounds per second
    mag_size    rounds in a magazine (not used by single, which holds one)
    ammo        name of the AmmoType it uses: the bullet it fires and the pool of spare rounds it
                draws on, shared with every other gun of that type ("" is a plain default bullet)
    start_ammo  spare rounds of that ammunition picked up with the gun (again with each copy of it)
    reload_time seconds a reload takes
    spread      random aim error in degrees (0 is dead accurate); each bullet of a multi shot gets its own
    shot        what one pull of the trigger sends out:
                single      one bullet
                multi       `pellets` bullets at once (a shotgun), each aimed a little differently by the spread
                projectile  reserved for things that are not simple bullets (rockets, grenades); it fires
                            like a single bullet until that is built
                melee       no bullet: a swing (a knife, a bat) that strikes the nearest player or enemy within
                            `reach` and the `arc` in front, if no wall is in between. It needs no ammunition and
                            never reloads (mag_size, start_ammo, reload_time and spread do not apply); an ammo type
                            it names only gives its hits their effects, lights, damage multiplier and explosion
    pellets     bullets in a multi shot
    raycast     true: its bullets (a single or multi shot; not a projectile or melee) are raycast shots: none flies or is drawn, each strikes at
                once the first thing on its line within the ammo type's range (the ammo's speed, bullet sprite, size,
                trail and light do not apply; its damage, hit effects, hit lights and explosion do)
    tracer      raycast: true draws a tracer for each shot, a line from where its bullets come from (see
                bullet_offset_x) to where the shot ended, fading out
    tracer_r, tracer_g, tracer_b, tracer_life, tracer_width
                the tracer's color (0 to 255 each), seconds it takes to fade, and how wide it is up close, in pixels
    muzzle      name of the Effect played at the muzzle each time it fires ("" for none)
    flash       name of the Light that flashes at the muzzle each time it fires ("" for none)
    fire_sound, reload_sound
                the sounds (assets/sounds/<name>.wav, see sound.py) played each time it fires or swings, and as a
                reload starts ("" for the stock shot or swing, and reload)
    bullet_offset_x, bullet_offset_y, bullet_offset_z
                where the bullets come from, in cells from the usual muzzle point in front of the eye: x ahead
                along the aim, y to the right, z up (a gun held low and to the right is about 0, 0.3, -0.25).
                The bullets still fly along the aim. The muzzle effect and flash come from this point too.
    muzzle_override, muzzle_offset_x, muzzle_offset_y, muzzle_offset_z
                true: the muzzle effect starts at this offset from the muzzle (x ahead along the aim, y to the
                right, z up, in cells) instead of the effect's own start offset
    reach       melee: how far a swing reaches, in cells from the eye to the target's body
    arc         melee: how wide a swing is, in degrees across (a target whose body is partly inside it is struck)
    held_tile, held_end_tile
                atlas tiles of the gun in the hands of a player seen by someone else, at the scale of the character
                pictures with the grip at the tile's middle (see make_held.py): seen from the side, muzzle to the
                left, and seen along the barrel (held by someone facing the viewer or facing away). -1: not drawn
                (an end-on tile of -1 uses the side tile)
    powa_boost  percent the mo-powa-baby o punch (an item with the "punch" effect) raises the gun's POWA_STATS by
                (reload time and spread come down by as much: divided by 1 + boost / 100)
    powa        {setting: value} of the POWA_STATS set by hand for the punched gun instead of from the boost
    powa_tile, powa_held_tile, powa_held_end_tile, powa_icon_tile
                pictures of the punched gun instead of tile, held_tile, held_end_tile and icon_tile (a punched gun
                with no icon of either kind shows its mo-powa in-hand picture). -1: the gun's own picture,
                turned purple
    powa_glow   the glow the punched gun has: a Glow of the map's by name, DEFAULT_GLOW for the built-in purple
                MOPOWA_GLOW, or "" for none (see Level.glow_for)
    glow        the glow the gun always has, in the hand and lying in the map (named the same way; "" for none, the
                default): punched, its powa_glow takes over unless that is none (see Level.glow_of)
    color       original: its pictures as drawn; hue: their colors turned round the color wheel by `hue`; rgb:
                their colors multiplied by the tint (tint_r, tint_g, tint_b), as a particle effect's Color does it
    hue, tint_r, tint_g, tint_b   (see Effect)
    scope       true: holding the right mouse button looks down its scope (not a melee weapon): the view is
                magnified `scope_zoom` times, with the scope's black ring and cross over it and the gun out of
                sight, and the mouse turns the view slower by as much. A reload takes the eye off the scope
    scope_zoom  how many times the scope magnifies the view"""
    name: str = "Pistol"
    tile: int = 16
    size: float = 5.0
    mode: str = "semi"
    damage: float = 10.0
    head_mult: float = 2.0
    legs_mult: float = 0.75
    fire_rate: float = 4.0
    mag_size: int = 12
    start_ammo: int = 36
    reload_time: float = 1.5
    ammo: str = ""
    spread: float = 0.0
    shot: str = "single"
    pellets: int = 8
    raycast: bool = False
    tracer: bool = True
    tracer_r: int = 255
    tracer_g: int = 230
    tracer_b: int = 160
    tracer_life: float = 0.08
    tracer_width: float = 2.0
    bullet_offset_x: float = 0.0
    bullet_offset_y: float = 0.0
    bullet_offset_z: float = 0.0
    muzzle: str = ""
    flash: str = ""
    fire_sound: str = ""
    reload_sound: str = ""
    muzzle_override: bool = False
    muzzle_offset_x: float = 0.0
    muzzle_offset_y: float = 0.0
    muzzle_offset_z: float = 0.0
    reach: float = 1.5
    arc: float = 60.0
    blast_mult: float = 1.0
    held_tile: int = -1
    held_end_tile: int = -1
    icon_tile: int = -1
    powa_boost: float = 50.0
    powa: dict = field(default_factory=dict)
    powa_tile: int = -1
    powa_held_tile: int = -1
    powa_held_end_tile: int = -1
    powa_icon_tile: int = -1
    powa_glow: str = DEFAULT_GLOW
    glow: str = ""
    color: str = "original"
    hue: float = 0.0
    tint_r: int = 255
    tint_g: int = 255
    tint_b: int = 255
    scope: bool = False
    scope_zoom: float = 4.0

    @property
    def melee(self):
        return self.shot == "melee"

    @property
    def icon(self):
        """The atlas tile shown for it outside the hands (the HUD, the buy menu): its icon, else its in-hand picture."""
        return self.icon_tile if self.icon_tile >= 0 else self.tile

    @property
    def scoped(self):
        """Whether it has a scope to look down (a melee weapon never has)."""
        return self.scope and not self.melee

    @property
    def hitscan(self):
        """Whether its shots strike at once (raycast) rather than fly as bullets (only a single or multi shot can)."""
        return self.raycast and self.shot in ("single", "multi")

    @property
    def capacity(self):
        """Rounds the gun holds ready to fire (a melee weapon never runs out: this is just its one swing)."""
        return 1 if self.mode == "single" or self.melee else max(1, int(self.mag_size))

    def powa_value(self, stat, boosts=()):
        """What setting `stat` (one of POWA_STATS) is once the gun is punched: set by hand, or boosted; then, for a
        gun taken up more levels, boosted by each of their `boosts` (percent) in turn."""
        low, high, cast, way = POWA_STATS[stat]
        value = self.powa[stat] if stat in self.powa else getattr(self, stat) * (1.0 + self.powa_boost / 100.0) ** way
        if stat in self.powa and not boosts:
            return value
        for boost in boosts:
            value *= (1.0 + boost / 100.0) ** way
        value = max(low, min(high, value))
        return int(round(value)) if cast is int else round(value, 3)

    def powered(self, boosts=()):
        """The gun as the mo-powa-baby o punch leaves it: boosted (and by the `boosts` of each level beyond the
        first it was taken up), with its mo-powa pictures (the same name)."""
        return replace(self, **{stat: self.powa_value(stat, boosts) for stat in POWA_STATS}, powa=dict(self.powa),
                       tile=self.powa_tile if self.powa_tile >= 0 else self.tile,
                       held_tile=self.powa_held_tile if self.powa_held_tile >= 0 else self.held_tile,
                       held_end_tile=self.powa_held_end_tile if self.powa_held_end_tile >= 0 else self.held_end_tile,
                       icon_tile=self.powa_icon_tile if self.powa_icon_tile >= 0 else self.icon_tile)

    def powa_picture(self, tile):
        """Whether `tile`, a picture of this gun punched, is one of its own mo-powa pictures (not turned purple)."""
        return tile >= 0 and tile in (self.powa_tile, self.powa_held_tile, self.powa_held_end_tile, self.powa_icon_tile)

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        name = str(data.get("name", base.name)).strip()[:MAX_NAME] or base.name
        return cls(name=name, tile=int(number("tile", 0, MAX_TILE, int)),
                   size=number("size", 0.2, 20.0), mode=data.get("mode") if data.get("mode") in GUN_MODES else base.mode,
                   damage=number("damage", 0.0, 10000.0), head_mult=number("head_mult", *ZONE_MULT),
                   legs_mult=number("legs_mult", *ZONE_MULT), fire_rate=number("fire_rate", 0.1, 100.0),
                   mag_size=number("mag_size", 1, 1000, int), start_ammo=number("start_ammo", 0, 100000, int),
                   reload_time=number("reload_time", 0.0, 60.0), ammo=str(data.get("ammo", ""))[:MAX_NAME],
                   spread=number("spread", 0.0, 45.0),
                   shot=data.get("shot") if data.get("shot") in SHOT_TYPES else base.shot,
                   pellets=number("pellets", 1, 100, int), raycast=bool(data.get("raycast", False)),
                   tracer=bool(data.get("tracer", True)), tracer_r=number("tracer_r", 0, 255, int),
                   tracer_g=number("tracer_g", 0, 255, int), tracer_b=number("tracer_b", 0, 255, int),
                   tracer_life=number("tracer_life", 0.01, 2.0), tracer_width=number("tracer_width", 1.0, 8.0),
                   bullet_offset_x=number("bullet_offset_x", -5.0, 5.0),
                   bullet_offset_y=number("bullet_offset_y", -5.0, 5.0), bullet_offset_z=number("bullet_offset_z", -5.0, 5.0),
                   muzzle=str(data.get("muzzle", ""))[:MAX_NAME],
                   flash=str(data.get("flash", ""))[:MAX_NAME], fire_sound=sound_from(data.get("fire_sound")),
                   reload_sound=sound_from(data.get("reload_sound")), muzzle_override=bool(data.get("muzzle_override", False)),
                   muzzle_offset_x=number("muzzle_offset_x", -10.0, 10.0), muzzle_offset_y=number("muzzle_offset_y", -10.0, 10.0),
                   muzzle_offset_z=number("muzzle_offset_z", -10.0, 10.0), reach=number("reach", 0.2, 10.0),
                   arc=number("arc", 0.0, 180.0), blast_mult=number("blast_mult", 0.0, 1000.0), held_tile=number("held_tile", -1, MAX_TILE, int),
                   held_end_tile=number("held_end_tile", -1, MAX_TILE, int),
                   icon_tile=number("icon_tile", -1, MAX_TILE, int), powa_boost=number("powa_boost", *POWA_BOOST),
                   powa=powa_overrides(data.get("powa")), powa_tile=number("powa_tile", -1, MAX_TILE, int),
                   powa_held_tile=number("powa_held_tile", -1, MAX_TILE, int),
                   powa_held_end_tile=number("powa_held_end_tile", -1, MAX_TILE, int),
                   powa_icon_tile=number("powa_icon_tile", -1, MAX_TILE, int),
                   powa_glow=glow_from(data.get("powa_glow", base.powa_glow)),
                   glow=own_glow_from(data.get("glow", base.glow)), scope=bool(data.get("scope", False)),
                   scope_zoom=number("scope_zoom", *SCOPE_ZOOM), **picture_color_from(data))


def powa_overrides(data):
    """A gun's mo-powa settings set by hand, from a file: only POWA_STATS, each a number within its limits."""
    out = {}
    for stat, value in (data.items() if isinstance(data, dict) else ()):
        if stat in POWA_STATS and isinstance(value, (int, float)) and not isinstance(value, bool):
            low, high, cast, _ = POWA_STATS[stat]
            out[stat] = cast(max(low, min(high, value)))
    return out


@dataclass
class Animation:
    """One motion an item plays all the time. An item has a list of them, and each has its own settings.

    float    bobs gently up and down: `speed` is bobs per second, `amount` how far it rises (in cells)
    rotate   spins around its vertical axis: `speed` is turns per second (`amount` is not used)"""
    kind: str = "float"
    speed: float = 0.5
    amount: float = 0.1

    @classmethod
    def from_dict(cls, data):
        base = cls()
        kind = data.get("kind") if data.get("kind") in ANIMATION_KINDS else base.kind
        return cls(kind, max(0.0, float(data.get("speed", base.speed))),
                   max(0.0, float(data.get("amount", base.amount))))


@dataclass
class PunchLevel:
    """One level of a mo-powa-baby o punch beyond the first (Entity.punch_levels): taking a punched gun up to it
    costs `price`, boosts the gun's POWA_STATS by `boost` percent more (on top of the level before; reload time and
    spread come down by as much), and turns its pictures toward (tint_r, tint_g, tint_b) instead of the purple, with
    the glow named `glow` (a Glow of the map's, DEFAULT_GLOW for the built-in purple; "" keeps the one it had)."""
    price: float = 10000.0
    boost: float = 50.0
    tint_r: int = LEVEL_TINTS[0][0]
    tint_g: int = LEVEL_TINTS[0][1]
    tint_b: int = LEVEL_TINTS[0][2]
    glow: str = ""

    @property
    def tint(self):
        return (self.tint_r, self.tint_g, self.tint_b)

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        return cls(price=number("price", 0.0, MAX_MONEY), boost=number("boost", *POWA_BOOST),
                   **{k: number(k, 0, 255, int) for k in ("tint_r", "tint_g", "tint_b")},
                   glow=own_glow_from(data.get("glow", "")))


def punch_levels_from(data):
    """An item's mo-powa punch levels from a file: its list of them, or for a map saved with the older powa_levels
    and level_price, levels costing price + level_price more each, boosting by the default boost."""
    levels = data.get("punch_levels")
    if isinstance(levels, list):
        return [PunchLevel.from_dict(p) for p in levels if isinstance(p, dict)][:MAX_POWA_LEVELS - 1]
    try:
        most = max(1, min(MAX_POWA_LEVELS, int(data.get("powa_levels", 1))))
        price, step = float(data.get("price", 0.0)), float(data.get("level_price", 0.0))
    except (TypeError, ValueError):
        return []
    return [PunchLevel(price=max(0.0, min(MAX_MONEY, price + (n - 1) * step)), tint_r=tint[0], tint_g=tint[1],
                       tint_b=tint[2])
            for n in range(2, most + 1) for tint in (LEVEL_TINTS[(n - 2) % len(LEVEL_TINTS)],)]


@dataclass
class Entity:
    """An item standing in the world as a sprite that always faces the player.

    x, y     position on the map, in cells (cell center = .5)
    span     the floor it stands on
    tile     0-based atlas tile drawn as its sprite (tiles with transparent pixels work best)
    tiles_across, tiles_down
             how many atlas tiles the sprite is: tile is its top left one, and it takes in the tiles to its right
             and below (a box painted over two tiles side by side is 2 across, 1 down). It is `size` high and
             tiles_across / tiles_down times that wide
    mode     what touching it does to the item itself:
             once        picked up and gone for good
             respawn     picked up and gone, back after `respawn` seconds
             persistent  picked up (the effect happens) but it stays where it is; touching it again
                         only counts after you have stepped away from it
    effect   what the player gets: none, score (+amount points), health (+amount, capped) or money (+amount, up to
             MAX_MONEY)
    amount   size of the effect
    price    0: touching it picks it up. Above 0: it is for sale: standing by it and pressing the use key (E) buys
             it for that much money (what touching it would give); touching it alone does nothing
    use_key  true: it is picked up by standing by it and pressing the use key (E) instead of by touching it (free
             when its price is 0). Its mode still applies: one that stays can be used again with each press
    respawn  seconds until a respawning item comes back
    size     sprite height in world units (it is as wide as it is tall)
    lift     height of the sprite's bottom above the floor
    animations  list of Animation (none by default): float and / or rotate, each with its own speed
    item, gun, ammo   what the "item" effect puts in the inventory (amount of it), which gun the "gun"
                effect hands out, and which ammo type the "ammo" effect gives (amount of rounds). The
                "throwable" effect gives `amount` of the Throwable named `item` (up to its max_carry)
    name, prefab  a prefab is an Entity kept in the level's list of prefabs, with a name and its settings
                (its x, y and span mean nothing). An item placed from it has prefab set to that name and
                takes every setting except its place from it (Level.apply_prefabs), so editing the prefab
                changes all of them at once. Clearing `prefab` detaches an item: it keeps what it had.
    shown    whether the sprite is drawn (an item that only emits particles can hide it)
    emits    name of the particle Effect the item sends out while it is there ("" for none; it points up)
    emits_override, emits_offset_x, emits_offset_y, emits_offset_z
             true: the particles start at this offset from the item (x east, y south, z up, in cells) instead of
             the effect's own start offset
    light    name of the Light the item gives off while it is there ("" for none); with Scenery and a hidden
             sprite an item is just a light placed in the map
    wall     "" for an item standing in its cell, or the side of its cell ("n", "e", "s", "w") whose wall it hangs on:
             it is then a flat picture against that wall, facing into the cell (x, y are just in front of the
             wall: see mounted_position), at `lift` above the floor
    elevation  how much higher (or, below 0, lower) this placed item is than its settings put it. It belongs to
             the place, like x and y: a prefab never sets it, so each copy of a prefab can sit at its own height
    shootable, target_health
             zombies: bullets and melee swings strike the item (its picture, as an upright body `size` high), each
             copy of a prefab on its own: every strike takes the damage off that copy's health and fires
             "shot:<name>" (shot_name: its prefab's name), and when that copy's health runs out (target_health; 0:
             never) "destroyed:<name>", as a Target's do. The triggers it sets off can act at that copy (Action.at
             SHOT_ITEM) and remove it ("remove_item"). target_weapons: the guns that can strike it (empty: any; see
             Target.weapons). damaged_effects, damaged_stack: the particle Effects a copy sends out (as `emits` does)
             from the first strike that counts on it until it is destroyed or removed, once or once more for every
             strike (see Target.damaged_effects): smoke from a hit barrel
    effect "next_round" (zombies): picking it up (or buying it) ends the round under way at once, as survived (see
             zombies.ZombieRound.skip_round); between rounds, the coming one is skipped
    box_guns, box_spin, box_wait
             effect "box", a mystery box: pressing the use key (E) by it pays its price (nothing when it is 0) and
             it spins, showing the pictures of the guns it can give one after another for box_spin seconds, then
             stops on one chosen at random from box_guns (every gun in the map when empty; one the player does not
             already carry when there is such a gun). That gun floats above the box for box_wait seconds for the
             player who paid to take with E, then is gone; until then nobody can spin the box again. A box is
             never picked up: its mode does not matter (but a scenery one cannot be used)
             effect "punch", the mo-powa-baby o punch: pressing the use key (E) by it pays its price and punches the
             gun in the player's hands: it becomes that gun's Gun.powered(), boosted, with a full magazine and its
             spare rounds topped up. A gun is punched once, unless it has punch_levels (PunchLevel): then a
             punched gun can be punched again, once for each of them, each with its own price, boost and look;
             with punch_repeat the last of them covers every level after it too (up to MAX_REPEAT_LEVEL), costing
             its price and adding its boost again each time.
             Never picked up, like a box
             effects "juggernaut", "quick_revive", "double_tap" and "fast_hands", perks: pressing the use key (E) by it pays its
             price and gives the player the perk (once: a player has a perk or not), until they go down or are
             knocked out.
             juggernaut   their max health goes up by `amount` (and their health with it)
             quick_revive in zombies they revive downed teammates `amount` times as fast, and going down with
                          nobody else standing they get back up by themselves after the map's revive_time; in
                          other modes the next time their health runs out they are back up at once, where they
                          are, at half health. Either way the perk is lost
             double_tap   every gun (and melee weapon) they use fires `amount` times as fast
             fast_hands   every gun they use reloads `amount` times as fast
             Never picked up, like a box
    A "scenery" item cannot be touched or picked up: it is only there to look at (a torch, a vent)."""
    x: float
    y: float
    span: int = 0
    tile: int = 10
    tiles_across: int = 1           # the sprite is this many atlas tiles wide (tile is the top left one)...
    tiles_down: int = 1             # ... and this many high
    mode: str = "once"
    effect: str = "score"
    amount: float = 10.0
    respawn: float = 10.0
    size: float = 0.4
    lift: float = 0.0
    animations: list = field(default_factory=list)
    item: str = ""                  # effect "item": the name of the thing put in the inventory
    gun: str = ""                   # effect "gun": the name of the gun it hands out
    ammo: str = ""                  # effect "ammo": the name of the ammo type it gives (amount rounds)
    price: float = 0.0              # money it costs, bought with E (0: picked up by touching it)
    use_key: bool = False           # picked up with E rather than by touching it (see the docstring)
    shown: bool = True              # draw the sprite
    emits: str = ""                 # the particle effect it sends out
    emits_override: bool = False    # use emits_offset_* instead of the effect's own start offset
    emits_offset_x: float = 0.0
    emits_offset_y: float = 0.0
    emits_offset_z: float = 0.0
    light: str = ""                 # the light it gives off
    glow: str = ""                  # the Glow it has, by name (DEFAULT_GLOW: the built-in purple; "": none, or the
                                    # gun's own glow for an item that gives a gun; see Level.item_glow)
    color: str = "original"         # its picture's colors, as a gun's (Gun.color); original: as drawn, or for an
    hue: float = 0.0                # item that gives a gun the gun's (see Level.item_color)
    tint_r: int = 255
    tint_g: int = 255
    tint_b: int = 255
    counter: str = ""               # effect "counter" (zombies): the Counter it adds amount to (negative: takes)
    box_guns: tuple = ()            # effect "box": the guns it can give (empty: every gun in the map)
    box_spin: float = 4.0           # effect "box": seconds it spins before showing the gun it chose
    box_wait: float = 10.0          # effect "box": seconds that gun waits to be taken before it is gone
    punch_levels: list = field(default_factory=list)    # effect "punch": PunchLevel of each level after the first
    punch_repeat: bool = False      # effect "punch": the last of punch_levels covers every level after it too
    name: str = ""                  # a prefab's name (an item placed in the map has none)
    prefab: str = ""                # the prefab this item is an instance of ("" for a plain item)
    wall: str = ""                  # the side of its cell whose wall it hangs on ("" for none)
    elevation: float = 0.0          # this placed item's own height above where its settings put it
    shootable: bool = False         # zombies: bullets strike it, setting off "shot:" and "destroyed:" (see above)
    target_health: float = 100.0    # ... the health each copy has (0: never destroyed)
    target_weapons: tuple = ()      # ... and the guns that can strike it (empty: any)
    damaged_effects: tuple = ()     # ... and the particle effects each copy sends out once struck, until destroyed
    damaged_stack: bool = False     # ... once, or once more with every strike (see Target.damaged_stack)

    def clone(self, **changes):
        """A copy that shares nothing with this entity (its animations and punch levels are copied too)."""
        changes.setdefault("animations", [replace(a) for a in self.animations])
        changes.setdefault("punch_levels", [replace(p) for p in self.punch_levels])
        return replace(self, **changes)

    @classmethod
    def from_dict(cls, data):
        """Read one entity from a file, replacing anything unusable with the default."""
        base = cls(float(data["x"]), float(data["y"]))
        if data.get("effect") == "self_revive":             # (the old self revive perk: part of quick revive now)
            data = {**data, "effect": "quick_revive", "amount": 2.0}
        return replace(base,
                       span=max(0, int(data.get("span", 0))),
                       tile=max(0, int(data.get("tile", base.tile))),
                       tiles_across=max(1, min(MAX_SPRITE_TILES, int(data.get("tiles_across", 1)))),
                       tiles_down=max(1, min(MAX_SPRITE_TILES, int(data.get("tiles_down", 1)))),
                       mode=data.get("mode") if data.get("mode") in ENTITY_MODES else base.mode,
                       effect=data.get("effect") if data.get("effect") in ENTITY_EFFECTS else base.effect,
                       amount=float(data.get("amount", base.amount)),
                       respawn=max(0.0, float(data.get("respawn", base.respawn))),
                       size=max(0.05, float(data.get("size", base.size))),
                       lift=float(data.get("lift", base.lift)),
                       animations=[Animation.from_dict(a) for a in data.get("animations", [])
                                   if isinstance(a, dict)],
                       item=str(data.get("item", ""))[:MAX_NAME], gun=str(data.get("gun", ""))[:MAX_NAME],
                       ammo=str(data.get("ammo", ""))[:MAX_NAME],
                       price=max(0.0, min(MAX_MONEY, float(data.get("price", 0.0)))),
                       use_key=data.get("use_key") is True,
                       counter=str(data.get("counter", ""))[:MAX_NAME],
                       box_guns=tuple(str(n)[:MAX_NAME] for n in data.get("box_guns", ())
                                      if isinstance(n, str) and n)[:MAX_BOX_GUNS]
                       if isinstance(data.get("box_guns"), list) else (),
                       box_spin=max(BOX_SPIN[0], min(BOX_SPIN[1], float(data.get("box_spin", base.box_spin)))),
                       box_wait=max(BOX_WAIT[0], min(BOX_WAIT[1], float(data.get("box_wait", base.box_wait)))),
                       punch_levels=punch_levels_from(data), punch_repeat=data.get("punch_repeat") is True,
                       shown=bool(data.get("shown", base.shown)), emits=str(data.get("emits", ""))[:MAX_NAME],
                       emits_override=bool(data.get("emits_override", False)),
                       emits_offset_x=float(data.get("emits_offset_x", 0.0)),
                       emits_offset_y=float(data.get("emits_offset_y", 0.0)),
                       emits_offset_z=float(data.get("emits_offset_z", 0.0)),
                       light=str(data.get("light", ""))[:MAX_NAME], glow=own_glow_from(data.get("glow")),
                       **picture_color_from(data),
                       name=str(data.get("name", ""))[:MAX_NAME], prefab=str(data.get("prefab", ""))[:MAX_NAME],
                       wall=data.get("wall") if data.get("wall") in WALL_LABELS else "",
                       elevation=max(-MAX_ELEVATION, min(MAX_ELEVATION, float(data.get("elevation", 0.0)))),
                       shootable=data.get("shootable") is True,
                       target_health=number_field(data, "target_health", 100.0, 0.0, MAX_TARGET_HEALTH),
                       target_weapons=weapon_names(data.get("target_weapons")),
                       damaged_effects=damaged_effects_from(data), damaged_stack=data.get("damaged_stack") is True)


def shot_name(entity):
    """The name a shootable item's events are about ("shot:<name>", "destroyed:<name>"): its prefab's, so one set
    of triggers covers every copy; "Item" for an item of no prefab."""
    return entity.prefab or entity.name or "Item"


GAME_MODES = ("ffa", "teams", "coop", "bomb", "koth", "zombies", "gungame")
GAME_MODE_LABELS = {"ffa": "Free for all", "teams": "Two teams", "coop": "Co-op", "bomb": "Bomb defusal",
                    "koth": "King of the Hill", "zombies": "Zombies", "gungame": "Gun Game"}
BUY_COSTS = ("free", "money", "score")
BUY_COST_LABELS = {"free": "Free", "money": "Money", "score": "Score"}
MAX_LOBBY_NAME = 128                            # characters in a lobby map's file name (MapSettings.lobby_map)
DEATH_CAM_WHO = ("team", "all")                 # who a knocked-out player may watch (MapSettings.death_cam_who)
DEATH_CAM_WHO_LABELS = {"team": "Teammates only", "all": "All teams"}
BULLET_MODES = ("per_gun", "raycast", "fly")    # whether bullets fly or strike at once (MapSettings.bullets)
BULLET_MODE_LABELS = {"per_gun": "As each gun says", "raycast": "All raycast (strike at once)",
                      "fly": "All fly (speed of the ammo)"}
HEALTH_DISPLAYS = ("number", "bar", "vignette")   # how the HUD shows a player's health (MapSettings.health_display)
HEALTH_DISPLAY_LABELS = {"number": "Number", "bar": "Health bar", "vignette": "Red around the screen"}
BUY_KINDS = ("gun", "item", "health", "throwable")   # (no ammo: guns come with theirs, filled each bomb defusal round)
BUY_KIND_LABELS = {"gun": "A gun", "item": "Inventory item", "health": "Health", "throwable": "Throwables"}
MAX_BUY_ITEMS = 40                              # entries a buy menu may have
MAX_MONEY = 1000000.0
DEFUSE_KIT = "Defuse kit"                       # the inventory item that makes defusing faster (sell it as an item)
# Bomb defusal settings that are numbers: (lowest, highest). Their defaults are Counter-Strike's.
BOMB_NUMBERS = {"freeze_time": (0.0, 120.0), "round_time": (10.0, 1800.0), "buy_time": (0.0, 1800.0),
                "bomb_time": (5.0, 600.0), "plant_time": (0.0, 30.0), "defuse_time": (0.0, 60.0),
                "kit_defuse_time": (0.0, 60.0), "round_end_time": (1.0, 60.0), "max_rounds": (1.0, 99.0),
                "bomb_damage": (0.0, 100000.0), "bomb_radius": (1.0, 200.0), "win_money": (0.0, MAX_MONEY),
                "bomb_win_money": (0.0, MAX_MONEY), "loss_money": (0.0, MAX_MONEY), "loss_bonus": (0.0, MAX_MONEY),
                "max_loss_money": (0.0, MAX_MONEY), "plant_money": (0.0, MAX_MONEY),
                "objective_money": (0.0, MAX_MONEY), "money_cap": (0.0, MAX_MONEY)}
# King of the Hill settings: (lowest, highest). Their defaults are Team Fortress 2's.
KOTH_NUMBERS = {"hill_time": (10.0, 3600.0), "unlock_time": (0.0, 600.0), "capture_time": (0.5, 300.0),
                "capture_bonus": (0.0, 600.0), "decay_time": (1.0, 600.0), "respawn_time": (0.0, 60.0),
                "win_limit": (1.0, 99.0)}
# Zombies settings that are numbers: (lowest, highest).
ZOMBIE_NUMBERS = {"extra_per_player": (0.0, 5.0), "intermission": (0.0, 300.0),
                  "game_over_time": (1.0, 60.0), "bleed_out": (1.0, 600.0), "revive_time": (0.1, 60.0),
                  "revive_reward": (0.0, MAX_MONEY), "revive_health": (1.0, 10000.0), "downed_speed": (0.0, 3.0),
                  "revive_grace": (0.0, 30.0), "round_money": (0.0, MAX_MONEY), "drop_chance": (0.0, 100.0),
                  "drop_time": (1.0, 600.0), "power_time": (1.0, 600.0)}
# Zombies' power-ups, dropped by killed enemies (see zombies.ZombieRound.drop), and what each looks like by default:
# its atlas tile (make_atlas.py: the bullet, the gem, the coin, the key, the wood). MapSettings.<name>_tile.
POWER_UPS = ("max_ammo", "insta_kill", "double_points", "nuke", "carpenter")
POWER_UP_LABELS = {"max_ammo": "Max ammo", "insta_kill": "Insta-kill", "double_points": "Double points",
                   "nuke": "Nuke", "carpenter": "Carpenter"}
POWER_UP_TILES = {"max_ammo": 14, "insta_kill": 10, "double_points": 12, "nuke": 13, "carpenter": 2}
ZOMBIE_COUNT = [[1, 6], [5, 18], [10, 40], [20, 110]]      # round -> enemies in it
ZOMBIE_HEALTH = [[1, 1.0], [10, 2.0], [20, 4.0]]            # round -> what their health is multiplied by
ZOMBIE_ALIVE = [[1, 12], [10, 30], [20, 60]]                # round -> the most in the map at once
ZOMBIE_INTERVAL = [[1, 2.0], [10, 1.0], [20, 0.5]]          # round -> seconds between one coming in and the next
ZOMBIE_CURVES = {"zombie_count": ZOMBIE_COUNT, "zombie_health": ZOMBIE_HEALTH, "max_alive": ZOMBIE_ALIVE,
                 "spawn_interval": ZOMBIE_INTERVAL}              # MapSettings' curves and their defaults
# Each zombies curve (and an enemy's weight): (lowest, highest) value.
CURVE_LIMITS = {"zombie_count": (0.0, 10000.0), "zombie_health": (0.01, 1000.0), "max_alive": (1.0, 500.0),
                "spawn_interval": (0.0, 60.0), "weight": (0.0, 1000.0)}


@dataclass
class BuyItem:
    """One entry of a map's buy menu (MapSettings.buy_items): what clicking it gives and what it costs.

    name     what the button says ("" names it after what it gives)
    kind     gun: hands out the gun named `gun` (as a "Give a gun" item does); item: `amount` of the inventory item
             `item`; health: +`amount` health (up to the most); throwable: `amount` of the Throwable named `item` (up
             to its max_carry). Ammo is not sold (an older map's ammo entries are left out when it is read)
    price    what it costs, in the menu's currency (MapSettings.buy_cost); nothing when the menu is free
    tile     the atlas tile shown beside it (-1: the gun's own picture, or none)
    team     0: everyone can buy it; T_TEAM / CT_TEAM: in a mode with teams, only that team's players see and can
             buy it (in a mode without teams everyone can)"""
    name: str = ""
    kind: str = "gun"
    gun: str = ""
    item: str = ""
    amount: float = 1.0
    price: float = 100.0
    tile: int = -1
    team: int = 0

    def offered_to(self, team, has_teams):
        """Whether a player on `team` sees and can buy this entry (`has_teams`: the map's mode has teams)."""
        return not has_teams or self.team == 0 or self.team == team

    def label(self):
        """What the button says: its name, or what it gives."""
        if self.name:
            return self.name
        if self.kind == "gun":
            return self.gun or "(no gun)"
        if self.kind == "item":
            return f"{self.amount:g} x {self.item or 'Item'}"
        if self.kind == "throwable":
            return f"{self.amount:g} x {self.item or '(no throwable)'}"
        return f"+{self.amount:g} health"

    @classmethod
    def from_dict(cls, data):
        base = cls()

        def number(key, low, high):
            try:
                return max(low, min(high, float(data.get(key, getattr(base, key)))))
            except (TypeError, ValueError):
                return getattr(base, key)
        return cls(name=str(data.get("name", ""))[:MAX_NAME],
                   kind=data.get("kind") if data.get("kind") in BUY_KINDS else base.kind,
                   gun=str(data.get("gun", ""))[:MAX_NAME],
                   item=str(data.get("item", ""))[:MAX_NAME], amount=number("amount", 0.0, 100000.0),
                   price=number("price", 0.0, MAX_MONEY), tile=int(number("tile", -1, MAX_TILE)),
                   team=data.get("team") if data.get("team") in SPAWN_TEAMS else 0)


START_KINDS = ("gun", "item", "ammo", "throwable")
START_KIND_LABELS = {"gun": "A gun", "item": "Inventory item", "ammo": "Ammo", "throwable": "Throwables"}
MAX_START_ITEMS = 64                            # entries a map's starting loadout may have
MAX_GUN_LIST = 64                               # guns on a Gun Game ladder


@dataclass
class StartItem:
    """One thing every player starts (and comes back) with (MapSettings.start_items).

    kind     gun: the gun named `name` (with its own spare rounds, as picking it up gives); item: `amount` of the
             inventory item `name`; ammo: `amount` spare rounds of the ammo type `name` ("" is the default bullet);
             throwable: `amount` of the Throwable named `name` (up to its max_carry)
    name     which gun, item or ammo type
    amount   how many (items and ammo; a gun is one)"""
    kind: str = "gun"
    name: str = ""
    amount: float = 1.0

    def label(self):
        if self.kind == "gun":
            return self.name or "(no gun)"
        if self.kind == "item":
            return f"{self.amount:g} x {self.name or 'Item'}"
        if self.kind == "throwable":
            return f"{self.amount:g} x {self.name or '(no throwable)'}"
        return f"{self.amount:g} {self.name or 'default'} rounds"

    @classmethod
    def from_dict(cls, data):
        try:
            amount = max(0.0, min(100000.0, float(data.get("amount", 1.0))))
        except (TypeError, ValueError):
            amount = 1.0
        return cls(kind=data.get("kind") if data.get("kind") in START_KINDS else "gun",
                   name=str(data.get("name", ""))[:MAX_NAME], amount=amount)


@dataclass
class MapSettings:
    """How a map is played, set in the editor's Map settings section and saved with the map.

    mode           ffa: everyone against everyone; teams: players are split into two teams as they join (a
                   teammate's name shows white); coop: everyone on one team
    friendly_fire  whether bullets and blasts hurt teammates (a player's own blast always hurts them)
    max_health     the health every player starts and comes back with
    hit_zones      whether where a bullet strikes a body counts (headshots): a shot to the head of a player or an
                   enemy does the gun's head_mult times its damage, one to the legs its legs_mult (an enemy kind's own
                   head_mult multiplies a head shot too, and a kill by one pays its head_kill_reward)
    bullets        per_gun: each gun's bullets fly or are raycast as its Bullets setting (Gun.raycast) says;
                   raycast / fly: every gun's single and multi shots are raycast, or fly, whatever the gun says.
                   Projectiles and melee swings are never raycast (see hitscan)
    health_display how the HUD shows a player's health (HEALTH_DISPLAYS): number: just the number; bar: a health
                   bar; vignette: a see-through red round the edge of the screen, stronger the less is left
    regen_rate     health a player gets back each second by themselves (0: none), up to their max health; not while
                   downed (zombies) or out
    regen_delay    seconds after being hurt before regen_rate starts giving health back
    start_money    money a player has when they first join (money, like score, is kept when knocked out)
    kill_score, kill_money   what knocking out an opponent earns
    start_items    what every player starts and comes back with (StartItem: guns, inventory items, ammo), in order;
                   the first gun is the one in their hands. A map from before this had one `start_gun`
    buy_menu       whether players can open the buy menu (B in the game)
    buy_cost       free: everything in it is free; money / score: each entry costs its price in that, and is
                   only given when the player has enough (score spent on buying goes down)
    buy_items      the menu's entries (BuyItem), in the order they are listed
    respawn_delay  free for all, two teams, co-op and Gun Game: how long a knocked-out player waits before coming
                   back (0: at once). King of the Hill has its own respawn_time
    death_cam      whether a player out of a round (bomb defusal) or waiting to respawn can watch the living players
                   through their eyes; off, they only see where they were knocked out
    death_cam_who  team: only their teammates can be watched; all: their teammates first, then the other team (free
                   for all has no teammates: everyone can be watched)
    lobby_map      the file name of another map in this map's folder ("" for none): hosting this map starts everyone
                   there, until they have all been ready for lobby.READY_TIME seconds, then moves them all here (see
                   lobby.py; that map's own lobby_map is not used)

    Bomb defusal (mode "bomb", see bomb.py): team 1 (T) plants the bomb in a bomb site (the site layer), team 2 (CT)
    stops them or defuses it. Times are in seconds, distances in cells, and the defaults are Counter-Strike's.
    freeze_time      at the start of a round nobody can move (they can look around and buy)
    round_time       how long a round lasts after the freeze time; when it runs out without a plant, CT win
    buy_time         how long after the freeze time the buy menu stays open (it is open during the freeze too)
    bomb_time        a planted bomb explodes this long after it was planted
    plant_time, defuse_time, kit_defuse_time   how long the use key (E) is held to plant, to defuse, and to
                     defuse with a DEFUSE_KIT in the inventory
    round_end_time   the pause after a round is decided, before the next one starts
    max_rounds       rounds in a match: the teams swap sides after half of them, and the first team to win
                     more than half wins the match (a new match then starts)
    bomb_damage, bomb_radius   the explosion: full damage at the bomb, falling away to almost none at the radius;
                     walls do not stop it
    bomb_effect, bomb_light    the particle effect and light the explosion plays ("" for none)
    win_money        every player of the team that won the round gets this (bomb_win_money for winning by the
                     bomb exploding or being defused)
    loss_money, loss_bonus, max_loss_money   the losing team gets loss_money, plus loss_bonus for each round
                     lost in a row before this one, at most max_loss_money
    plant_money      every T gets this when the bomb was planted but they lost the round
    objective_money  the player who plants, or defuses, the bomb gets this
    money_cap        nobody can have more money than this

    King of the Hill (mode "koth", see koth.py): team 1 (RED) and team 2 (BLU) fight over one capture point (the
    site layer's HILL_SITE cells). Owning it runs down the owner's own clock; the first team whose clock reaches
    zero wins the round. Defaults are Team Fortress 2's, but for capture_bonus, which it does not have.
    hill_time        each team's clock at the start of a round
    unlock_time      the point is locked (nobody can capture it) this long after a round starts
    capture_time     how long one player standing on the point alone takes to capture it (more players are faster)
    capture_bonus    seconds added to a team's clock (up to hill_time) each time it captures the point
    decay_time       how long capture progress takes to drain away when nobody stands on the point
    respawn_time     how long a knocked out player waits before coming back at their team's spawn points
    win_limit        rounds a team has to win to win the match (a new match then starts)
    round_end_time   (shared with bomb defusal) the pause after a round is won, before the next one

    Zombies (mode "zombies", see zombies.py): everyone on one team against rounds of enemies (Level.enemies) coming
    in at the ENEMY_SPAWN spawners. A round is over when all its enemies are dead; the game when every player is.
    zombie_count     a curve (see curve_at) of round -> how many enemies come in that round
    zombie_health    a curve of round -> what each enemy's health is multiplied by
    max_alive        a curve of round -> at most this many enemies are in the map at once (the rest wait their turn)
    spawn_interval   a curve of round -> seconds between one enemy coming in and the next
    extra_per_player each player beyond the first adds this share to a round's enemies and to the most at once
                     (0.5: two players face half as many again)
    Which kind each enemy coming in is, is picked by the kinds' weights for the round (Enemy.weight).
    intermission     seconds between rounds (and before the first)
    game_over_time   seconds the game over message shows before a new game starts
    round_money      money every player gets when a round is cleared
    A player at 0 health goes down instead of out while someone else is still standing: they crawl at
    downed_speed (cells per second), can shoot when downed_can_shoot, and are out (until the next round) after
    bleed_out seconds unless a teammate revives them by holding the use key (E) beside them for revive_time.
    The reviver earns revive_reward; the revived player gets up with revive_health and cannot be hurt by enemies for
    revive_grace seconds. Nobody standing is game over (alone, going down is). Players who were out come back at
    the next round with only what a new player carries, unless keep_guns.
    drop_chance      the chance (percent) that an enemy a player kills drops a power-up (POWER_UPS), one picked at
                     random of those that can drop; it lies there for drop_time seconds (blinking toward the end)
                     and the first player standing to walk into it picks it up, for everyone:
                     max ammo     every player's guns get their spare rounds back (as many as they come with)
                     insta-kill   for power_time seconds any hit kills an enemy
                     double points  for power_time seconds hits, kills and rebuilding earn twice as much
                     nuke         every enemy in the map dies, and every player earns NUKE_MONEY (zombies.py)
                     carpenter    every barricade is boarded up again, and every player earns CARPENTER_MONEY
    max_ammo_tile, insta_kill_tile, double_points_tile, nuke_tile, carpenter_tile
                     each power-up's picture in the atlas; -1: that one never drops (carpenter never does on a map
                     without barricades)
    juggernaut_tile, quick_revive_tile, double_tap_tile, fast_hands_tile
                     (any mode) the icon the HUD shows for a player who has that perk: its atlas tile; -1: a plain
                     placeholder badge

    Gun Game (mode "gungame", see gungame.py): everyone against everyone. Each player holds a gun of gun_list (the
    names of guns, in order), besides the starting loadout, starting with the first; every kill moves them to the
    next, and the first to make a kill on the last gun wins. The winner shows for round_end_time, then a new game
    starts on the first gun."""
    mode: str = "ffa"
    friendly_fire: bool = False
    max_health: float = 100.0
    health_display: str = "number"
    hit_zones: bool = False
    bullets: str = "per_gun"
    regen_rate: float = 0.0
    regen_delay: float = 5.0
    start_money: float = 0.0
    kill_score: float = 0.0
    kill_money: float = 0.0
    start_items: list = field(default_factory=list)
    buy_menu: bool = False
    buy_cost: str = "money"
    buy_items: list = field(default_factory=list)
    respawn_delay: float = 0.0
    death_cam: bool = True
    death_cam_who: str = "team"
    lobby_map: str = ""
    freeze_time: float = 15.0
    round_time: float = 115.0
    buy_time: float = 20.0
    bomb_time: float = 40.0
    plant_time: float = 3.2
    defuse_time: float = 10.0
    kit_defuse_time: float = 5.0
    round_end_time: float = 7.0
    max_rounds: float = 24.0
    bomb_damage: float = 500.0
    bomb_radius: float = 27.0
    bomb_effect: str = ""
    bomb_light: str = ""
    win_money: float = 3250.0
    bomb_win_money: float = 3500.0
    loss_money: float = 1400.0
    loss_bonus: float = 500.0
    max_loss_money: float = 3400.0
    plant_money: float = 800.0
    objective_money: float = 300.0
    money_cap: float = 16000.0
    hill_time: float = 180.0
    unlock_time: float = 30.0
    capture_time: float = 10.0
    capture_bonus: float = 10.0
    decay_time: float = 90.0
    respawn_time: float = 5.0
    win_limit: float = 2.0
    zombie_count: list = field(default_factory=lambda: [list(p) for p in ZOMBIE_COUNT])
    zombie_health: list = field(default_factory=lambda: [list(p) for p in ZOMBIE_HEALTH])
    max_alive: list = field(default_factory=lambda: [list(p) for p in ZOMBIE_ALIVE])
    spawn_interval: list = field(default_factory=lambda: [list(p) for p in ZOMBIE_INTERVAL])
    extra_per_player: float = 0.5
    intermission: float = 10.0
    game_over_time: float = 8.0
    round_money: float = 0.0
    bleed_out: float = 30.0
    revive_time: float = 3.0
    revive_reward: float = 100.0
    revive_health: float = 50.0
    downed_speed: float = 0.6
    revive_grace: float = 2.0
    downed_can_shoot: bool = True
    keep_guns: bool = False
    drop_chance: float = 2.0
    drop_time: float = 30.0
    power_time: float = 30.0
    max_ammo_tile: int = POWER_UP_TILES["max_ammo"]
    insta_kill_tile: int = POWER_UP_TILES["insta_kill"]
    double_points_tile: int = POWER_UP_TILES["double_points"]
    nuke_tile: int = POWER_UP_TILES["nuke"]
    carpenter_tile: int = POWER_UP_TILES["carpenter"]
    juggernaut_tile: int = PERK_TILES["juggernaut"]
    quick_revive_tile: int = PERK_TILES["quick_revive"]
    double_tap_tile: int = PERK_TILES["double_tap"]
    fast_hands_tile: int = PERK_TILES["fast_hands"]
    gun_list: list = field(default_factory=list)

    def copy(self):
        return replace(self, buy_items=[replace(b) for b in self.buy_items], start_items=[replace(i) for i in self.start_items],
                       gun_list=list(self.gun_list),
                       **{name: [list(p) for p in getattr(self, name)] for name in ZOMBIE_CURVES})

    def uses_money(self):
        """True if money means anything on this map (so the HUD shows it)."""
        return (self.buy_menu and self.buy_cost == "money") or self.start_money > 0 or self.kill_money > 0 \
            or self.mode == "zombies"                   # (zombies pay for every hit and kill)

    def hitscan(self, gun):
        """Whether `gun`'s shots strike at once (raycast) on this map rather than fly as bullets: as the gun says
        (Gun.hitscan), unless `bullets` makes every gun's raycast or fly. Only a single or multi shot can be."""
        if gun.shot not in ("single", "multi"):
            return False
        return gun.raycast if self.bullets == "per_gun" else self.bullets == "raycast"

    def has_waiting(self):
        """True if knocked-out players are out for a while (bomb defusal, King of the Hill, or a respawn delay), so
        the death camera means something."""
        return self.mode in ("bomb", "koth", "zombies") or (self.mode in ("ffa", "teams", "coop", "gungame")
                                                            and self.respawn_delay > 0)

    def has_teams(self):
        """True if players are split into two teams (two teams, bomb defusal and King of the Hill)."""
        return self.mode in ("teams", "bomb", "koth")

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        """Map settings from a file, replacing anything unusable with the default."""
        base = cls()
        if not isinstance(data, dict):
            return base

        def number(key, low, high, cast=float):
            try:
                return cast(max(low, min(high, float(data.get(key, getattr(base, key))))))
            except (TypeError, ValueError):
                return getattr(base, key)
        items = data.get("buy_items", [])
        start = data.get("start_items")
        if not isinstance(start, list):                 # (an older map's one starting gun)
            gun = str(data.get("start_gun", "") or "")[:MAX_NAME]
            start = [{"kind": "gun", "name": gun}] if gun else []
        return cls(mode=data.get("mode") if data.get("mode") in GAME_MODES else base.mode,
                   friendly_fire=bool(data.get("friendly_fire", base.friendly_fire)),
                   max_health=number("max_health", 1.0, 10000.0),
                   health_display=data.get("health_display") if data.get("health_display") in HEALTH_DISPLAYS
                   else base.health_display,
                   bullets=data.get("bullets") if data.get("bullets") in BULLET_MODES else base.bullets,
                   hit_zones=bool(data.get("hit_zones", base.hit_zones)),
                   regen_rate=number("regen_rate", 0.0, 10000.0),
                   regen_delay=number("regen_delay", 0.0, 60.0), start_money=number("start_money", 0.0, MAX_MONEY),
                   kill_score=number("kill_score", 0.0, MAX_MONEY), kill_money=number("kill_money", 0.0, MAX_MONEY),
                   start_items=[StartItem.from_dict(i) for i in start if isinstance(i, dict)][:MAX_START_ITEMS],
                   buy_menu=bool(data.get("buy_menu", base.buy_menu)),
                   buy_cost=data.get("buy_cost") if data.get("buy_cost") in BUY_COSTS else base.buy_cost,
                   buy_items=[BuyItem.from_dict(b) for b in items
                              if isinstance(b, dict) and b.get("kind") != "ammo"][:MAX_BUY_ITEMS]
                   if isinstance(items, list) else [],
                   respawn_delay=number("respawn_delay", 0.0, 60.0),
                   death_cam=bool(data.get("death_cam", base.death_cam)),
                   death_cam_who=data.get("death_cam_who") if data.get("death_cam_who") in DEATH_CAM_WHO
                   else base.death_cam_who,
                   lobby_map=lobby_file(data.get("lobby_map")),
                   bomb_effect=str(data.get("bomb_effect", ""))[:MAX_NAME],
                   bomb_light=str(data.get("bomb_light", ""))[:MAX_NAME],
                   **{key: number(key, low, high) for key, (low, high) in BOMB_NUMBERS.items()},
                   **{key: number(key, low, high) for key, (low, high) in KOTH_NUMBERS.items()},
                   downed_can_shoot=bool(data.get("downed_can_shoot", base.downed_can_shoot)),
                   keep_guns=bool(data.get("keep_guns", base.keep_guns)),
                   gun_list=[str(name)[:MAX_NAME] for name in data.get("gun_list", [])
                             if isinstance(name, str)][:MAX_GUN_LIST] if isinstance(data.get("gun_list"), list) else [],
                   **{name: read_curve(data.get(name), default, *CURVE_LIMITS[name])
                      for name, default in ZOMBIE_CURVES.items()},
                   **{key: number(key, low, high) for key, (low, high) in ZOMBIE_NUMBERS.items()},
                   **{f"{name}_tile": number(f"{name}_tile", -1, MAX_TILE, int) for name in POWER_UPS + PERKS})


def lobby_file(name):
    """A lobby map's file name as it may be used: a .json file name with no folder in it ("" for anything else)."""
    if not isinstance(name, str) or not name.lower().endswith(".json") or len(name) > MAX_LOBBY_NAME:
        return ""
    return name if os.path.basename(name.replace("\\", "/")) == name else ""


def mounted_position(cx, cy, wall):
    """(x, y) of an item in cell (cx, cy) hung on the wall on side `wall` of the cell (its middle for "")."""
    dx, dy = SIDE_VECTORS.get(wall, (0, 0))
    return cx + 0.5 + dx * (0.5 - WALL_GAP), cy + 0.5 + dy * (0.5 - WALL_GAP)


def wall_facing(wall):
    """The map angle an item hung on side `wall` of its cell faces: away from the wall, into the cell."""
    dx, dy = SIDE_VECTORS[wall]
    return math.atan2(-dy, -dx)


def side_band(level, x, y, side):
    """(from, to): the world heights the own texture on side `side` of the wall at (x, y) covers. A band that
    starts at 0 reaches down to the wall's foot, and one that ends at 0 up to its top, whatever those are."""
    low, high = level.get(f"side_{side}_from", x, y), level.get(f"side_{side}_to", x, y)
    floor = level.wall_floor(x, y)
    base = level.wall_base(x, y) if floor == 0 else level.get(grid_name("floor_h", floor), x, y)
    return (base + low if low > 0 else -1e9), (base + high if high > 0 else 1e9)


def grid_name(layer, floor):
    """Name of the stored grid for an edit layer on a floor (walls are shared by all floors)."""
    return layer if layer in SHARED_LAYERS or floor == 0 else f"{layer}{floor + 1}"


def split_grid_name(name):
    """(layer, floor) for a stored grid name, the inverse of grid_name."""
    layer = name.rstrip("0123456789")
    digits = name[len(layer):]
    return layer, (int(digits) - 1 if digits else 0)


def default_for(name):
    """Value of a grid cell that nobody has edited."""
    layer, floor = split_grid_name(name)
    return (_GROUND_DEFAULTS if floor == 0 else _UPPER_DEFAULTS)[layer]


class _Defaults:
    """DEFAULTS["floor_h2"] etc.: the default value for any stored grid name."""

    def __getitem__(self, name):
        return default_for(name)


DEFAULTS = _Defaults()


def default_floor_name(index):
    return f"Floor {index + 1}"


class Level:
    def __init__(self, grids, start_x=1.5, start_y=1.5, start_angle=0.0, start_span=0, names=None,
                 entities=None, guns=None, ammo_types=None, prefabs=None, effects=None, lights=None, ambient=1.0,
                 spawners=None, settings=None, enemies=None, barricades=None, barricade_kinds=None, doors=None,
                 door_kinds=None, interacts=None, counters=None, triggers=None, glows=None, throwables=None,
                 targets=None, rail_kinds=None, rails=None):
        self.grids = grids
        self.targets = list(targets or [])          # groups of cells that can be shot (see Target; zombies mode)
        self.rail_kinds = list(rail_kinds or [])    # types of thin wall: railings, fences (see RailKind)
        self.rails = list(rails or [])              # ... and their pieces, on cell edges (see Rail)
        self.throwables = list(throwables or [])    # what players throw: grenades and the like (see Throwable)
        self.glows = list(glows or [])              # glow effects defined for this map (see Glow)
        self.interacts = list(interacts or [])      # places players use with E (see Interact; zombies mode)
        self.counters = list(counters or [])        # numbers kept through a game (see Counter)
        self.triggers = list(triggers or [])        # what happens when (see Trigger)
        self.door_kinds = list(door_kinds or [])    # saved doors to place more of (DoorKind)
        self.doors = list(doors or [])              # doors that open during a game (see Door; zombies mode)
        self.barricade_kinds = list(barricade_kinds or [])     # saved barricades to place more of (BarricadeKind)
        self.barricades = list(barricades or [])    # boarded-up openings (see Barricade; zombies mode)
        self.enemies = list(enemies or [])          # kinds of enemy defined for this map (see Enemy; zombies mode)
        self.settings = settings or MapSettings()   # how the map is played (see MapSettings)
        self.spawners = list(spawners or [])        # where players come into the game (see Spawner)
        self.lights = list(lights or [])            # lights defined for this map (see Light)
        self.ambient = ambient                      # how bright the map is without lights: 1 is as before, less is dark
        self.effects = list(effects or [])          # particle effects defined for this map (see Effect)
        self.guns = list(guns or [])                # weapons defined for this map (see Gun)
        self.ammo_types = list(ammo_types or [])    # kinds of ammunition defined for this map (see AmmoType)
        self.prefabs = list(prefabs or [])          # reusable items defined for this map (see Entity)
        self.entities = list(entities or [])        # items in the world (see Entity)
        self.start_x, self.start_y = start_x, start_y
        self.start_angle = start_angle              # radians, 0 faces +x (right on the grid)
        self.start_span = start_span                # index of the floor the player starts on
        if names is None:                           # infer the floors from the grids present
            count = 1 + max((split_grid_name(n)[1] for n in grids), default=0)
            names = [default_floor_name(i) for i in range(count)]
        self.names = list(names)

    # ----------------------------------------------------------- construction

    @classmethod
    def blank(cls, width, height, border=1, floors=1):
        """An empty map: open space, optionally walled in, with `floors` floors (at least 1)."""
        level = cls({name: [[default_for(name)] * width for _ in range(height)] for name in SHARED_LAYERS},
                    names=[])
        for _ in range(max(1, floors)):
            level.add_floor()
        if border:
            level.fill_border(border)
        return level

    def copy(self):
        return Level({k: [row[:] for row in g] for k, g in self.grids.items()},
                     self.start_x, self.start_y, self.start_angle, self.start_span, self.names,
                     [e.clone() for e in self.entities], [replace(g) for g in self.guns],
                     [replace(a) for a in self.ammo_types], [p.clone() for p in self.prefabs],
                     [replace(f) for f in self.effects], [replace(light) for light in self.lights], self.ambient,
                     [replace(s) for s in self.spawners], self.settings.copy(), [e.clone() for e in self.enemies],
                     [replace(b, stages=list(b.stages)) for b in self.barricades],
                     [k.clone() for k in self.barricade_kinds], [replace(d) for d in self.doors],
                     [k.clone() for k in self.door_kinds], [replace(i) for i in self.interacts],
                     [replace(c) for c in self.counters], [t.clone() for t in self.triggers],
                     [replace(g) for g in self.glows], [replace(t) for t in self.throwables],
                     [t.clone() for t in self.targets], [k.clone() for k in self.rail_kinds],
                     [replace(r) for r in self.rails])

    def door_named(self, name):
        return next((d for d in self.doors if d.name == name), None)

    def interact_named(self, name):
        return next((i for i in self.interacts if i.name == name), None)

    def counter_named(self, name):
        return next((c for c in self.counters if c.name == name), None)

    def rename_weapon(self, old, new):
        """A gun was renamed `new` ("" deleted): the targets and shootable items it could strike follow (a deleted one
        comes off their lists, which may leave them struck by any weapon)."""
        def follow(names):
            return tuple(dict.fromkeys(new if n == old else n for n in names if new or n != old))
        for target in self.targets:
            target.weapons = follow(target.weapons)
        for thing in self.entities + self.prefabs:
            thing.target_weapons = follow(thing.target_weapons)

    def rail_kind_named(self, name):
        return next((k for k in self.rail_kinds if k.name == name), None)

    def rail_at(self, x, y, side, floor):
        """The index of the railing piece on that edge of that floor, or None."""
        return next((i for i, r in enumerate(self.rails) if (r.x, r.y, r.side, r.floor) == (x, y, side, floor)), None)

    def target_named(self, name):
        return next((t for t in self.targets if t.name == name), None)

    def target_at(self, x, y, floor=None):
        """The index of the first target with cell (x, y) on `floor` (None: on any floor), or None."""
        return next((i for i, t in enumerate(self.targets) if t.has(x, y, floor)), None)

    def without_targets(self, names, cells=()):
        """A copy of the level with the walls of the targets named in `names` erased (erase_wall) from their cells,
        and of each (name, x, y) of `cells` from that one cell of that target, on their floor or every floor: what a
        game looks like once triggers have removed those targets (and cells of targets)."""
        level = self.copy()
        cells = set(cells)
        for target in level.targets:
            for x, y in target.cells:
                if target.name not in names and (target.name, x, y) not in cells:
                    continue
                for floor in range(level.floor_count) if target.all_floors else (target.floor,):
                    level.erase_wall(x, y, floor)
        return level

    def targets_struck(self, x, y, floor):
        """The indices of every target that something struck in cell (x, y) on `floor` strikes."""
        return [i for i, t in enumerate(self.targets) if t.has(x, y, floor)]

    def rename_reference(self, kind, old, new):
        """Something a trigger can name was renamed: "door", "interact", "counter", "item", "target", "gun",
        "throwable", "ammo", "spawner" or "event". Every
        trigger's event, conditions and actions that named it name the new one ("" for deleted: those keep the old
        name, which no longer matches anything)."""
        events = {"door": ("door:",), "interact": ("used:",), "counter": ("counter:",), "item": ("picked:",),
                  "event": ("",), "target": ("shot:", "destroyed:"), "gun": (), "throwable": (), "ammo": (),
                  "effect": (), "light": (), "prefab": ("shot:", "destroyed:"), "spawner": ()}
        about = {"door": ("door_open", "door_closed", "open_door", "close_door"),
                 "counter": ("counter_at_least", "counter_below", "add_counter", "set_counter"),
                 "item": ("player_has", "team_has", "give_item", "take_item"), "event": ("event",), "interact": (),
                 "target": ("target_destroyed", "target_intact", "target_health_below", "damage_target",
                            "repair_target", "remove_target"),
                 "gun": ("player_has_gun", "give_gun", "take_gun"), "throwable": ("give_throwable", "take_throwable"),
                 "ammo": ("give_ammo",), "effect": ("effect",), "light": ("light",), "prefab": (),
                 "spawner": ("enable_spawner", "disable_spawner")}
        if kind == "gun" and not new:
            self.rename_weapon(old, new)
        if kind == "effect":                            # (targets' and items' While damaged effects too)
            for thing in self.targets + self.entities + self.prefabs:
                thing.damaged_effects = tuple(dict.fromkeys(new if n == old else n for n in thing.damaged_effects
                                                            if new or n != old))
        if kind in ("effect", "light"):                 # (an explosion's lists: a deleted one comes out of them)
            for action in (a for t in self.triggers for a in t.actions):
                listed = "effects" if kind == "effect" else "lights"
                setattr(action, listed, tuple(new if n == old else n for n in getattr(action, listed) if new or n != old))
        if not new:
            return
        for trigger in self.triggers:
            for prefix in events[kind]:
                if trigger.on == prefix + old:
                    trigger.on = prefix + new
            for thing in trigger.conditions + trigger.actions:
                if thing.kind in about[kind] and thing.name == old:
                    thing.name = new
            for action in trigger.actions:
                if kind in ("interact", "target") and action.at == old:
                    action.at = new
        if kind == "item":
            for interact in self.interacts:
                if interact.needs == old:
                    interact.needs = new
        if kind == "counter":
            for thing in self.entities + self.prefabs:
                if thing.counter == old:
                    thing.counter = new
        if kind == "gun":
            self.rename_weapon(old, new)

    def door_kind_named(self, name):
        return next((k for k in self.door_kinds if k.name == name), None)

    def apply_door_kinds(self):
        """Give every door placed from a saved type that type's settings. One whose type no longer exists is
        detached: it keeps the settings it last had."""
        for door in self.doors:
            kind = self.door_kind_named(door.kind) if door.kind else None
            if kind is None:
                door.kind = ""
                continue
            for key in DOOR_KIND_FIELDS:
                setattr(door, key, getattr(kind, key))

    def door_groups(self):
        """The doors that act as one: [[index, ...], ...], each group the doors whose rectangles touch (side by side
        or corner to corner) on a floor they share, in order of their first index, which is the one whose settings
        count."""
        def touch(a, b):
            return (a.shares_floor(b) and a.x - 1 <= b.x + b.width - 1 and b.x <= a.x + a.width
                    and a.y - 1 <= b.y + b.height - 1 and b.y <= a.y + a.height)
        seen, groups = set(), []
        for i in range(len(self.doors)):
            if i in seen:
                continue
            group, todo = [], [i]
            seen.add(i)
            while todo:
                j = todo.pop()
                group.append(j)
                for k, other in enumerate(self.doors):
                    if k not in seen and touch(self.doors[j], other):
                        seen.add(k)
                        todo.append(k)
            groups.append(sorted(group))
        return groups

    def door_leader(self, index):
        """The index of the door whose settings count for door `index` (the first of its group)."""
        return next((g[0] for g in self.door_groups() if index in g), index)

    def door_at(self, x, y, floor=None):
        """The index of the door covering cell (x, y) on `floor` (None: on any floor), or None."""
        return next((i for i, d in enumerate(self.doors)
                     if d.x <= x < d.x + d.width and d.y <= y < d.y + d.height
                     and (floor is None or d.on_floor(floor))), None)

    def door_overlaps(self, door, skip=None):
        """True if another door (not `skip`) covers one of `door`'s cells on a floor they share."""
        return any(other is not skip and other.shares_floor(door) and other.x < door.x + door.width
                   and door.x < other.x + other.width and other.y < door.y + door.height
                   and door.y < other.y + other.height for other in self.doors)

    def barricade_kind_named(self, name):
        return next((k for k in self.barricade_kinds if k.name == name), None)

    def apply_barricade_kinds(self):
        """Give every barricade placed from a saved type that type's settings. One whose type no longer exists is
        detached: it keeps the settings it last had."""
        for barricade in self.barricades:
            kind = self.barricade_kind_named(barricade.kind) if barricade.kind else None
            if kind is None:
                barricade.kind = ""
                continue
            for key in BARRICADE_KIND_FIELDS:
                value = getattr(kind, key)
                setattr(barricade, key, list(value) if isinstance(value, list) else value)

    def barricade_groups(self):
        """The barricades that act as one: [[index, ...], ...], each group the barricades joined cell to cell (side
        by side or corner to corner) on the same floor, in order of their first index, which is the one whose settings
        count."""
        at = {(b.x, b.y, b.floor): i for i, b in enumerate(self.barricades)}
        seen, groups = set(), []
        for i, b in enumerate(self.barricades):
            if i in seen:
                continue
            group, todo = [], [(b.x, b.y)]
            seen.add(i)
            while todo:
                x, y = todo.pop()
                group.append(at[(x, y, b.floor)])
                for nx, ny in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy):
                    j = at.get((nx, ny, b.floor))
                    if j is not None and j not in seen:
                        seen.add(j)
                        todo.append((nx, ny))
            groups.append(sorted(group))
        return groups

    def barricade_at(self, x, y, floor=0):
        """The index of the barricade in cell (x, y) of `floor`, or None."""
        return next((i for i, b in enumerate(self.barricades) if (b.x, b.y, b.floor) == (x, y, floor)), None)

    def enemy_named(self, name):
        return next((e for e in self.enemies if e.name == name), None)

    def uses_money(self):
        """True if money means anything on this map (so the HUD shows it): its settings use it, or an item is for
        sale or gives money."""
        return self.settings.uses_money() or any(e.price > 0 or e.effect == "money" for e in self.entities)

    def uses_score(self):
        """True if score means anything on this map (so the HUD shows it): something earns it (knocking out an
        opponent, a score item, a barricade boarded up for score) or the buy menu costs it."""
        rules = self.settings
        return ((rules.kill_score > 0 and rules.mode not in ("coop", "zombies"))
                or (rules.buy_menu and rules.buy_cost == "score")
                or any(e.effect == "score" for e in self.entities)
                or (rules.mode == "zombies" and any(b.reward_kind == "score" and b.reward > 0
                                                    for b in self.barricades)))

    def prefab_named(self, name):
        for prefab in self.prefabs:
            if prefab.name == name:
                return prefab
        return None

    def apply_prefabs(self):
        """Give every item placed from a prefab that prefab's settings (everything but its place). An item
        whose prefab no longer exists is detached: it keeps the settings it last had."""
        for e in self.entities:
            if not e.prefab:
                continue
            prefab = self.prefab_named(e.prefab)
            if prefab is None:
                e.prefab = ""
                continue
            for key in PREFAB_FIELDS:
                setattr(e, key, getattr(prefab, key))
            e.animations = [replace(a) for a in prefab.animations]
            e.punch_levels = [replace(p) for p in prefab.punch_levels]

    def light_named(self, name):
        """The Light with that name, or None (an empty or unknown name is no light)."""
        for light in self.lights:
            if light.name == name:
                return light
        return None

    def glow_named(self, name):
        """The Glow with that name, or None (an empty or unknown name is no glow)."""
        return next((glow for glow in self.glows if glow.name == name), None)

    def glow_for(self, gun):
        """The Glow `gun` has once punched (see Gun.powa_glow), or None for none."""
        return MOPOWA_GLOW if gun.powa_glow == DEFAULT_GLOW else self.glow_named(gun.powa_glow)

    def own_glow(self, name):
        """The Glow a gun's or item's glow setting names: DEFAULT_GLOW is the built-in purple, "" none."""
        return MOPOWA_GLOW if name == DEFAULT_GLOW else self.glow_named(name)

    def glow_of(self, gun, powered=False):
        """The Glow `gun` shows (None for none): once punched (`powered`) its Mo-powa glow, unless that is none,
        else the glow it always has (Gun.glow)."""
        if gun is None:
            return None
        return (self.glow_for(gun) if powered else None) or self.own_glow(gun.glow)

    def item_color(self, entity):
        """What an item's picture takes its colors from (its color settings): the item, or for an item that gives a
        gun and keeps its original colors, the gun."""
        if entity.color == "original" and entity.effect == "gun":
            return next((g for g in self.guns if g.name == entity.gun), entity)
        return entity

    def item_glow(self, entity):
        """The Glow an item in the map shows: its own, else (an item that hands out a gun) the gun's, or None."""
        glow = self.own_glow(entity.glow)
        if glow is None and entity.effect == "gun":
            glow = self.glow_of(next((g for g in self.guns if g.name == entity.gun), None))
        return glow

    def effect_named(self, name):
        """The Effect with that name, or None (an empty or unknown name is no effect)."""
        for effect in self.effects:
            if effect.name == name:
                return effect
        return None

    def throwable(self, name):
        """The map's Throwable called `name`, or None."""
        return next((t for t in self.throwables if t.name == name), None)

    def ammo_for(self, gun):
        """The AmmoType a gun fires. A gun that names none (or one that no longer exists) fires a plain
        default bullet."""
        for kind in self.ammo_types:
            if kind.name == gun.ammo:
                return kind
        return AmmoType(name=gun.ammo or "Bullet")

    # ----------------------------------------------------------- floors

    @property
    def floor_count(self):
        return len(self.names)

    def grid_names(self):
        """Every stored grid, in file order."""
        return list(SHARED_LAYERS) + [grid_name(layer, f) for f in range(self.floor_count)
                                      for layer in SPAN_LAYERS]

    def _fill_floor(self, floor):
        for layer in SPAN_LAYERS:
            name = grid_name(layer, floor)
            self.grids[name] = [[default_for(name)] * self.width for _ in range(self.height)]

    def _unique_name(self, name, floor):
        """Trim a floor name and make it differ from the other floors' names."""
        name = (name or "").strip()[:MAX_NAME_LENGTH] or default_floor_name(floor)
        others = [n for i, n in enumerate(self.names) if i != floor]
        base, suffix = name, 2
        while name in others:
            name, suffix = f"{base[:MAX_NAME_LENGTH - 3]} {suffix}", suffix + 1
        return name

    def add_floor(self, name=None):
        """Add an empty floor above the existing ones; returns its index."""
        index = self.floor_count
        self.names.append("")
        self._fill_floor(index)
        self.names[index] = self._unique_name(name, index)
        return index

    def remove_floor(self, floor):
        """Delete a floor above the ground floor; floors above it move down one index."""
        if not 1 <= floor < self.floor_count:
            raise ValueError("only floors above the ground floor can be removed")
        for f in range(floor, self.floor_count - 1):
            for layer in SPAN_LAYERS:
                self.grids[grid_name(layer, f)] = self.grids[grid_name(layer, f + 1)]
        for layer in SPAN_LAYERS:
            del self.grids[grid_name(layer, self.floor_count - 1)]
        del self.names[floor]
        self.entities = [e.clone(span=e.span - 1 if e.span > floor else e.span)
                         for e in self.entities if e.span != floor]
        wall_floor, masks = self.grids["wall_floor"], self.grids["wall_floors"]
        for y, row in enumerate(wall_floor):        # walls that began above the removed floor follow it down
            for x, value in enumerate(row):
                row[x] = min(value - 1 if value > floor else value, self.floor_count - 1)
                mask = masks[y][x]
                if mask:                            # the floors a wall fills lose the removed one
                    low = mask & ((1 << floor) - 1)
                    self.set_wall_floors(x, y, low | (mask >> (floor + 1) << floor))
        if self.start_span == floor:
            self.start_span = 0
        elif self.start_span > floor:
            self.start_span -= 1
        self.spawners = [replace(s, span=s.span - 1 if s.span > floor else s.span)
                         for s in self.spawners if s.span != floor]
        self.doors = [replace(d, floor=d.floor - 1 if d.floor > floor else d.floor)
                      for d in self.doors if d.all_floors or d.floor != floor]
        self.barricades = [replace(b, floor=b.floor - 1 if b.floor > floor else b.floor)
                           for b in self.barricades if b.floor != floor]
        self.targets = [replace(t, floor=t.floor - 1 if t.floor > floor else t.floor)
                        for t in self.targets if t.all_floors or t.floor != floor]
        self.rails = [replace(r, floor=r.floor - 1 if r.floor > floor else r.floor)
                      for r in self.rails if r.floor != floor]

    def rename_floor(self, floor, name):
        """Rename a floor; returns the name actually used (trimmed, and made unique)."""
        if not name.strip():
            return self.names[floor]                # an empty name keeps the old one
        self.names[floor] = self._unique_name(name, floor)
        return self.names[floor]

    # ----------------------------------------------------------- access

    @property
    def walls(self):
        return self.grids["walls"]

    @property
    def width(self):
        return len(self.walls[0])

    @property
    def height(self):
        return len(self.walls)

    def in_bounds(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def get(self, layer, x, y):
        """Value of a grid's cell; outside the map it reads as a wall / the grid default."""
        if self.in_bounds(x, y):
            return self.grids[layer][y][x]
        return SOLID_OUTSIDE if layer == "walls" else default_for(layer)

    def set(self, layer, x, y, value):
        if self.in_bounds(x, y):
            self.grids[layer][y][x] = value

    def is_solid(self, x, y, span=0):
        """True if a wall blocks this cell on the given floor (outside the map: always)."""
        if not self.in_bounds(x, y):
            return True
        return bool(self.wall_mask(x, y) >> span & 1)

    def wall_mask(self, x, y):
        """The floors the wall in this cell fills, as bits (bit N: floor N); 0 for no wall."""
        if not self.walls[y][x]:
            return 0
        mask = self.grids["wall_floors"][y][x]
        if mask:
            return mask
        low = self.grids["wall_floor"][y][x]           # an older map's wall: its floor and every one above
        return ((1 << self.floor_count) - 1) >> low << low

    def set_wall_floors(self, x, y, mask):
        """Make the wall in this cell fill the floors in `mask` (bits); none removes the wall."""
        mask &= (1 << self.floor_count) - 1
        if not mask:
            for layer in WALL_LAYERS + ("wall_floor", "wall_floors"):
                self.set(layer, x, y, default_for(layer))
            return
        self.set("wall_floors", x, y, mask)
        self.set("wall_floor", x, y, (mask & -mask).bit_length() - 1)

    def wall_floor(self, x, y):
        """Lowest floor a wall in this cell reaches (0 for a wall from the ground)."""
        return self.get("wall_floor", x, y)

    def wall_region(self, x, y):
        """The connected group (4-neighbor) of wall cells that (x, y) belongs to, whatever their
        textures; empty if (x, y) is not a wall."""
        if not self.in_bounds(x, y) or not self.walls[y][x]:
            return []
        seen, stack, cells = set(), [(x, y)], []
        while stack:
            cx, cy = stack.pop()
            if (cx, cy) in seen or not self.in_bounds(cx, cy) or not self.walls[cy][cx]:
                continue
            seen.add((cx, cy))
            cells.append((cx, cy))
            stack.extend(((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)))
        return cells

    def erase_wall(self, x, y, floor):
        """Take the wall out of floor `floor` of cell (x, y), as the editor's eraser does: a wall that fills other
        floors too keeps those; one that goes altogether takes its sides' tiles, height and ceiling with it, and its
        cell gets the room beside it (open_like_neighbors). False if there was no wall on that floor there."""
        if not self.in_bounds(x, y) or not self.is_solid(x, y, floor):
            return False
        mask = self.wall_mask(x, y)
        older = not self.grids["wall_floors"][y][x] and self.wall_floor(x, y) == floor
        if mask & ~(1 << floor) and not older:                 # it fills other floors too: only this one goes
            self.set_wall_floors(x, y, mask & ~(1 << floor))
            self.open_upper_like_neighbors(x, y, floor)
            return True
        self.open_like_neighbors(x, y)
        for side in SIDES:                                      # ... and its sides' own tiles
            for name in (f"side_{side}", f"side_{side}_from", f"side_{side}_to"):
                self.set(name, x, y, default_for(name))
        for name in ("wall_h", "wall_ceil", "wall_floor", "wall_floors", "walls"):
            self.set(name, x, y, default_for(name))            # (an erased wall forgets its height and ceiling)
        self.open_upper_like_neighbors(x, y, floor)
        return True

    def open_like_neighbors(self, x, y):
        """Before a ground wall is erased, give its cell the room around it: the floor and ceiling
        stored under a wall are never seen, so left as they are they could leave a sunken pocket
        (say floor 0, ceiling 1 beside a floor at 2) that still looks and blocks like a wall. A wall
        with its own ceiling (a short wall's, say a step's) leaves that ceiling, which is the one
        you could see over it, not the lower one of a room beside it."""
        if not self.in_bounds(x, y) or not self.walls[y][x] or self.wall_floor(x, y):
            return
        if not self._beside(x, y, "floor_h"):           # boxed in by walls: nothing to match
            return
        self.set("floor_h", x, y, self.wall_base(x, y))
        self.set("ceil_h", x, y, self.wall_ceiling(x, y))
        for name in ("floor_tex", "ceil_tex"):          # the most common texture beside it
            values = self._beside(x, y, name)
            self.set(name, x, y, max(set(values), key=values.count))

    def open_upper_like_neighbors(self, x, y, floor):
        """After a higher floor's wall is erased from a cell, give that floor the room beside it there. The wall kept
        its top in the floor's ceil_h (0: full height), which with the wall gone would leave no room at all: a slab
        where the gap was meant to be. The cell takes the floor height and textures most common in the rooms beside
        it on that floor, and the highest of their ceilings; with no room beside it, it is left a hole."""
        if floor < 1 or self.span_present(floor, x, y) or self.is_solid(x, y, floor):
            return
        for offsets in (((1, 0), (-1, 0), (0, 1), (0, -1)),
                        ((1, 1), (1, -1), (-1, 1), (-1, -1), (1, 0), (-1, 0), (0, 1), (0, -1))):
            beside = [(x + dx, y + dy) for dx, dy in offsets if self.span_present(floor, x + dx, y + dy)]
            if beside:
                break
        else:
            return
        for layer in ("floor_h", "floor_tex", "ceil_tex"):
            name = grid_name(layer, floor)
            values = [self.get(name, *cell) for cell in beside]
            self.set(name, x, y, max(set(values), key=values.count))
        name = grid_name("ceil_h", floor)
        self.set(name, x, y, max(self.get(name, *cell) for cell in beside))

    def _beside(self, x, y, layer):
        """Values of a ground-floor grid in the open cells beside a wall cell: the four next to it,
        or if there are none the eight around it. Empty if the wall is boxed in by other walls."""
        for offsets in (((1, 0), (-1, 0), (0, 1), (0, -1)),
                        ((1, 1), (1, -1), (-1, 1), (-1, -1), (1, 0), (-1, 0), (0, 1), (0, -1))):
            values = [self.grids[layer][y + dy][x + dx] for dx, dy in offsets
                      if self.in_bounds(x + dx, y + dy) and not self.walls[y + dy][x + dx]]
            if values:
                return values
        return []

    def wall_ceiling(self, x, y):
        """The ceiling above a wall cell, for a wall that stops short of it. It is the value set in
        wall_ceil if there is one; otherwise (automatic) the highest ceiling of the open cells beside
        it, so a short wall in a tall hall has the hall's ceiling over it. A wall with no open
        neighbor falls back to its own ceil_h. The ceil_h stored under a wall is otherwise never
        used: like the floor under a wall, you cannot see it, so it must not decide anything."""
        explicit = self.grids["wall_ceil"][y][x]
        if explicit > 0:
            return explicit
        return self.auto_wall_ceiling(x, y)

    def auto_wall_ceiling(self, x, y):
        """What wall_ceiling gives when nothing is set: the highest ceiling beside the wall."""
        values = self._beside(x, y, "ceil_h")
        return max(values) if values else self.grids["ceil_h"][y][x]

    def has_explicit_wall_ceiling(self, x, y):
        return self.in_bounds(x, y) and bool(self.walls[y][x]) and self.grids["wall_ceil"][y][x] > 0

    def wall_base(self, x, y):
        """The height a wall stands on: the lowest floor of the open cells beside it, so a short
        wall stands on the room's floor (and on a platform when the whole spot around it is a
        platform). The floor value stored under the wall itself is never used, because you cannot
        see it in the editor. A wall boxed in by other walls uses its own floor value."""
        values = self._beside(x, y, "floor_h")
        return min(values) if values else self.grids["floor_h"][y][x]

    def short_wall_top(self, x, y):
        """Absolute height of the top of a wall that is shorter than the room around it, or None
        for a full-height wall. The height in wall_h is measured up from wall_base; 0, or a height
        that reaches the ceiling beside the wall, means a full-height wall."""
        if not self.in_bounds(x, y) or not self.walls[y][x]:
            return None
        if self.grids["wall_floor"][y][x]:
            return self.upper_wall_top(x, y)
        height = self.grids["wall_h"][y][x]
        if height <= 0:
            return None
        top = self.wall_base(x, y) + height
        return top if top < self.wall_ceiling(x, y) - MIN_WALL_GAP else None

    def upper_wall_ceiling(self, x, y):
        """Ceiling over a wall that starts on a higher floor: the highest ceiling of the rooms beside
        it on that floor, or None if it has none."""
        f = self.grids["wall_floor"][y][x]
        values = [self.grids[grid_name("ceil_h", f)][y + dy][x + dx]
                  for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                  if self.span_present(f, x + dx, y + dy)]
        return max(values) if values else None

    def upper_wall_full_top(self, x, y):
        """Where a full-height wall that starts on a higher floor ends: the ceiling beside it on that
        floor, or, with no room there, the ceiling of the room below it."""
        above = self.upper_wall_ceiling(x, y)
        return above if above is not None else self.grids["ceil_h"][y][x]

    def upper_wall_top(self, x, y):
        """Absolute top of a wall that starts on a higher floor, or None for a full-height one. The
        base is that floor's floor height there. wall_h (WallH layer) is measured up from the base;
        failing that, the ceiling height stored on the wall's floor (CeilH layer) is the top itself."""
        f = self.grids["wall_floor"][y][x]
        base = self.grids[grid_name("floor_h", f)][y][x]
        ceiling = self.upper_wall_ceiling(x, y)
        height = self.grids["wall_h"][y][x]
        top = base + height if height > 0 else self.grids[grid_name("ceil_h", f)][y][x]
        if top <= base + MIN_WALL_GAP:
            return None
        if ceiling is None:                     # no room beside it on this floor: it floats, open above
            return top
        return top if top < ceiling - MIN_WALL_GAP else None

    def wall_top_at(self, x, y, span=0):
        """Height of the top of the wall in this cell as seen from a floor, or None if there is no
        wall there on that floor. A short wall's top is its height; a full-height wall reaches the
        ceiling beside it. (Things such as items can stand on top of a wall.)"""
        if not self.in_bounds(x, y) or not self.is_solid(x, y, span):
            return None
        if self.grids["wall_floor"][y][x]:
            top = self.upper_wall_top(x, y)
            return top if top is not None else self.upper_wall_full_top(x, y)
        top = self.short_wall_top(x, y)
        return top if top is not None else self.wall_ceiling(x, y)

    def span_present(self, span, x, y):
        """True if the cell has an open room on that floor."""
        if not self.in_bounds(x, y) or not 0 <= span < self.floor_count or self.is_solid(x, y, span):
            return False
        if span == 0:
            return True
        return self.grids[grid_name("ceil_h", span)][y][x] > self.grids[grid_name("floor_h", span)][y][x]

    def rooms_at(self, x, y):
        """Indices of the floors that have a room in this cell, lowest first."""
        return [s for s in range(self.floor_count) if self.span_present(s, x, y)]

    # ----------------------------------------------------------- editing helpers

    def resize(self, width, height):
        """Grow or shrink, keeping existing cells at the top-left. New cells get defaults."""
        width, height = max(3, width), max(3, height)
        old_w, old_h = self.width, self.height      # read before the grids change size
        for name in self.grid_names():
            old = self.grids[name]
            fill = default_for(name)
            self.grids[name] = [
                [old[y][x] if x < old_w and y < old_h else fill for x in range(width)]
                for y in range(height)
            ]
        self.start_x = min(self.start_x, width - 0.5)
        self.start_y = min(self.start_y, height - 0.5)
        self.entities = [e for e in self.entities if e.x < width and e.y < height]
        self.spawners = [s for s in self.spawners if s.x < width and s.y < height]
        self.barricades = [b for b in self.barricades if b.x < width and b.y < height]
        self.doors = [replace(d, width=min(d.width, width - d.x), height=min(d.height, height - d.y))
                      for d in self.doors if d.x < width and d.y < height]
        self.interacts = [i for i in self.interacts if i.x < width and i.y < height]
        self.targets = [t for t in (replace(t, cells=[c for c in t.cells if c[0] < width and c[1] < height])
                                    for t in self.targets) if t.cells]
        self.rails = [r for r in self.rails if rail_fits(self, r)]

    def resize_edges(self, left=0, right=0, top=0, bottom=0):
        """Add (positive) or remove (negative) columns and rows along each side, keeping the cells
        that remain where they are relative to each other, and the start where it was on the map.
        New cells get defaults. Never shrinks below 3 x 3: a side asking for more than is
        available gives up what it can."""
        left, right = self._fit_sides(left, right, self.width)
        top, bottom = self._fit_sides(top, bottom, self.height)
        width, height = self.width + left + right, self.height + top + bottom
        old_w, old_h = self.width, self.height
        for name in self.grid_names():
            old, fill = self.grids[name], default_for(name)
            self.grids[name] = [
                [old[y - top][x - left] if 0 <= x - left < old_w and 0 <= y - top < old_h else fill
                 for x in range(width)]
                for y in range(height)
            ]
        self.start_x = min(max(self.start_x + left, 0.5), width - 0.5)
        self.start_y = min(max(self.start_y + top, 0.5), height - 0.5)
        self.entities = [e.clone(x=e.x + left, y=e.y + top) for e in self.entities
                         if 0 <= e.x + left < width and 0 <= e.y + top < height]
        self.spawners = [replace(s, x=s.x + left, y=s.y + top) for s in self.spawners
                         if 0 <= s.x + left < width and 0 <= s.y + top < height]
        self.barricades = [replace(b, x=b.x + left, y=b.y + top) for b in self.barricades
                           if 0 <= b.x + left < width and 0 <= b.y + top < height]
        self.interacts = [replace(i, x=i.x + left, y=i.y + top) for i in self.interacts
                          if 0 <= i.x + left < width and 0 <= i.y + top < height]
        self.doors = [replace(d, x=d.x + left, y=d.y + top) for d in self.doors
                      if 0 <= d.x + left and d.x + left + d.width <= width
                      and 0 <= d.y + top and d.y + top + d.height <= height]
        self.targets = [t for t in (replace(t, cells=[[x + left, y + top] for x, y in t.cells
                                                      if 0 <= x + left < width and 0 <= y + top < height])
                                    for t in self.targets) if t.cells]
        self.rails = [r for r in (replace(r, x=r.x + left, y=r.y + top) for r in self.rails) if rail_fits(self, r)]
        return left, top

    @staticmethod
    def _fit_sides(first, second, size):
        """Trim a pair of side changes so that the size stays at least 3."""
        excess = 3 - (size + first + second)
        if excess > 0:                      # only shrinking can get here; give some back
            first += min(excess, max(0, -first))
            excess = 3 - (size + first + second)
            second += min(excess, max(0, -second)) if excess > 0 else 0
        return first, second

    def fill_border(self, value):
        grid = self.walls
        for x in range(self.width):
            grid[0][x] = grid[-1][x] = value
        for y in range(self.height):
            grid[y][0] = grid[y][-1] = value

    def region(self, layer, x, y):
        """The connected region (4-neighbor) of cells equal to (x, y) in a grid, unchanged."""
        grid = self.grids[layer]
        if not self.in_bounds(x, y):
            return []
        target, stack, seen, cells = grid[y][x], [(x, y)], set(), []
        while stack:
            cx, cy = stack.pop()
            if (cx, cy) in seen or not self.in_bounds(cx, cy) or grid[cy][cx] != target:
                continue
            seen.add((cx, cy))
            cells.append((cx, cy))
            stack.extend(((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)))
        return cells

    def flood_fill_cells(self, layer, x, y, value):
        """Replace the connected region of equal cells with value; returns the changed cells."""
        if not self.in_bounds(x, y) or self.grids[layer][y][x] == value:
            return []
        cells = self.region(layer, x, y)
        for cx, cy in cells:
            self.grids[layer][cy][cx] = value
        return cells

    def flood_fill(self, layer, x, y, value):
        """Like flood_fill_cells, returning only how many cells changed."""
        return len(self.flood_fill_cells(layer, x, y, value))

    # ----------------------------------------------------------- derived geometry

    def floor_planes(self, span=0):
        """Floor surface of every cell of a floor as (a, bx, by): height = a + bx * fx + by * fy
        over the cell's local coordinates fx, fy in [0, 1]. Returns (planes[y][x], problems).

        Flat cells are (floor_h, 0, 0). Each run of ramp cells becomes a slope.
        """
        planes, issues = self._floor_planes(span)
        return planes, [message for message, _cell in issues]

    def _floor_planes(self, span):
        """floor_planes, with each problem paired with the cell it is about."""
        w, h = self.width, self.height
        floor = self.grids[grid_name("floor_h", span)]
        ramp = self.grids[grid_name("ramp", span)]
        planes = [[(floor[y][x], 0.0, 0.0) for x in range(w)] for y in range(h)]
        problems = []

        def is_ramp(x, y, kind):
            return self.in_bounds(x, y) and ramp[y][x] == kind

        for y in range(h):
            for x in range(w):
                kind = ramp[y][x]
                if kind not in RAMP_DIRS or not self.span_present(span, x, y):
                    continue
                dx, dy = RAMP_DIRS[kind]
                sx, sy = x, y                       # start of the run (low end)
                while is_ramp(sx - dx, sy - dy, kind):
                    sx, sy = sx - dx, sy - dy
                ex, ey = x, y                       # end of the run (high end)
                while is_ramp(ex + dx, ey + dy, kind):
                    ex, ey = ex + dx, ey + dy
                before, after = (sx - dx, sy - dy), (ex + dx, ey + dy)
                if any(not self.span_present(span, *c) or ramp[c[1]][c[0]] for c in (before, after)):
                    problems.append((f"ramp at ({x}, {y}) on {self.names[span]} needs an open, "
                                     "non-ramp cell at both ends", (x, y)))
                    continue
                n = abs(ex - sx) + abs(ey - sy) + 1
                i = abs(x - sx) + abs(y - sy)       # index of this cell within the run
                low, high = floor[before[1]][before[0]], floor[after[1]][after[0]]
                k = (high - low) / n
                if dx > 0:
                    planes[y][x] = (low + k * i, k, 0.0)
                elif dx < 0:
                    planes[y][x] = (low + k * (i + 1), -k, 0.0)
                elif dy > 0:
                    planes[y][x] = (low + k * i, 0.0, k)
                else:
                    planes[y][x] = (low + k * (i + 1), 0.0, -k)
        return planes, problems

    def issues(self):
        """Problems that would break or confuse the game, as (message, cell) pairs. The cell
        is the (x, y) the problem is about, or None."""
        found = []
        places = [("start position", self.start_x, self.start_y, self.start_span)]
        places += [(f"spawner {i + 1} (order {s.order})", s.x, s.y, s.span) for i, s in enumerate(self.spawners)]
        places += [(f"barricade {i + 1}", b.x + 0.5, b.y + 0.5, b.floor) for i, b in enumerate(self.barricades)]
        for what, x, y, span in places:
            sx, sy = int(x), int(y)
            if self.is_solid(sx, sy, span):
                found.append((f"{what} is inside a wall", (sx, sy)))
            elif not self.span_present(span, sx, sy):
                found.append((f"{what} has no floor here on the chosen floor", (sx, sy)))
            else:
                lo = self.grids[grid_name("floor_h", span)][sy][sx]
                hi = self.grids[grid_name("ceil_h", span)][sy][sx]
                if hi - lo < PLAYER_HEIGHT:
                    found.append((f"{what} is too low for the player to fit", (sx, sy)))

        results = [self._floor_planes(s) for s in range(self.floor_count)]
        for y in range(self.height):
            for x in range(self.width):
                if self.is_solid(x, y):
                    continue
                if self.grids["ceil_h"][y][x] <= self.grids["floor_h"][y][x]:
                    found.append((f"ceiling is not above the floor at ({x}, {y})", (x, y)))
                below = 0                                     # highest room below the current floor
                for s in range(1, self.floor_count):
                    if not self.span_present(s, x, y):
                        continue
                    a, bx, by = results[s][0][y][x]
                    lowest = a + min(0.0, bx) + min(0.0, by)  # plane minimum over the cell
                    if lowest < self.grids[grid_name("ceil_h", below)][y][x]:
                        found.append((f"{self.names[s]} floor is below the ceiling of "
                                      f"{self.names[below]} at ({x}, {y})", (x, y)))
                    below = s
        for _planes, ramp_issues in results:
            found.extend(ramp_issues)
        return found

    def problems(self):
        """Human-readable problems that would break or confuse the game."""
        return [message for message, _cell in self.issues()]

    def problem_cells(self):
        """The cells that have a problem, for highlighting in the editor."""
        return {cell for _message, cell in self.issues() if cell is not None}


# --------------------------------------------------------------------------- files

def default_level():
    rows = [
        [1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
        [1, 0, 0, 0, 0, 0, 0, 0, 0, 1],
        [1, 0, 2, 2, 0, 0, 3, 3, 0, 1],
        [1, 0, 2, 0, 0, 0, 0, 3, 0, 1],
        [1, 0, 0, 0, 0, 0, 0, 0, 0, 1],
        [1, 0, 0, 4, 4, 0, 0, 0, 0, 1],
        [1, 0, 0, 0, 0, 0, 2, 0, 0, 1],
        [1, 0, 3, 0, 0, 0, 2, 0, 0, 1],
        [1, 0, 0, 0, 0, 0, 0, 0, 0, 1],
        [1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
    ]
    level = Level.blank(10, 10, border=0)
    level.grids["walls"] = rows
    level.start_x, level.start_y = 1.5, 4.5
    return level


def load_level(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return parse_level(data, path)


def parse_level(data, label="level"):
    """The Level for the JSON data of a map file (already parsed). `label` names it in error messages."""
    path = label
    if "grids" in data:
        raw = data["grids"]
    else:                                           # version 1: only the walls grid
        raw = {"walls": data["cells"]}
    walls = [[int(v) for v in row] for row in raw["walls"]]
    if not walls or any(len(row) != len(walls[0]) for row in walls):
        raise ValueError(f"{path}: 'walls' must be a non-empty rectangular grid")
    w, h = len(walls[0]), len(walls)

    names = data.get("floors")
    if names:
        count = len(names)
    else:                                           # older files: floors are those that have grids
        count = 1
        while f"floor_h{count + 1}" in raw:
            count += 1
        names = [default_floor_name(i) for i in range(count)]
    grids = {"walls": walls}
    level = Level(grids, names=[str(n)[:MAX_NAME_LENGTH] or default_floor_name(i)
                                for i, n in enumerate(names)])
    for name in level.grid_names()[1:]:             # grids missing from the file take defaults
        grid = raw.get(name)
        cast = type(default_for(name))
        if grid is None:
            grid = [[default_for(name)] * w for _ in range(h)]
        if len(grid) != h or any(len(row) != w for row in grid):
            raise ValueError(f"{path}: grid '{name}' must be {w}x{h} like 'walls'")
        grids[name] = [[cast(v) for v in row] for row in grid]
    grids["wall_floor"] = [[max(0, min(v, count - 1)) for v in row] for row in grids["wall_floor"]]
    for y, row in enumerate(grids["wall_floors"]):  # (a mask may name floors the file does not have)
        for x, mask in enumerate(row):
            if mask and walls[y][x]:
                level.set_wall_floors(x, y, max(0, mask))
    start = data.get("start", {})
    level.start_x, level.start_y = float(start.get("x", 1.5)), float(start.get("y", 1.5))
    level.start_angle = float(start.get("angle", 0.0))
    level.start_span = min(int(start.get("span", 0)), count - 1)
    for item in data.get("spawners", []):
        if isinstance(item, dict):
            spawner = Spawner.from_dict(item)
            if 0 <= spawner.x < w and 0 <= spawner.y < h and spawner.span < count:
                level.spawners.append(spawner)
    for item in data.get("entities", []):
        entity = Entity.from_dict(item)
        if 0 <= entity.x < w and 0 <= entity.y < h and entity.span < count:
            level.entities.append(entity)
    for item in data.get("ammo_types", []):
        if isinstance(item, dict):
            level.ammo_types.append(AmmoType.from_dict(item))
    for item in data.get("throwables", []):
        if isinstance(item, dict):
            level.throwables.append(Throwable.from_dict(item))
    for item in data.get("guns", []):
        if not isinstance(item, dict):
            continue
        gun = Gun.from_dict(item)
        if "ammo_types" not in data and any(k.startswith("proj_") for k in item):
            # An older map kept the bullet on the gun: each gun gets an ammo type of its own from it.
            names = {a.name for a in level.ammo_types}
            name, n = f"{gun.name} ammo"[:MAX_NAME], 2
            while name in names:
                name, n = f"{gun.name} ammo {n}"[:MAX_NAME], n + 1
            level.ammo_types.append(AmmoType.from_dict({
                "name": name, "tile": item.get("proj_tile", 14), "size": item.get("proj_size", 0.1),
                "speed": item.get("proj_speed", 18.0), "range": item.get("proj_range", 20.0)}))
            gun.ammo = name
        level.guns.append(gun)
    try:
        level.ambient = max(MIN_AMBIENT, min(1.0, float(data.get("ambient", 1.0))))
    except (TypeError, ValueError):
        level.ambient = 1.0
    for item in data.get("lights", []):
        if isinstance(item, dict):
            light = Light.from_dict(item)
            if level.light_named(light.name) is None:
                level.lights.append(light)
    for item in data.get("effects", []):
        if isinstance(item, dict):
            effect = Effect.from_dict(item)
            if level.effect_named(effect.name) is None:
                level.effects.append(effect)
    for item in data.get("glows", []):
        if isinstance(item, dict):
            glow = Glow.from_dict(item)
            if level.glow_named(glow.name) is None:
                level.glows.append(glow)
    for item in data.get("prefabs", []):
        if isinstance(item, dict) and "x" in item:
            prefab = Entity.from_dict(item)
            if prefab.name and level.prefab_named(prefab.name) is None:
                prefab.prefab = ""
                level.prefabs.append(prefab)
    for entity in level.entities:                   # ammo pickups used to name a gun, not an ammo type
        if entity.effect == "ammo" and not entity.ammo and entity.gun:
            entity.ammo = next((g.ammo for g in level.guns if g.name == entity.gun), "")
    for item in data.get("enemies", []):
        if isinstance(item, dict) and len(level.enemies) < MAX_ENEMIES:
            enemy = Enemy.from_dict(item)
            if level.enemy_named(enemy.name) is None:
                level.enemies.append(enemy)
    for key, cls, most, named in (("interacts", Interact, MAX_INTERACTS, "interact_named"),
                                  ("counters", Counter, MAX_COUNTERS, "counter_named")):
        for item in data.get(key, []):
            try:
                thing = cls.from_dict(item)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if len(getattr(level, key)) < most and getattr(level, named)(thing.name) is None:
                getattr(level, key).append(thing)
    for item in data.get("triggers", []):
        if isinstance(item, dict) and len(level.triggers) < MAX_TRIGGERS:
            level.triggers.append(Trigger.from_dict(item))
    for item in data.get("rail_kinds", []):
        if isinstance(item, dict) and len(level.rail_kinds) < MAX_RAIL_KINDS:
            kind = RailKind.from_dict(item)
            if level.rail_kind_named(kind.name) is None:
                level.rail_kinds.append(kind)
    taken = set()
    for item in data.get("rails", []):
        if isinstance(item, dict) and len(level.rails) < MAX_RAILS:
            rail = Rail.from_dict(item)
            if (rail_fits(level, rail) and rail.floor < level.floor_count and rail.key() not in taken
                    and level.rail_kind_named(rail.kind) is not None):
                taken.add(rail.key())
                level.rails.append(rail)
    for item in data.get("targets", []):
        if not isinstance(item, dict):
            continue
        target = Target.from_dict(item)
        target.floor = min(target.floor, level.floor_count - 1)
        target.cells = [c for c in target.cells if level.in_bounds(*c)]
        if len(level.targets) < MAX_TARGETS and target.cells and level.target_named(target.name) is None:
            level.targets.append(target)
    for item in data.get("door_kinds", []):
        if isinstance(item, dict):
            kind = DoorKind.from_dict(item)
            if level.door_kind_named(kind.name) is None:
                level.door_kinds.append(kind)
    for item in data.get("doors", []):
        try:
            door = Door.from_dict(item)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        door.floor = min(door.floor, level.floor_count - 1)
        if (len(level.doors) < MAX_DOORS and level.in_bounds(door.x, door.y) and level.door_named(door.name) is None
                and not level.door_overlaps(door)):
            door.width = min(door.width, level.width - door.x)
            door.height = min(door.height, level.height - door.y)
            level.doors.append(door)
    for item in data.get("barricade_kinds", []):
        if isinstance(item, dict):
            kind = BarricadeKind.from_dict(item)
            if level.barricade_kind_named(kind.name) is None:
                level.barricade_kinds.append(kind)
    for item in data.get("barricades", []):
        try:
            barricade = Barricade.from_dict(item)
        except (KeyError, TypeError, ValueError):
            continue
        barricade.floor = min(barricade.floor, level.floor_count - 1)
        if (level.in_bounds(barricade.x, barricade.y)
                and level.barricade_at(barricade.x, barricade.y, barricade.floor) is None):
            level.barricades.append(barricade)
    level.settings = MapSettings.from_dict(data.get("settings", {}))
    level.apply_prefabs()
    level.apply_barricade_kinds()
    level.apply_door_kinds()
    return level


def save_level(path, level):
    with open(path, "w", encoding="utf-8") as f:
        f.write(level_text(level))


def level_text(level):
    """The map file's JSON as text, with one grid row per line so it is easy to read and diff."""
    blocks = []
    for name in level.grid_names():
        if (name in SIDE_LAYERS + SIDE_BAND_LAYERS or split_grid_name(name)[0] == "site") \
                and not any(any(row) for row in level.grids[name]):
            continue                                # (no wall has a texture of its own on that side; no site)
        rows = ",\n".join("      " + json.dumps(row) for row in level.grids[name])
        blocks.append(f'    "{name}": [\n{rows}\n    ]')
    start = {"x": level.start_x, "y": level.start_y, "angle": level.start_angle,
             "span": level.start_span}
    text = (
        f'{{\n  "version": {FORMAT_VERSION},\n'
        f'  "width": {level.width},\n  "height": {level.height},\n'
        f'  "floors": {json.dumps(level.names)},\n'
        f'  "start": {json.dumps(start)},\n'
        + (f'  "settings": {json.dumps(level.settings.to_dict())},\n' if level.settings != MapSettings() else "")
        + ('  "spawners": [\n' + ",\n".join("    " + json.dumps(asdict(s)) for s in level.spawners) + "\n  ],\n"
           if level.spawners else "")
        + ('  "entities": [\n' + ",\n".join("    " + json.dumps(asdict(e)) for e in level.entities) + "\n  ],\n"
           if level.entities else "")
        + ('  "ammo_types": [\n' + ",\n".join("    " + json.dumps(asdict(a)) for a in level.ammo_types) + "\n  ],\n"
           if level.ammo_types else "")
        + ('  "guns": [\n' + ",\n".join("    " + json.dumps(asdict(g)) for g in level.guns) + "\n  ],\n"
           if level.guns else "")
        + ('  "throwables": [\n' + ",\n".join("    " + json.dumps(asdict(t)) for t in level.throwables)
           + "\n  ],\n" if level.throwables else "")
        + (f'  "ambient": {level.ambient:g},\n' if level.ambient < 1.0 else "")
        + ('  "lights": [\n' + ",\n".join("    " + json.dumps(asdict(light)) for light in level.lights) + "\n  ],\n"
           if level.lights else "")
        + ('  "effects": [\n' + ",\n".join("    " + json.dumps(asdict(f)) for f in level.effects) + "\n  ],\n"
           if level.effects else "")
        + ('  "glows": [\n' + ",\n".join("    " + json.dumps(asdict(g)) for g in level.glows) + "\n  ],\n"
           if level.glows else "")
        + ('  "prefabs": [\n' + ",\n".join("    " + json.dumps(asdict(p)) for p in level.prefabs) + "\n  ],\n"
           if level.prefabs else "")
        + ('  "enemies": [\n' + ",\n".join("    " + json.dumps(asdict(e)) for e in level.enemies) + "\n  ],\n"
           if level.enemies else "")
        + ('  "interacts": [\n' + ",\n".join("    " + json.dumps(asdict(i)) for i in level.interacts) + "\n  ],\n"
           if level.interacts else "")
        + ('  "counters": [\n' + ",\n".join("    " + json.dumps(asdict(c)) for c in level.counters) + "\n  ],\n"
           if level.counters else "")
        + ('  "triggers": [\n' + ",\n".join("    " + json.dumps(asdict(t)) for t in level.triggers) + "\n  ],\n"
           if level.triggers else "")
        + ('  "targets": [\n' + ",\n".join("    " + json.dumps(asdict(t)) for t in level.targets) + "\n  ],\n"
           if level.targets else "")
        + ('  "rail_kinds": [\n' + ",\n".join("    " + json.dumps(asdict(k)) for k in level.rail_kinds)
           + "\n  ],\n" if level.rail_kinds else "")
        + ('  "rails": [\n' + ",\n".join("    " + json.dumps(asdict(r)) for r in level.rails) + "\n  ],\n"
           if level.rails else "")
        + ('  "door_kinds": [\n' + ",\n".join("    " + json.dumps(asdict(k)) for k in level.door_kinds)
           + "\n  ],\n" if level.door_kinds else "")
        + ('  "doors": [\n' + ",\n".join("    " + json.dumps(asdict(d)) for d in level.doors) + "\n  ],\n"
           if level.doors else "")
        + ('  "barricade_kinds": [\n' + ",\n".join("    " + json.dumps(asdict(k)) for k in level.barricade_kinds)
           + "\n  ],\n" if level.barricade_kinds else "")
        + ('  "barricades": [\n' + ",\n".join("    " + json.dumps(asdict(b)) for b in level.barricades) + "\n  ],\n"
           if level.barricades else "") +
        '  "grids": {\n' + ",\n".join(blocks) + "\n  }\n}\n"
    )
    return text


# --------------------------------------------------------------------------- copying an area of one floor

WALL_LAYERS = ("walls", "wall_h", "wall_ceil") + SIDE_LAYERS + SIDE_BAND_LAYERS   # what a wall carries with it


@dataclass
class Area:
    """A rectangle of one floor copied out of a map, to paste elsewhere (on any floor, in any map).

    It holds what belongs to that floor only: its span grids (floor and ceiling textures and heights, ramps) and
    the walls on it (their tile, height, the ceiling over them and their sides), and the items and spawn
    points standing on it. Walls of other floors - and an older map's ground-floor wall, which fills every floor
    above it - are not part of it. Positions are relative to the area's top-left cell."""
    width: int
    height: int
    floor: int                                  # the floor it was copied from
    span: dict = field(default_factory=dict)    # span layer -> rows of values
    walls: dict = field(default_factory=dict)   # (dx, dy) -> {wall layer: value} of the walls in it
    entities: list = field(default_factory=list)
    spawners: list = field(default_factory=list)
    barricades: list = field(default_factory=list)      # (of the floor it was copied from)


def area_rect(level, a, b):
    """(x0, y0, x1, y1): the cells between corners a and b (inclusive, either way round), kept inside the map."""
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    return max(0, x0), max(0, y0), min(level.width - 1, x1), min(level.height - 1, y1)


def _starts_on(level, x, y, floor):
    """True if the cell holds a wall that belongs to `floor`: one painted on it, or an older map's wall that starts
    on it (the walls a floor owns)."""
    if not level.walls[y][x]:
        return False
    if level.grids["wall_floors"][y][x]:
        return bool(level.grids["wall_floors"][y][x] >> floor & 1)
    return level.wall_floor(x, y) == floor


def _drop_floor(level, x, y, floor):
    """Take `floor` out of the floors the wall in this cell fills (the whole wall, for an older map's wall)."""
    mask = level.grids["wall_floors"][y][x]
    level.set_wall_floors(x, y, mask & ~(1 << floor) if mask else 0)


def _in(thing, x0, y0, x1, y1, floor):
    return thing.span == floor and x0 <= math.floor(thing.x) <= x1 and y0 <= math.floor(thing.y) <= y1


def _barricade_in(barricade, x0, y0, x1, y1, floor):
    return barricade.floor == floor and x0 <= barricade.x <= x1 and y0 <= barricade.y <= y1


def copy_area(level, a, b, floor):
    """The Area of `floor` between cells a and b."""
    x0, y0, x1, y1 = area_rect(level, a, b)
    area = Area(x1 - x0 + 1, y1 - y0 + 1, floor)
    for layer in SPAN_LAYERS:
        grid = level.grids[grid_name(layer, floor)]
        area.span[layer] = [row[x0:x1 + 1] for row in grid[y0:y1 + 1]]
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if _starts_on(level, x, y, floor):
                area.walls[(x - x0, y - y0)] = {layer: level.grids[layer][y][x] for layer in WALL_LAYERS}
    area.entities = [e.clone(x=e.x - x0, y=e.y - y0) for e in level.entities if _in(e, x0, y0, x1, y1, floor)]
    area.spawners = [replace(s, x=s.x - x0, y=s.y - y0) for s in level.spawners if _in(s, x0, y0, x1, y1, floor)]
    area.barricades = [replace(b, x=b.x - x0, y=b.y - y0) for b in level.barricades
                       if _barricade_in(b, x0, y0, x1, y1, floor)]
    return area


def clear_area(level, a, b, floor):
    """Empty `floor` between cells a and b: its span grids back to the floor's defaults (no room on a higher floor),
    its walls, items and spawn points gone. Other floors' walls stay."""
    x0, y0, x1, y1 = area_rect(level, a, b)
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            for layer in SPAN_LAYERS:
                name = grid_name(layer, floor)
                level.set(name, x, y, default_for(name))
            if _starts_on(level, x, y, floor):
                _drop_floor(level, x, y, floor)
    level.entities = [e for e in level.entities if not _in(e, x0, y0, x1, y1, floor)]
    level.spawners = [s for s in level.spawners if not _in(s, x0, y0, x1, y1, floor)]
    level.barricades = [b for b in level.barricades if not _barricade_in(b, x0, y0, x1, y1, floor)]


def paste_area(level, area, x, y, floor):
    """Put `area` onto `floor` with its top-left cell at (x, y), in place of what that floor had there (cells off the
    map are left out). Its walls start on `floor`; a wall of this floor where the area has none goes; walls of other
    floors stay. Items and spawn points that stood there on this floor make way for the area's."""
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(level.width - 1, x + area.width - 1), min(level.height - 1, y + area.height - 1)
    if x1 < x0 or y1 < y0:
        return
    level.entities = [e for e in level.entities if not _in(e, x0, y0, x1, y1, floor)]
    level.spawners = [s for s in level.spawners if not _in(s, x0, y0, x1, y1, floor)]
    level.barricades = [b for b in level.barricades if not _barricade_in(b, x0, y0, x1, y1, floor)]
    for cy in range(y0, y1 + 1):
        for cx in range(x0, x1 + 1):
            dx, dy = cx - x, cy - y
            for layer in SPAN_LAYERS:
                level.set(grid_name(layer, floor), cx, cy, area.span[layer][dy][dx])
            wall = area.walls.get((dx, dy))
            if wall is not None:
                if level.is_solid(cx, cy, floor) and not _starts_on(level, cx, cy, floor):
                    continue                            # (an older map's lower wall already fills this cell)
                mask = level.grids["wall_floors"][cy][cx] if level.walls[cy][cx] else 0
                for layer, value in wall.items():
                    level.set(layer, cx, cy, value)
                level.set_wall_floors(cx, cy, mask | 1 << floor)
            elif _starts_on(level, cx, cy, floor):
                _drop_floor(level, cx, cy, floor)
    inside = lambda t: x0 <= math.floor(t.x + x) <= x1 and y0 <= math.floor(t.y + y) <= y1
    level.entities += [e.clone(x=e.x + x, y=e.y + y, span=floor) for e in area.entities if inside(e)]
    level.spawners += [replace(s, x=s.x + x, y=s.y + y, span=floor) for s in area.spawners if inside(s)]
    level.barricades += [replace(b, x=b.x + x, y=b.y + y, floor=floor) for b in area.barricades
                         if x0 <= b.x + x <= x1 and y0 <= b.y + y <= y1]
    level.apply_prefabs()


# --------------------------------------------------------------------------- bringing things in from another map

IMPORT_KINDS = {"prefabs": "Prefabs", "lights": "Lights", "effects": "Effects", "glows": "Glow effects",
                "guns": "Guns",
                "ammo_types": "Ammo types",
                "throwables": "Throwables",
                "barricade_kinds": "Barricade types",
                "door_kinds": "Door types",
                "rail_kinds": "Railing types",
                "enemies": "Enemies"}                       # what can be brought in from another map, and its label
IMPORT_ORDER = ("lights", "effects", "glows", "ammo_types", "guns", "throwables", "prefabs",
                "barricade_kinds", "door_kinds", "rail_kinds", "enemies")     # each kind only names kinds before it
IMPORT_LIMITS = {"enemies": MAX_ENEMIES, "rail_kinds": MAX_RAIL_KINDS}                    # the most of a kind a map may have
REFERENCES = {                                              # the fields of each kind that name another thing
    "lights": (),
    "effects": (("light", "lights"),),
    "glows": (),
    "ammo_types": (("trail", "effects"), ("light", "lights"), ("player_hit_effects", "effects"),
                   ("player_hit_lights", "lights"), ("world_hit_effects", "effects"), ("world_hit_lights", "lights"),
                   ("explosion_effects", "effects"), ("explosion_lights", "lights")),
    "guns": (("ammo", "ammo_types"), ("muzzle", "effects"), ("flash", "lights"), ("powa_glow", "glows"),
             ("glow", "glows")),
    "throwables": (("trail", "effects"), ("light", "lights"), ("explosion_effects", "effects"),
                   ("explosion_lights", "lights"), ("cloud_effect", "effects")),
    "prefabs": (("light", "lights"), ("emits", "effects"), ("gun", "guns"), ("ammo", "ammo_types"),
                ("box_guns", "guns"), ("glow", "glows")),
    "barricade_kinds": (),
    "door_kinds": (),
    "rail_kinds": (),
    "enemies": (("death_effects", "effects"), ("death_lights", "lights")),
}
TAKEN_CHOICES = ("keep", "replace", "copy")                 # what to do when an imported name is already used


def things_named(level, kind):
    """{name: the thing} of one kind (IMPORT_KINDS) in a level."""
    return {thing.name: thing for thing in getattr(level, kind)}


def references(thing, kind):
    """[(kind, name)] of the other things `thing` names (empty names left out)."""
    out = []
    for field_name, other in REFERENCES[kind]:
        value = getattr(thing, field_name)
        for name in (value if isinstance(value, (list, tuple)) else (value,)):
            if name:
                out.append((other, name))
    return out


def with_needs(source, picks):
    """`picks` ({(kind, name)}) and everything they name, and everything those name, as far as `source` has them."""
    found, todo = set(), list(picks)
    while todo:
        kind, name = todo.pop()
        thing = things_named(source, kind).get(name)
        if thing is None or (kind, name) in found:
            continue
        found.add((kind, name))
        todo += references(thing, kind)
    return found


@dataclass
class ImportResult:
    added: list = field(default_factory=list)       # (kind, name) brought in under their own name
    replaced: list = field(default_factory=list)    # (kind, name) that replaced this map's thing of that name
    kept: list = field(default_factory=list)        # (kind, name) left out: this map's thing of that name is used
    same: list = field(default_factory=list)        # (kind, name) this map already has, just the same
    renamed: dict = field(default_factory=dict)     # (kind, old name) -> new name, for copies of taken names
    full: list = field(default_factory=list)        # (kind, name) left out: this map has the most of that kind
    needed: int = 0                                 # how many came in only because a picked thing names them

    def summary(self):
        count = len(self.added) + len(self.replaced) + len(self.renamed)
        parts = [f"Imported {count} thing{'s' if count != 1 else ''}"]
        if self.same:
            parts.append(f"{len(self.same)} already here")
        if self.needed:
            parts.append(f"{self.needed} of them needed by the ones picked")
        if self.replaced:
            parts.append(f"{len(self.replaced)} replaced")
        if self.renamed:
            parts.append(f"{len(self.renamed)} added as copies")
        if self.kept:
            parts.append(f"{len(self.kept)} kept as they were")
        if self.full:
            parts.append(f"{len(self.full)} left out (this map has as many as it may)")
        return ", ".join(parts)


def unique_thing_name(name, taken):
    """`name` with " 2", " 3"... added until it is not in `taken` (kept within MAX_NAME)."""
    number = 2
    while True:
        suffix = f" {number}"
        candidate = name[:MAX_NAME - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        number += 1


def import_things(level, source, picks, taken="copy"):
    """Copy the things in `picks` ({(kind, name)}) from the level `source` into `level`, with everything they name
    (a prefab's light and effect, a gun's ammo type, an ammo type's effects...). A thing whose name `level` already
    uses is kept as it is ("keep": the import uses this map's one), replaces it ("replace") or comes in as a copy
    under a new name ("copy"), and the imported things that name it are changed to name the copy. A thing this map
    already has exactly the same is left as it is whatever `taken` says, and a copy is not made twice: one already
    here under another name (from an earlier import) is used instead. Returns what was done (ImportResult)."""
    result = ImportResult()
    wanted = with_needs(source, picks)
    result.needed = len(wanted - set(picks))
    copies = {}
    for kind in IMPORT_ORDER:
        mine = getattr(level, kind)
        for name in sorted(n for k, n in wanted if k == kind):
            thing = things_named(source, kind)[name]
            thing = thing.clone() if kind in ("prefabs", "barricade_kinds", "door_kinds", "enemies")                 else replace(thing)
            existing = things_named(level, kind)
            if name in existing and taken == "keep":
                result.kept.append((kind, name))
                continue
            for field_name, other in REFERENCES[kind]:          # name the copies made above, not the originals
                value = getattr(thing, field_name)
                if isinstance(value, (list, tuple)):
                    setattr(thing, field_name, type(value)(copies.get((other, v), v) for v in value))
                else:
                    setattr(thing, field_name, copies.get((other, value), value))
            if name in existing and existing[name] == thing:
                result.same.append((kind, name))                    # nothing to bring in
                continue
            if name in existing and taken == "replace":
                mine[mine.index(existing[name])] = thing
                result.replaced.append((kind, name))
            elif name in existing:
                twin = next((t for t in mine if replace(t, name=name) == thing), None)
                if twin is not None:                                    # (an earlier import's copy, just the same)
                    copies[(kind, name)] = twin.name
                    result.same.append((kind, name))
                    continue
                if len(mine) >= IMPORT_LIMITS.get(kind, math.inf):
                    result.full.append((kind, name))
                    continue
                thing.name = unique_thing_name(name, set(existing))
                copies[(kind, name)] = thing.name
                result.renamed[(kind, name)] = thing.name
                mine.append(thing)
            elif len(mine) >= IMPORT_LIMITS.get(kind, math.inf):
                result.full.append((kind, name))                    # (no room for another of this kind)
            else:
                mine.append(thing)
                result.added.append((kind, name))
    level.apply_prefabs()                                       # (copies placed from a replaced prefab follow it)
    level.apply_barricade_kinds()                               # (and barricades from a replaced type)
    level.apply_door_kinds()                                    # (and doors)
    return result


def load_or_default(path=MAP_PATH):
    return load_level(path) if os.path.exists(path) else default_level()
