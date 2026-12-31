"""The running game without a window: the world, the players in it and one step of time.

No pygame. Each player is described to tick() by an Inputs (what their keys and mouse asked for this
step), so the same code runs a local game, a host working out everyone's moves, and tests. main.py
only reads the keyboard into an Inputs and draws what the Game holds.
"""
import math
import random
from dataclasses import dataclass, field, replace

from bomb import Round
from character import (SHIRTS, VIEWS, character_view, frame_row, player_actions, player_look_row, player_pictures,
                       pose)
from constants import MOVE_SPEED, PLAYER_HEIGHT
from entities import Entities, PlayerStats
from explosions import blast_results
from inventory import Inventory
from gungame import GunGameRound
from koth import HillRound
from logic import Logic
from lobby import LobbyRound
from mopowa import glow_sprites, held_glow, picture_color, powa_sprites
from respawn import RESPAWN_MODES, Respawns
from sound import REACH, fire_sound, hit_sound, steps_taken
from throwables import BURN_TICK, age as age_clouds, blinding, burning, cloud_from, in_fire, smoke_between
from throwables import sprites as cloud_sprites
from zombies import ZombieRound
from mapfile import ENEMY_SPAWN, MAX_BUY_ITEMS, MAX_MONEY, AmmoType
from physics import look, spawn, spawn_at, step
from projectiles import MAX_STEP, MUZZLE, Hit, Projectiles, melee_strike, muzzle_shift
from tracers import tracer_event


MAX_STEP_DT = 0.05              # longest time one player's step may cover (main.py caps frames at this too)
HIT_FLASH = 0.25                # seconds a player who was hurt shows red to the others
HIT_TINT = (1.0, 0.45, 0.45, 0.0, 0.35, 0.0, 0.0, 0.0, 0.35)   # the color matrix of a player just hurt (red)
IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
MAX_PLAYER_NAME = 16            # characters in a player's name
NO_TEAM = 0                     # a player on no team: everyone else is an opponent
PIXEL = PLAYER_HEIGHT / 32      # one pixel of the character pictures (a 32 pixel tile is a whole player), in cells
HAND_STANDING = (8, 1, 12)      # where a player's gun hand is, in those pixels: out to their right (seen from the
HAND_CROUCHED = (7, 9, 9)       # front), ahead of them (seen in profile) and above their feet
HELD_NUDGE = 0.04               # cells a held gun is moved toward the viewer (in front of the body) or away (behind it)
HELD_KICK = 0.1                 # seconds a held gun shows kicked after a shot (or jabbed forward after a swing)
KICK_BACK, KICK_RISE = 3, 1.5   # how far a shot throws the held gun back and up, in character pixels
JAB = 4                         # how far a swing pushes a held melee weapon forward, in character pixels


@dataclass
class Inputs:
    """What one player asked for during one step."""
    forward: int = 0                # -1, 0 or 1
    strafe: int = 0
    turn: float = 0.0               # radians to turn this step (keys and mouse, already scaled)
    tilt: float = 0.0               # radians to tilt the view this step
    jump: bool = False
    sprint: bool = False
    fire: bool = False              # the trigger is held
    reload: bool = False
    equip: tuple = ()               # gun slots (0 based) to take out, in order
    cycle: int = 0                  # steps through the guns, as with the mouse wheel
    buy: tuple = ()                 # entries of the map's buy menu (0 based) to buy, in order
    use: bool = False               # the use key (E) is held: plants or defuses the bomb, buys an item
    drop: bool = False              # throw the bomb (G), the way the player looks
    crouch: bool = False            # Ctrl is held: crouch (see physics.set_crouch)
    ready: bool = False             # the ready key (F) was pressed: ready, or not ready again, in the lobby
    throw: bool = False             # the throw key (Q) was pressed: throw one of the chosen throwable
    next_throwable: bool = False    # T was pressed: choose the next throwable carried

    def then(self, later):
        """These inputs (from frames no step has been run for yet) and a `later` frame's, as one step's: what is
        held down is as `later` has it, the turning adds up, and a press (or a click of the trigger) in either
        counts."""
        return Inputs(forward=later.forward, strafe=later.strafe, turn=self.turn + later.turn,
                      tilt=self.tilt + later.tilt, jump=self.jump or later.jump, sprint=later.sprint,
                      fire=self.fire or later.fire, reload=self.reload or later.reload, equip=self.equip + later.equip,
                      cycle=self.cycle + later.cycle, buy=self.buy + later.buy, use=later.use,
                      drop=self.drop or later.drop, crouch=later.crouch, ready=self.ready or later.ready,
                      throw=self.throw or later.throw, next_throwable=self.next_throwable or later.next_throwable)

    def held(self):
        """Only what is held down (no turning, no presses): the inputs of a frame's steps after the first."""
        return Inputs(forward=self.forward, strafe=self.strafe, sprint=self.sprint, fire=self.fire, use=self.use,
                      crouch=self.crouch)

    def to_dict(self):
        return {"forward": self.forward, "strafe": self.strafe, "turn": self.turn, "tilt": self.tilt,
                "jump": self.jump, "sprint": self.sprint, "fire": self.fire, "reload": self.reload,
                "equip": list(self.equip), "cycle": self.cycle, "buy": list(self.buy), "use": self.use,
                "drop": self.drop, "crouch": self.crouch, "ready": self.ready, "throw": self.throw,
                "next_throwable": self.next_throwable}

    @classmethod
    def from_dict(cls, data):
        """Inputs from a message, ignoring anything missing or of the wrong kind (it came off the network)."""
        def number(key, kind, low, high):
            value = data.get(key, 0)
            return kind(max(low, min(high, value))) if isinstance(value, (int, float)) else kind(0)
        equip, buy = data.get("equip", ()), data.get("buy", ())
        return cls(number("forward", int, -1, 1), number("strafe", int, -1, 1),
                   number("turn", float, -3.2, 3.2), number("tilt", float, -3.2, 3.2),
                   bool(data.get("jump")), bool(data.get("sprint")), bool(data.get("fire")),
                   bool(data.get("reload")),
                   tuple(i for i in equip if isinstance(i, int) and 0 <= i < 9)[:9]
                   if isinstance(equip, (list, tuple)) else (),
                   number("cycle", int, -9, 9),
                   tuple(i for i in buy if isinstance(i, int) and not isinstance(i, bool)
                         and 0 <= i < MAX_BUY_ITEMS)[:8] if isinstance(buy, (list, tuple)) else (),
                   bool(data.get("use")), bool(data.get("drop")), bool(data.get("crouch")), bool(data.get("ready")),
                   bool(data.get("throw")), bool(data.get("next_throwable")))


def move_body(world, body, wish, dt, speed=MOVE_SPEED):
    """Move and turn a player's body by what `wish` asked for over dt seconds, walking at `speed` (a downed player in
    zombies crawls). A joiner runs this too, ahead of the host, to predict where its own moves will put it."""
    step(world, body, wish.forward, wish.strafe, wish.turn, wish.jump, dt, wish.sprint, wish.crouch, speed)
    look(body, wish.tilt)


def speed_of(round_, player_id):
    """How fast a player walks in a round (or a round's view, for a joiner's prediction): MOVE_SPEED unless the
    round says otherwise (a downed player in zombies crawls)."""
    speed = getattr(round_, "speed_of", None)
    return MOVE_SPEED if speed is None else speed(player_id)


def muzzle_event(effect, body, offset=None, shift=(0.0, 0.0, 0.0)):
    """(effect, x, y, z, dx, dy, dz[, ox, oy, oz]): `effect` played at the muzzle of a gun fired by `body`, along
    its aim, starting at `offset` from the muzzle if the gun overrides the effect's own. `shift` moves the muzzle
    itself (where the gun's bullets come from: see projectiles.muzzle_shift)."""
    cp = math.cos(body.pitch)
    dx, dy, dz = math.cos(body.angle) * cp, math.sin(body.angle) * cp, math.sin(body.pitch)
    event = (effect, body.x + dx * MUZZLE + shift[0], body.y + dy * MUZZLE + shift[1],
             body.eye_z - 0.03 + dz * MUZZLE + shift[2], dx, dy, dz)
    return event + tuple(offset) if offset is not None else event


def struck_cell(world, hit):
    """(x, y, floor) of the cell whose wall, floor or ceiling a bullet or swing struck at `hit` (the last open point
    before it, heading dx, dy, dz), the floor being the one whose room it was flying through; None if nothing solid
    is just ahead of it."""
    floor = max(0, world.span_at(hit.x, hit.y, hit.z, grounded=False))
    for i in range(1, 9):
        ahead = MAX_STEP * i / 4
        x, y, z = hit.x + hit.dx * ahead, hit.y + hit.dy * ahead, hit.z + hit.dz * ahead
        if not world.point_open(x, y, z):
            return math.floor(x), math.floor(y), floor
    return None


def eye(body):
    """(x, y, z) of a player's (or an enemy's) eye, where the sounds they make come from."""
    return body.x, body.y, body.eye_z


def character_tile_for(first_tile, player_id, viewer_angle=None, angle=None, posed=0.0, pitch=0.0):
    """The picture of a player seen by someone else: the shirt color follows their id, the side shown
    which way they face (`angle`) as seen looking along `viewer_angle` (the front if either is unknown), the pose
    `posed` (character.pose: standing, crouching or a step of walking), looking `pitch` radians up (for a sheet
    drawn looking up and down: character.player_look_row)."""
    view = 0 if viewer_angle is None or angle is None else character_view(viewer_angle, angle)
    row = player_look_row(pitch) + frame_row(player_actions(), posed)
    return first_tile + (player_id % len(SHIRTS)) * player_pictures() + row * VIEWS + view


def clean_name(text):
    """A player name as it may be used: printable characters only, trimmed, at most MAX_PLAYER_NAME long ("" for
    anything that is not text)."""
    if not isinstance(text, str):
        return ""
    return "".join(c for c in text if c.isprintable()).strip()[:MAX_PLAYER_NAME]


def shown_name(name, player_id):
    """What a player is called on screen: their name, or "Player N" when they have none."""
    return name or f"Player {player_id + 1}"


def same_team(a, b):
    """True if two players' teams make them teammates (players on no team have none)."""
    return a != NO_TEAM and a == b


def watchable_ids(settings, viewer, team, alive, teams):
    """The players a knocked-out `viewer` on `team` may watch (the map's death camera), in the order clicking goes
    through them: nobody with the death camera off, else their living teammates, then (death_cam_who "all", or free
    for all and Gun Game, which have no teammates) the other living players. `alive` is the ids still in, `teams` id -> team."""
    if not settings.death_cam:
        return []
    others = sorted(pid for pid in alive if pid != viewer)
    mates = [pid for pid in others if same_team(teams.get(pid, NO_TEAM), team)]
    if settings.death_cam_who == "all" or settings.mode in ("ffa", "gungame"):
        return mates + [pid for pid in others if pid not in mates]
    return mates


def next_watch(ids, current, step=0):
    """Who to watch out of `ids`: `current` moved `step` along them (round and round), or the first of them when
    `current` can no longer be watched (they were knocked out too). None when there is nobody."""
    if not ids:
        return None
    if current not in ids:
        return ids[0]
    return ids[(ids.index(current) + step) % len(ids)]


def hit_tint(hit):
    """The color matrix of a player hurt `hit` seconds of HIT_FLASH ago from the end: red, fading back to their own
    colors as hit runs out (None when it has)."""
    if hit <= 0.0:
        return None
    k = min(1.0, hit / HIT_FLASH)
    return tuple(i + (t - i) * k for i, t in zip(IDENTITY, HIT_TINT))


def character_sprite(body, first_tile, player_id, viewer_angle=None, hit=0.0):
    """(x, y, z, size, tile) of a player seen by someone else, tinted red while `hit` (see hit_tint) lasts. A crouching
    player is drawn with the crouching pictures, on the same size of sprite (the figure in them is shorter), a walking
    one with the walking pictures (character.pose)."""
    sprite = (body.x, body.y, body.z, PLAYER_HEIGHT, character_tile_for(
        first_tile, player_id, viewer_angle, body.angle, pose(body.crouched, body.walked, body.walking), body.pitch))
    tint = hit_tint(hit)
    return sprite if tint is None else sprite + (0.0, 1.0, 0.0, tint)


def held_sprite(body, gun, viewer_angle=None, kick=0.0):
    """The sprite of `gun` in the hand of a player (`body`) seen by someone looking along `viewer_angle`, or None
    when the gun has no held picture. It follows the character picture shown (see character_view): seen from the
    front or the back it is the gun's end-on picture, otherwise its side picture turned with the player (narrowed
    and mirrored as the sprite's spin does), muzzle the way they face. It is moved a little toward the viewer so
    it is drawn over the body, or away (behind it) when the player faces away. `kick` (seconds of HELD_KICK left
    after a shot) throws it back and up, or for a melee weapon pushes it forward, settling back as kick runs out."""
    if gun is None or gun.held_tile < 0:
        return None
    view = 0 if viewer_angle is None else character_view(viewer_angle, body.angle)
    turn = view * math.tau / VIEWS                              # 0 facing the viewer, a quarter turn facing their left
    side, front = math.sin(turn), math.cos(turn)
    out, ahead, up = HAND_CROUCHED if body.crouched else HAND_STANDING
    k = max(0.0, min(1.0, kick / HELD_KICK))
    if gun.melee:
        ahead += JAB * k
    else:
        ahead, up = ahead - KICK_BACK * k, up + KICK_RISE * k
    across = -(out * front + ahead * side) * PIXEL             # to the viewer's right, on the screen
    toward = HELD_NUDGE if front > -0.5 else -HELD_NUDGE
    look_x, look_y = math.cos(viewer_angle or 0.0), math.sin(viewer_angle or 0.0)
    x = body.x - look_y * across - look_x * toward
    y = body.y + look_x * across - look_y * toward
    end_on = view in (0, VIEWS // 2)
    tile = gun.held_end_tile if end_on and gun.held_end_tile >= 0 else gun.held_tile
    spin = 0.0 if end_on else turn - math.pi / 2                # the side picture's muzzle points to its left
    return (x, y, body.z + (up - 16) * PIXEL, PLAYER_HEIGHT, tile, spin)     # (its grip, pixel 16, in the hand)


def held_gun_sprites(body, gun, viewer_angle=None, kick=0.0, powered=False, glow=None, clock=0.0, tint=None):
    """[] or the sprites of `gun` in a player's hand (see held_sprite), in its own colors (Gun.color), glowing with
    `glow` (Level.glow_of) at game time `clock`, and purple (or toward `tint`, its mo-powa level's) too for a gun
    the mo-powa-baby o punch punched (`powered`: `gun` is then its Gun.powered()) (see mopowa.powa_sprites)."""
    sprite = held_sprite(body, gun, viewer_angle, kick)
    if sprite is None:
        return []
    if powered:
        return powa_sprites(sprite, gun, viewer_angle, glow, clock, tint)
    color = picture_color(gun)
    if glow is None and color is None:
        return [sprite]
    return glow_sprites(sprite, glow, viewer_angle, clock, color)


class SpawnOrder:
    """Where each player comes into the game, from the map's spawners (mapfile.Spawner).

    A round goes through the spawners from the lowest order up: each player comes in at a spawner of the
    lowest order that still has one not used in this round, picked at random among those. When every spawner
    has been used, a new round starts at the lowest order again. So two order-0 spawners take the first two
    players in a random order, an order-1 spawner the third, and the fourth starts the round over. Joining,
    coming back after being knocked out and a map reload all take the next place. A map without spawners
    puts everyone at its start. Spawners turned off (mapfile.Spawner.enabled, or a trigger: `on` says which are on)
    are left out, unless every one a player could use is off."""

    def __init__(self, level, rng, on=None):
        self.level, self.rng = level, rng
        self.on = on or (lambda index: True)    # whether the spawner of that index is on
        self.used = {}                      # team -> indices of the spawners used in this round

    def restart(self):
        """Start a new round of spawners (bomb defusal does at the start of each of its rounds)."""
        self.used = {}

    def choices(self, team):
        """The spawners a player of `team` may come in at: their team's and those for anyone, or all of them when
        there are none of those (and for a player on no team). Never the enemies' (ENEMY_SPAWN)."""
        players = [i for i, s in enumerate(self.level.spawners) if s.team != ENEMY_SPAWN]
        players = [i for i in players if self.on(i)] or players     # (all off: as if all were on)
        if team:
            mine = [i for i in players if self.level.spawners[i].team in (0, team)]
            if mine:
                return mine
        return players

    def next_index(self, team=0):
        """The index of the spawner the next player (of `team`) comes in at (None: the map has none for players)."""
        spawners = self.level.spawners
        allowed = self.choices(team)
        if not allowed:
            return None
        used = self.used.setdefault(team, set())
        if all(i in used for i in allowed):
            used.clear()                    # every one has been used: a new round
        free = [i for i in allowed if i not in used]
        lowest = min(spawners[i].order for i in free)
        pick = self.rng.choice([i for i in free if spawners[i].order == lowest])
        used.add(pick)
        return pick

    def body(self, world, team=0):
        """A player's body at the next place to come in at (one of their team's)."""
        index = self.next_index(team)
        if index is None:
            return spawn(self.level, world)
        s = self.level.spawners[index]
        return spawn_at(world, s.x, s.y, s.span, s.angle)


@dataclass
class PlayerState:
    """One player: where they are (body), what pickups changed (stats) and what they carry, how much longer they
    show red to the others after being hurt (hit, seconds), their name and their team (NO_TEAM for none). `alive` is
    False while they are out of a round (bomb defusal) or waiting to respawn (King of the Hill): they are not drawn,
    hit or moved meanwhile."""
    body: object
    stats: PlayerStats = field(default_factory=PlayerStats)
    inventory: Inventory = field(default_factory=Inventory)
    hit: float = 0.0
    kick: float = 0.0               # seconds the gun in their hands shows kicked from their last shot (HELD_KICK)
    calm: float = 0.0               # seconds until their health starts coming back by itself (the map's regen_delay)
    stride: float = 0.0             # cells walked since their last footstep
    name: str = ""
    team: int = NO_TEAM
    alive: bool = True
    god: bool = False               # nothing hurts them (the /god command)
    speed: float = 1.0              # times as fast as the round lets them walk (the /speed command)
    blind: float = 0.0              # seconds they are still blinded by a flash (see throwables.py)


@dataclass
class Events:
    """What happened to one player during a step, for the screen (recoil, pickup text)."""
    fired: int = 0                  # shots fired
    picked: list = field(default_factory=list)      # messages of the pickups made
    hurt: float = 0.0               # damage taken (the screen flashes red)
    hits: list = field(default_factory=list)        # [zone, killed] of each player or enemy their shots struck (zone
                                                    # "" where none counted: see Game.strike), for the hit marker

    def then(self, later):
        """These and a `later` step's, as one frame's."""
        return Events(self.fired + later.fired, self.picked + later.picked, self.hurt + later.hurt,
                      self.hits + later.hits)


def make_round(game):
    """The lobby's LobbyRound while the game is waiting in a lobby map (game.lobby), else the rounds of the game's map
    mode: bomb defusal's Round, King of the Hill's HillRound, the zombies' rounds of
    enemies (ZombieRound), Gun Game's GunGameRound, Respawns for the other modes on a map with a respawn delay, or None (players come straight
    back)."""
    if game.lobby:
        return LobbyRound(game)
    mode = game.level.settings.mode
    if mode == "bomb":
        return Round(game)
    if mode == "koth":
        return HillRound(game)
    if mode == "zombies":
        return ZombieRound(game)
    if mode == "gungame":
        return GunGameRound(game)
    if mode in RESPAWN_MODES and game.level.settings.respawn_delay > 0:
        return Respawns(game)
    return None


class Game:
    def __init__(self, level, world, rng=None, character_tile=None, lobby=False):
        """`character_tile` is the first of the character pictures in the renderer's textures (see
        character.py); without it other players are not drawn. With `lobby`, `level` is a lobby map where everyone
        waits until they are all ready (see lobby.py), whatever its mode."""
        self.character_tile = character_tile
        self.level = level
        self.world = world
        self.items = Entities(level, world)
        self.rng = rng or random.Random()
        self.projectiles = Projectiles(self.rng)
        self.spawns = SpawnOrder(level, self.rng, self.spawner_on)       # where players come in
        self.players = {}           # player id -> PlayerState
        self.fx = []                # particle effects to play, (name, x, y, z, dx, dy, dz[, ox, oy, oz]), until take_fx()
        self.hurts = {}             # player id -> damage taken, until take_hurts()
        self.dealt = {}             # player id -> [zone, killed] of each hit of theirs (see strike), until take_dealt()
        self.flashes = []           # lights to flash, (name, x, y, z), until take_flashes()
        self.tracers = []           # tracers of raycast shots (see tracers.tracer_event), until take_tracers()
        self.sounds = []            # sounds to play, (name, x, y, z, reach, owner, predicted) (see sound()), until
                                    # take_sounds()
        self.notes = {}             # player id -> messages for them (what they bought), until advance_world()
        self.using = set()          # the players holding the use key last step (an item is bought on the press)
        self.clock = 0.0            # seconds the world has run (the planted bomb blinks by it)
        self.clouds = []            # smoke and fire left where thrown things went off (throwables.Cloud)
        self.next_cloud = 1
        self.lobby = lobby          # waiting in a lobby map (round is then a LobbyRound)
        self.round = None
        self.logic = Logic(self)            # the map's triggers, counters, doors and targets (every mode)
        self.round = make_round(self)       # bomb defusal's or King of the Hill's rounds (None in the other modes)

    def spawner_on(self, index):
        """Whether the level's spawn point `index` is in use (see Logic.spawner_on)."""
        logic = getattr(self, "logic", None)
        return logic is None or logic.spawner_on(index)

    def load_level(self, level, world, character_tile=None, lobby=False):
        """Swap in a new map while the game runs. Everything in flight is dropped and every player is back at
        the new start with full health and only what a new player carries (their score and money stay): the old
        inventories name guns and ammo the new map may no longer have. Teams are dealt out again, as the new map
        may be played in another mode. With `lobby` it is a lobby map (see Game())."""
        self.level, self.world, self.lobby = level, world, lobby
        if character_tile is not None:
            self.character_tile = character_tile
        self.items = Entities(level, world)
        self.projectiles.bullets, self.projectiles.bounces, self.clouds = [], [], []
        self.fx, self.flashes, self.tracers, self.sounds = [], [], [], []
        self.spawns = SpawnOrder(level, self.rng, self.spawner_on)       # a new round of the new map's spawners
        self.notes = {}
        for state in self.players.values():             # in place: sessions hold on to these PlayerStates
            state.team = NO_TEAM
            state.alive = True
        for pid, state in sorted(self.players.items()):
            state.team = self.team_for(pid)
            self.respawn(state)
        self.round = None
        self.logic = Logic(self)                        # (the new map's triggers, from the start)
        self.round = make_round(self)                   # a new match

    def add_player(self, player_id):
        """Put a new player in the game, at the next spawner (or the level's start), on a team if the map's mode
        has them, with the map's starting money and loadout."""
        team = self.team_for(player_id)
        state = PlayerState(self.spawns.body(self.world, team))
        state.team = team
        state.stats.money = self.level.settings.start_money
        self.respawn(state, body=state.body)
        self.players[player_id] = state
        if self.round is not None:
            self.round.joined(player_id)
        return state

    def team_for(self, player_id):
        """The team a player joining now goes on: none in free for all, team 1 for everyone in co-op and zombies, and
        in two teams the one with fewer players (team 1 when they are even)."""
        mode = self.level.settings.mode
        if mode in ("coop", "zombies"):
            return 1
        if not self.level.settings.has_teams():
            return NO_TEAM
        counts = {1: 0, 2: 0}
        for pid, state in self.players.items():
            if pid != player_id and state.team in counts:
                counts[state.team] += 1
        return 1 if counts[1] <= counts[2] else 2

    def respawn(self, state, body=None):
        """Bring a player (back) in, at the next spawner unless `body` is given, with the map's full health and only
        what a new player carries: the map's starting loadout. Their score and money stay."""
        settings = self.level.settings
        state.body = body or self.spawns.body(self.world, state.team)
        state.stats = PlayerStats(score=state.stats.score, health=settings.max_health, max_health=settings.max_health,
                                  money=state.stats.money)
        state.inventory = Inventory()
        state.blind = 0.0
        self.give_start_items(state.inventory)

    def give_start_items(self, inventory):
        """Hand `inventory` the map's starting loadout, in its order (the first gun ends up in their hands). A gun
        the map no longer has is skipped."""
        guns = {g.name: g for g in self.level.guns}
        for entry in self.level.settings.start_items:
            if entry.kind == "gun" and entry.name in guns:
                inventory.give_gun(guns[entry.name])
            elif entry.kind == "item" and entry.amount >= 1:
                inventory.add_item(entry.name, int(entry.amount))
            elif entry.kind == "ammo":
                inventory.add_ammo(entry.name, int(entry.amount))
            elif entry.kind == "throwable" and self.level.throwable(entry.name) is not None:
                inventory.add_throwable(self.level.throwable(entry.name), int(entry.amount))

    def can_hurt(self, attacker, target):
        """Whether `attacker`'s bullets and blasts hurt `target`: always themselves and opponents, teammates only
        with the map's friendly fire on."""
        if attacker is None or attacker == target or self.level.settings.friendly_fire:
            return True
        a, b = self.players.get(attacker), self.players.get(target)
        return a is None or b is None or not same_team(a.team, b.team)

    def buy(self, player_id, index):
        """Buy entry `index` of the map's buy menu for a player: they get what it gives if the menu is on and they
        have enough money or score for it (which it then costs them). Returns the message to show them."""
        settings, state = self.level.settings, self.players[player_id]
        if not settings.buy_menu or not 0 <= index < len(settings.buy_items):
            return "Nothing to buy"
        if self.round is not None and not self.round.can_buy():
            return "The buy time is over"
        entry = settings.buy_items[index]
        if not entry.offered_to(state.team, settings.has_teams()):
            return f"{entry.label()} is not for sale to your team"
        price = 0.0 if settings.buy_cost == "free" else entry.price
        have = state.stats.money if settings.buy_cost == "money" else state.stats.score
        if price > 0 and have < price:
            return f"Not enough {settings.buy_cost} for {entry.label()} ({price:g})"
        if entry.kind == "gun":
            gun = next((g for g in self.level.guns if g.name == entry.gun), None)
            if gun is None:
                return f"{entry.label()} is not for sale"
            state.inventory.give_gun(gun)
        elif entry.kind == "item":
            state.inventory.add_item(entry.item, entry.amount)
        elif entry.kind == "throwable":
            thrown = self.level.throwable(entry.item)
            if thrown is None:
                return f"{entry.label()} is not for sale"
            if not state.inventory.add_throwable(thrown, int(entry.amount)):
                return f"You cannot carry more {thrown.name}"
        elif entry.kind == "health":
            if state.stats.health >= state.stats.max_health:
                return "Health is already full"
            state.stats.health = min(state.stats.max_health, state.stats.health + entry.amount)
        if price > 0 and settings.buy_cost == "money":
            state.stats.money -= price
        elif price > 0:
            state.stats.score -= price
        return f"Bought {entry.label()}" + (f" for {price:g}" if price > 0 else "")

    def remove_player(self, player_id):
        if self.round is not None and player_id in self.players:
            self.round.left(player_id)
        self.players.pop(player_id, None)
        self.using.discard(player_id)
        if self.round is not None:
            self.round.after_leaving()

    def move_player(self, player_id, wish, dt):
        """One player's part of dt seconds: switching guns, moving, looking and firing. Returns how many
        shots they fired. A host calls this for each of a joiner's steps, each with that step's own dt."""
        state = self.players[player_id]
        if self.round is not None:
            wish = self.round.act(player_id, wish, dt)     # (no moving while frozen, planting or out of the round)
        body, inventory = state.body, state.inventory
        for index in wish.buy:
            said = self.buy(player_id, index)
            self.notes.setdefault(player_id, []).append(said)
            if said.startswith("Bought"):
                self.sound("buy", eye(body), REACH["buy"])
        if wish.use and player_id not in self.using and state.alive:     # (pressed, not held: one buy a press)
            bought = self.items.buy(body, state.stats, inventory, who=player_id)
            if bought is not None:
                self.notes.setdefault(player_id, []).append(bought)
            may_use = getattr(self.round, "may_use", None)
            if may_use is None or may_use(player_id):       # (an interact point, else a door: see logic.Logic.use)
                self.logic.use(player_id)
        (self.using.add if wish.use else self.using.discard)(player_id)
        for slot in wish.equip:
            inventory.equip(slot)
        if wish.cycle:
            inventory.cycle(wish.cycle)
        was = (body.x, body.y, body.on_ground, body.vz)
        move_body(self.world.for_team(state.team), body, wish, dt,     # (through their own team's barriers only)
                  speed_of(self.round, player_id) * state.speed)
        state.stride, steps = steps_taken(state.stride, was, body, wish.sprint)
        for name, reach in steps:
            self.sound(name, (body.x, body.y, body.z + 0.05), reach, player_id, predicted=True)
        held = inventory.current()
        was_reloading = held is not None and held.reloading
        fired = inventory.update(dt, wish.fire, wish.reload,
                                 max(1.0, state.stats.perks.get("double_tap", 1.0)),    # (the double tap perk)
                                 max(1.0, state.stats.perks.get("fast_hands", 1.0)))    # (the fast hands perk)
        if fired:
            state.kick = HELD_KICK
        for gun in fired:
            name, reach = fire_sound(gun)
            self.sound(name, eye(body), reach, player_id, predicted=True)
            if gun.melee:
                hit = melee_strike(self.world.for_team(state.team), body, gun, self.level.ammo_for(gun), self.targets(),
                                   player_id)
                if hit is not None:
                    self.strike(hit)
            elif self.level.settings.hitscan(gun):
                for start, end, hit in self.projectiles.raycast(self.world.for_team(state.team), body, gun,
                                                                self.level.ammo_for(gun), self.targets(), player_id):
                    if gun.tracer:
                        self.tracers.append(tracer_event(start, end, gun))
                    if hit is not None:
                        self.strike(hit)
            else:
                self.projectiles.fire(body, gun, self.level.ammo_for(gun), player_id, state.team)
            shift = muzzle_shift(gun, body.angle)
            if gun.muzzle:
                self.fx.append(muzzle_event(gun.muzzle, body, (gun.muzzle_offset_x, gun.muzzle_offset_y, gun.muzzle_offset_z)
                                            if gun.muzzle_override else None, shift))
            if gun.flash:
                self.flashes.append(muzzle_event(gun.flash, body, None, shift)[:4])
        if wish.next_throwable:
            inventory.next_throwable()
        if wish.throw and state.alive:
            self.throw(player_id)
        if inventory.current() is held and held is not None and held.reloading and not was_reloading:
            self.sound(held.gun.reload_sound or "reload", eye(body), REACH["reload"], player_id)
        return len(fired)

    def sound(self, name, at, reach, owner=None, predicted=False):
        """Play sound `name` at `at` (x, y, z), heard up to `reach` cells away. `predicted` says `owner` plays it for
        themselves the moment it happens, so a host does not send it back to them (see sound.PREDICTED)."""
        self.sounds.append((name, *at, reach, owner, predicted))

    def hurt(self, player_id, damage, attacker=None):
        """Take `damage` off a player's health. At zero they are out: back in at the next spawner (or the level's
        start), with full health and only what a new player carries (their score and money stay), and `attacker`,
        if that was an opponent, earns the map's score and money for knocking someone out. Returns whether it took
        them to zero."""
        state = self.players[player_id]
        if not state.alive or (state.god and damage > 0):
            return False                                # (out of the round, or /god: nothing reaches them)
        if damage > 0:
            self.hurts[player_id] = self.hurts.get(player_id, 0.0) + damage
            self.sound("hurt", eye(state.body), REACH["hurt"])
            state.hit = HIT_FLASH
            state.calm = self.level.settings.regen_delay
        state.stats.health = max(0.0, state.stats.health - damage)
        if (state.stats.health <= 0.0 and "quick_revive" in state.stats.perks
                and not isinstance(self.round, ZombieRound)):   # (zombies: they go down and get up: see killed)
            del state.stats.perks["quick_revive"]
            state.stats.health = state.stats.max_health / 2     # quick revive: back up at once, where they are
            self.notes.setdefault(player_id, []).append("Quick revive used")
            return True
        if state.stats.health <= 0.0:
            settings = self.level.settings
            winner = self.players.get(attacker)
            if winner is not None and attacker != player_id and not same_team(winner.team, state.team):
                winner.stats.score += settings.kill_score
                cap = min(MAX_MONEY, settings.money_cap) if settings.mode == "bomb" else MAX_MONEY
                winner.stats.money = min(cap, winner.stats.money + settings.kill_money)
                scored = getattr(self.round, "scored", None)    # (Gun Game: the next gun)
                if scored is not None:
                    scored(attacker, player_id)
            if self.round is not None:
                self.round.killed(player_id)            # out until the next round (or the respawn time)
            else:
                self.respawn(state)                     # in place: sessions hold on to this PlayerState
            return True
        return False

    def throw(self, player_id):
        """A player throws one of their chosen throwable (see Inventory.take_throwable), if they have one ready."""
        state = self.players[player_id]
        inventory = state.inventory
        thrown = self.level.throwable(inventory.selected_throwable())
        if thrown is None:                              # (one the map no longer has: nothing to throw it as)
            inventory.throwables.pop(inventory.selected_throwable(), None)
            return
        if inventory.take_throwable(thrown.throw_delay):
            self.projectiles.throw(state.body, thrown, player_id, state.team)
            self.sound(thrown.throw_sound or "swing", eye(state.body), REACH["swing"], player_id)

    def go_off(self, hit):
        """A thrown thing went off at `hit`: it explodes, leaves its cloud (smoke or fire) and blinds whoever sees it,
        as its Throwable says, with its effects, lights and sound (the stock explosion for one that explodes, else the
        stock impact)."""
        thrown = hit.thrown
        if hit.blast is not None:
            self.explode(hit)
        else:
            self.burst(thrown, hit, "impact")
        if thrown.cloud != "none":
            floor = self.world.floor_z(hit.x, hit.y, hit.z + 0.05, grounded=False)
            self.clouds.append(cloud_from(thrown, self.next_cloud, hit.x, hit.y, hit.z, hit.owner,
                                          floor if floor <= hit.z + 0.05 else None))
            self.next_cloud += 1
        if thrown.blind_time > 0.0:
            self.blind(thrown, hit.x, hit.y, hit.z + 0.05)

    def burst(self, blast, hit, stock="explosion"):
        """Play the explosion effects, lights and sound of `blast` (an AmmoType or a Throwable) where `hit` went off."""
        for effect in blast.explosion_effects:
            self.fx.append((effect, hit.x, hit.y, hit.z, -hit.dx, -hit.dy, -hit.dz))
        for light in blast.explosion_lights:
            self.flashes.append((light, hit.x, hit.y, hit.z))
        self.sound(blast.explosion_sound or stock, (hit.x, hit.y, hit.z), REACH[stock])

    def blind(self, thrown, x, y, z):
        """A flash of `thrown` at (x, y, z): every player in the round who sees it (no wall, floor or smoke between it
        and their eye) is blinded for as long as throwables.blinding says, unless already blinded for longer."""
        for state in self.players.values():
            body = state.body
            if not state.alive:
                continue
            at = eye(body)
            seconds = blinding(thrown.blind_time, thrown.blind_radius, x, y, z, at, body.angle, body.pitch)
            if (seconds > state.blind and self.world.line_clear(at, (x, y, z))
                    and not smoke_between(self.clouds, at, (x, y, z))):
                state.blind = seconds
    def explode_at(self, blast, x, y, z, owner=None, hurts="everyone"):
        """An explosion of `blast` (an AmmoType) at (x, y, z) that no bullet set off (a trigger's): see explode. Its
        effects spray up."""
        self.explode(Hit(x, y, z, 0.0, owner, None, dz=-1.0, blast=blast), hurts)

    def explode(self, hit, hurts="everyone"):
        """A bullet that explodes struck at `hit`: play its explosion, then hurt and throw every player it reaches
        (`hurts`: everyone, only "enemies", only "players", or "nobody"). A player thrown into the air loses the
        ground under them, so their own momentum takes over."""
        self.burst(hit.blast, hit)
        bodies = ([(pid, state.body) for pid, state in self.players.items() if state.alive]
                  if hurts in ("everyone", "players") else [])
        bodies += self.other_targets() if hurts in ("everyone", "enemies") else []
        for pid, damage, (vx, vy, vz) in blast_results(self.world, hit.blast, hit.x, hit.y, hit.z, hit.owner, bodies):
            if pid not in self.players:
                self.round.hurt_target(pid, damage, hit.owner, (vx, vy, vz))
                continue
            if not self.can_hurt(hit.owner, pid):
                continue                                # a teammate's blast, without friendly fire
            state = self.players[pid]
            body = state.body
            self.hurt(pid, damage, hit.owner)
            if state.body is body:                      # (not sent back to the start by it)
                body.vx += vx
                body.vy += vy
                body.vz += vz
                body.on_ground = False

    def other_targets(self):
        """[(id, body)] of what bullets and blasts can hurt besides the players: the round's (an enemy's), when it
        has any. A body has x, y, z (the feet), height, radius and on_ground; an id is never a player's id. What
        strikes one is handed to the round's hurt_target(id, damage, attacker, push[, zone]), push (vx, vy, vz) being a
        blast's throw (None for a bullet), zone where a bullet struck its body (a map with hit zones), and it returns
        whether that killed it."""
        targets = getattr(self.round, "targets", None)
        return targets() if targets is not None else []

    def targets(self):
        """What a bullet or a swing can strike: (id, x, y, z of the feet, height[, radius]) of every player in the
        game, of the round's other targets (see projectiles.struck_player) and of the shootable items."""
        targets = [(pid, state.body.x, state.body.y, state.body.z, state.body.height)
                   for pid, state in self.players.items() if state.alive]
        return (targets + [(tid, body.x, body.y, body.z, body.height, body.radius) for tid, body in self.other_targets()]
                + self.item_targets())

    def item_targets(self):
        """(("item", index), x, y, z, height, radius) of each shootable item there (mapfile.Entity.shootable), as an
        upright body as tall as its picture and half as wide."""
        out = []
        for i, item in enumerate(self.items.items):
            e = item.entity
            if item.present and e.shootable:
                width = e.size * e.tiles_across / max(1, e.tiles_down)
                out.append((("item", i), e.x, e.y, item.z, e.size, max(0.05, min(0.5, width / 2))))
        return out

    def strike(self, hit):
        """A bullet or a melee swing struck something: play its effects and lights, and hurt whoever it struck. A thrown
        thing hurts a player it hits by its damage (and plays its hit sound), or goes off (see go_off)."""
        item = hit.target[1] if isinstance(hit.target, tuple) and hit.target[0] == "item" else None
        if hit.thrown is not None:
            if item is not None:
                hit = replace(hit, target=None)         # (a thrown thing only bounces off an item)
            if hit.went_off:
                self.go_off(hit)
                return
            self.sound(hit.thrown.hit_sound or "hit", (hit.x, hit.y, hit.z), REACH["hit"])
            if hit.damage <= 0:
                return
            if hit.target in self.players:
                if self.can_hurt(hit.owner, hit.target):
                    self.hurt(hit.target, hit.damage, hit.owner)
            else:
                self.round.hurt_target(hit.target, hit.damage, hit.owner, None)
            return
        if item is not None:                            # (an item is struck as a wall is, but tells its round)
            ammo = hit.ammo or AmmoType()
            hit = replace(hit, target=None, effects=ammo.world_hit_effects, lights=ammo.world_hit_lights, zone="")
        for effect in hit.effects:                      # sprays back the way the bullet came
            self.fx.append((effect, hit.x, hit.y, hit.z, -hit.dx, -hit.dy, -hit.dz))
        for light in hit.lights:
            self.flashes.append((light, hit.x, hit.y, hit.z))
        name, reach = hit_sound(hit.ammo, hit.target)
        self.sound(name, (hit.x, hit.y, hit.z), reach)
        zone = hit.zone if self.level.settings.hit_zones else ""     # (a map without hit zones: all the body)
        damage = hit.damage * hit.zone_mult if zone else hit.damage
        if hit.target in self.players:
            if self.can_hurt(hit.owner, hit.target):
                self.dealt_hit(hit.owner, zone, self.hurt(hit.target, damage, hit.owner))
        elif hit.target is not None:
            self.dealt_hit(hit.owner, zone, bool(self.round.hurt_target(hit.target, damage, hit.owner, None, zone)))
        elif item is not None:
            self.logic.strike_item(item, hit.damage, hit.owner, hit.gun, (hit.x, hit.y, hit.z))
        else:
            self.struck_world(hit)
        if hit.blast is not None:
            self.explode(hit)

    def struck_world(self, hit):
        """A bullet or a swing struck a wall, floor or ceiling at `hit`: every target with the cell it struck (on the
        floor it struck it on) is shot (logic.Logic.strike)."""
        if not self.level.targets:
            return
        cell = struck_cell(self.world, hit)
        if cell is not None:
            x, y, floor = cell
            for i in self.level.targets_struck(x, y, floor):
                self.logic.strike(self.level.targets[i].name, hit.damage, hit.owner, hit.gun, (hit.x, hit.y, hit.z),
                                  (x, y))

    def dealt_hit(self, owner, zone, killed):
        """Player `owner`'s shot struck someone, in `zone` ("" if none counts), and `killed` them: for their hit
        marker (take_dealt)."""
        if owner in self.players:
            self.dealt.setdefault(owner, []).append([zone, killed])

    def take_dealt(self):
        """{player id: [[zone, killed]] of the hits they dealt} since the last call (see dealt_hit)."""
        out, self.dealt = self.dealt, {}
        return out

    def take_fx(self):
        """The particle effects to play since the last call (a muzzle flash for each shot fired)."""
        out, self.fx = self.fx, []
        return out

    def take_hurts(self):
        """{player id: damage taken} since the last call (a hit that knocked them out counts too)."""
        out, self.hurts = self.hurts, {}
        return out

    def take_flashes(self):
        """The lights to flash since the last call (a muzzle flash for each shot fired)."""
        out, self.flashes = self.flashes, []
        return out

    def take_sounds(self):
        """The sounds to play since the last call, (name, x, y, z, reach, owner, predicted) (see sound())."""
        out, self.sounds = self.sounds, []
        return out

    def take_tracers(self):
        """The tracers of the raycast shots fired since the last call (see tracers.py)."""
        out, self.tracers = self.tracers, []
        return out

    def advance_world(self, dt):
        """The shared part of dt seconds: bullets fly (and hurt the players they strike), items come back,
        players pick up what they touch. Returns {player id: pickup messages}."""
        self.clock += dt
        for state in self.players.values():
            state.hit = max(0.0, state.hit - dt)
            state.kick = max(0.0, state.kick - dt)
            state.blind = max(0.0, state.blind - dt)
            self.regenerate(state, dt)
        for hit in self.projectiles.update(self.world, dt, self.targets()):
            self.strike(hit)
        for x, y, z, thrown in self.projectiles.bounces:
            self.sound(thrown.bounce_sound or "impact", (x, y, z), REACH["impact"] / 2)
        self.projectiles.bounces = []
        self.clouds = age_clouds(self.clouds, dt)
        for cloud in burning(self.clouds, dt):
            self.burn(cloud)
        self.items.advance(dt)
        self.logic.step()
        if self.round is not None:
            self.round.update(dt)
        if not self.logic.started and getattr(self.round, "phase", None) != "over":
            self.logic.started = True
            self.logic.fire("game_start")
        notes, self.notes = self.notes, {}
        said = {pid: notes.get(pid, []) + (self.items.touch(state.body, state.stats, state.inventory, who=pid)
                                           if state.alive else [])
                for pid, state in self.players.items()}
        picked, self.items.picked = self.items.picked, []
        for who, _entity in picked:
            if who in self.players:
                self.sound("pickup", eye(self.players[who].body), REACH["pickup"])
        hook = getattr(self.round, "picked", None)          # (zombies: a Next round item)
        for who, entity in picked:
            self.logic.picked(who, entity)                  # (pickups set off triggers and add to counters)
            if hook is not None:
                hook(who, entity)
        return said

    def burn(self, cloud):
        """A fire hurts everyone standing in it (players and the round's enemies) by BURN_TICK seconds of its damage,
        as hurt by whoever threw it."""
        damage = cloud.damage * BURN_TICK
        for pid, state in list(self.players.items()):
            if state.alive and in_fire(cloud, state.body) and self.can_hurt(cloud.owner, pid):
                self.hurt(pid, damage, cloud.owner)
        for tid, body in self.other_targets():
            if in_fire(cloud, body):
                self.round.hurt_target(tid, damage, cloud.owner, None)

    def regenerate(self, state, dt):
        """Give a player the map's regen_rate of health back for dt seconds, once regen_delay has passed since they
        were last hurt, up to their max health. Nobody out, or downed (at 0 health), gets any."""
        rate = self.level.settings.regen_rate
        if state.calm > 0.0:
            state.calm = max(0.0, state.calm - dt)
        elif rate > 0.0 and state.alive and 0.0 < state.stats.health < state.stats.max_health:
            state.stats.health = min(state.stats.max_health, state.stats.health + rate * dt)

    def tick(self, inputs, dt):
        """Advance everything dt seconds. `inputs` maps a player id to their Inputs (a player left out
        just stands still). Returns {player id: Events}."""
        events = {pid: Events(fired=self.move_player(pid, inputs.get(pid) or Inputs(), dt))
                  for pid in self.players}
        for pid, picked in self.advance_world(dt).items():
            events[pid].picked = picked
        for pid, damage in self.take_hurts().items():
            if pid in events:
                events[pid].hurt = damage
        for pid, hits in self.take_dealt().items():
            if pid in events:
                events[pid].hits = hits
        return events

    def sprites(self, viewer=None, hide=None, enemies=True):
        """Items, bullets, the bomb (or the hill's marker) and the players other than `viewer` (and `hide`: the one
        being watched, whose eyes the picture is seen from) as the renderer wants them. Without `enemies`, the round's
        enemies are left out: the renderer is handed them as arrays (enemy_arrays)."""
        looking = self.players[viewer].body.angle if viewer in self.players else None
        enemies = getattr(self.round, "enemy_sprites", None) if enemies else None
        return (self.items.sprites(looking) + self.projectiles.sprites() + cloud_sprites(self.clouds, self.clock)
                + self.player_sprites(viewer, hide)
                + self.held_sprites(viewer, hide)
                + (self.round.sprites(self.clock) if self.round is not None else [])
                + self.logic.sprites()
                + (enemies(self.character_tile, looking) if enemies is not None else []))

    def enemy_arrays(self, viewer=None):
        """The round's enemies as `viewer` sees them, as arrays for the renderer (zombies.enemy_arrays), or None when
        there are none."""
        enemies = getattr(self.round, "enemy_arrays", None)
        looking = self.players[viewer].body.angle if viewer in self.players else None
        return enemies(self.character_tile, looking) if enemies is not None else None

    def labels(self, viewer=None, hide=None, looking_from=None):
        """(x, y, z of the top of the head, name, team) of each player other than `viewer`, for their names; with
        `looking_from` (an eye's x, y, z), not of those hidden from it by smoke."""
        return [(s.body.x, s.body.y, s.body.z + s.body.height, shown_name(s.name, pid), s.team)
                for pid, s in self.players.items() if pid not in (viewer, hide) and s.alive
                and (looking_from is None or not smoke_between(self.clouds, looking_from, eye(s.body)))]

    def player_sprites(self, viewer=None, hide=None):
        if self.character_tile is None:
            return []
        looking = self.players[viewer].body.angle if viewer in self.players else None
        return [character_sprite(state.body, self.character_tile, pid, looking, state.hit)
                for pid, state in self.players.items() if pid not in (viewer, hide) and state.alive]

    def held_sprites(self, viewer=None, hide=None):
        """The guns in the hands of the players player_sprites draws (see held_sprite)."""
        if self.character_tile is None:
            return []
        looking = self.players[viewer].body.angle if viewer in self.players else None
        sprites = []
        for pid, state in self.players.items():
            if pid not in (viewer, hide) and state.alive:
                current = state.inventory.current()
                sprites += held_gun_sprites(state.body, current.gun if current is not None else None, looking,
                                            state.kick, current is not None and current.powered,
                                            held_glow(self.level, current), self.clock,
                                            current.powa_tint if current is not None else None)
        return sprites
