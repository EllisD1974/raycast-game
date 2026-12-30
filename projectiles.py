"""Bullets in flight. No pygame: main.py draws them as sprites that face the player.

A projectile flies in a straight line, in small steps so it cannot skip through a thin wall, until
it runs out of range or is no longer in open space (inside a wall, a floor, a ceiling, glass or another
team's barrier).
A melee weapon sends no bullet: melee_strike works out at once what its swing strikes.
A thrown thing (a mapfile.Throwable: a grenade, a snowball) falls instead, and bounces off what it meets or goes off
there, as its on_player and on_world say; it rolls to a stop on the floor and goes off when its fuse runs out (see
fly_thrown). What it does going off is for the game to act on.
A bullet also stops in any player it passes through other than the one who fired it (a player is an
upright cylinder PLAYER_RADIUS wide and PLAYER_HEIGHT tall). Either way a hit removes the bullet and is
reported (position, the damage it carries, who fired it and who it struck) for the game to act on. A bullet's hit
on a body also says where on it it struck (hit_zone: head, body or legs), for maps that make that count.
"""
import math
import random
from dataclasses import dataclass, replace

import numpy as np
from numba import njit

from constants import CROUCH_SPREAD, HEAD_ZONE, LEGS_ZONE, PLAYER_HEIGHT, PLAYER_RADIUS
from mapfile import AmmoType, Throwable
from world import point_open

MAX_STEP = 0.1                  # cells a bullet moves between collision checks
MUZZLE = 0.25                   # how far in front of the eye a bullet starts
THROW_STEP = 0.05               # cells a thrown thing moves between collision checks
REST_SPEED = 1.0                # a thrown thing landing slower than this (cells a second) stops bouncing and rolls
LANDING_GRIP = 0.75             # share of its speed along the floor a thrown thing keeps landing
ROLL_DRAG = 2.5                 # how fast a rolling thing slows: its speed falls by e^-ROLL_DRAG a second
STILL = 0.1                     # a rolling thing slower than this (cells a second) lies still
BOUNCE_SOUND = 2.0              # a thrown thing bouncing faster than this (cells a second) is heard
MAX_FLIGHT = 20.0               # seconds a thrown thing with no fuse is in the world at most before it goes off


def muzzle_shift(gun, angle):
    """(dx, dy, dz) in the world that moves a bullet's starting point from the usual muzzle point to where the
    gun says bullets come from: its offset is x ahead along the aim `angle`, y to the right of that, z up."""
    c, s = math.cos(angle), math.sin(angle)
    return (c * gun.bullet_offset_x - s * gun.bullet_offset_y, s * gun.bullet_offset_x + c * gun.bullet_offset_y,
            gun.bullet_offset_z)


@dataclass
class Projectile:
    x: float
    y: float
    z: float                    # height of the center of the bullet
    vx: float
    vy: float
    vz: float
    tile: int
    size: float
    damage: float
    range_left: float           # cells it can still fly
    ident: int = 0              # tells bullets apart (for the trail that follows each)
    trail: str = ""             # name of the particle Effect that follows it
    light: str = ""             # name of the Light it carries
    trail_offset: tuple = None  # where its trail starts if the ammo type overrides the effect's offset, else None
    owner: int = None           # id of the player who fired it (it passes through them), None if nobody
    player_effects: tuple = ()  # names of the Effects played and Lights flashed where it strikes a player ...
    player_lights: tuple = ()
    world_effects: tuple = ()   # ... and where it strikes anything else
    world_lights: tuple = ()
    blast: AmmoType = None      # the ammo type it explodes as when it strikes something, None if it does not
    team: int = None            # the team of the player who fired it: that team's barriers let it through (None: none do)
    ammo: AmmoType = None       # the ammo type it is (its hit sounds)
    thrown: Throwable = None    # what it is when it was thrown (it falls and bounces: see fly_thrown), else None
    flown: float = 0.0          # thrown: seconds since it was thrown
    rolling: bool = False       # thrown: on the floor, rolling (it no longer falls)
    struck: tuple = ()          # thrown: the ids of the players it has hit (each is hurt by it once)
    head_mult: float = 1.0      # its damage is multiplied by these striking a head or legs (the gun's, see Hit.zone)
    legs_mult: float = 1.0
    gun: str = ""               # the name of the gun that fired it ("" for none)


class Targets:
    """What a bullet can strike (as struck_player takes them), put in an array once for all the bullets of a frame
    (travel's compiled flight looks at that): x, y, z of the feet, height and radius of each, in the same order."""

    def __init__(self, targets):
        self.items = list(targets)
        self.ids = [t[0] for t in self.items]
        self.bodies = np.zeros((len(self.items), 5), np.float64)
        self.of = {}                                # id -> where it is (where they are) in the list
        for i, (pid, tx, ty, tz, *size) in enumerate(self.items):
            self.bodies[i] = (tx, ty, tz, size[0] if size else PLAYER_HEIGHT,
                              size[1] if len(size) > 1 else PLAYER_RADIUS)
            self.of.setdefault(pid, []).append(i)

    def __iter__(self):
        return iter(self.items)

    def not_hit_by(self, owner):
        """True for each target a bullet of `owner` cannot strike (the owner's own body)."""
        skip = np.zeros(len(self.items), np.bool_)
        skip[self.of.get(owner, [])] = True
        return skip

    def zone(self, pid, z):
        """Where on the body of target `pid` height z is (hit_zone)."""
        _, _, tz, height, _ = self.bodies[self.of[pid][0]]
        return hit_zone(z, tz, height)


HIT_ZONES = ("", "head", "body", "legs")     # what Hit.zone can be ("": no zone counts)


def hit_zone(z, feet, height):
    """Where on a body whose feet are at height `feet` and `height` tall a hit at height z is: "head" from HEAD_ZONE of
    the way up, "legs" under LEGS_ZONE, else "body"."""
    share = (z - feet) / height if height > 0 else 0.5
    return "head" if share >= HEAD_ZONE else "legs" if share < LEGS_ZONE else "body"


def struck_player(targets, owner, x, y, z):
    """The id of the target (other than `owner`) whose body contains the point, or None. A target is (id, x, y, z of
    the feet[, height[, radius]]): PLAYER_HEIGHT tall unless it says (a crouching player is shorter, an enemy may be
    any size), PLAYER_RADIUS wide unless it says."""
    for pid, tx, ty, tz, *size in targets:
        height = size[0] if size else PLAYER_HEIGHT
        radius = size[1] if len(size) > 1 else PLAYER_RADIUS
        if pid != owner and tz <= z <= tz + height and (x - tx) ** 2 + (y - ty) ** 2 <= radius * radius:
            return pid
    return None


@dataclass
class Hit:
    x: float
    y: float
    z: float
    damage: float
    owner: int = None           # who fired the bullet
    target: int = None          # the player it struck, None if it hit a wall, floor or ceiling
    effects: tuple = ()         # the names of the Effects and Lights to play at the hit
    lights: tuple = ()
    dx: float = 0.0             # the way the bullet was heading (a unit vector)
    dy: float = 0.0
    dz: float = 0.0
    blast: AmmoType = None      # set when the bullet explodes (see explosions.py)
    ammo: AmmoType = None       # what struck (its hit sound), None for a plain bullet
    thrown: Throwable = None    # a thrown thing hitting a player or going off (see Game.strike), else None
    went_off: bool = False      # ... it went off (else it only hit `target` and bounced off them)
    zone: str = ""              # a bullet that struck a target: where on its body, "head", "body" or "legs" (hit_zone);
                                # "" for anything else (a melee swing, a thrown thing, a wall)
    zone_mult: float = 1.0      # what the gun multiplies its damage by for that zone (Gun.head_mult, legs_mult)
    gun: str = ""               # the name of the gun (or melee weapon) that fired it ("" for none: a thrown thing, a
                                # trigger's explosion)


def zone_mult(gun, zone):
    """What `gun`'s damage is multiplied by for a hit to `zone` (the body, or no zone: 1)."""
    return gun.head_mult if zone == "head" else gun.legs_mult if zone == "legs" else 1.0


def _clear_between(space, x0, y0, z0, x1, y1, z1):
    """Whether nothing solid stands on the straight line between the two points."""
    length = math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2)
    steps = max(1, math.ceil(length / (MAX_STEP / 2)))
    return all(space.point_open(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, z0 + (z1 - z0) * i / steps)
               for i in range(1, steps))


def rail_crossing(space, a, b):
    """The share of the way from point a to point b at which a railing bullets do not pass stands across it
    (rails.RailMap.crossing), or None."""
    rails = getattr(space, "rails", None)
    return rails.crossing(a, b) if rails is not None and rails.count else None


def travel(space, x, y, z, heading, distance, targets=(), owner=None):
    """Move a bullet at (x, y, z) `distance` cells along `heading` (a unit vector), in small steps so it cannot skip
    through a thin wall. Returns where it ends up and what it struck: ((x, y, z), None) if nothing, else (where it
    stopped, ((x, y, z) of the hit, the id of the target it struck or None for a wall, floor or ceiling)). A wall
    hit is reported at the last open point before it; a target at the point inside its body. A railing bullets do
    not pass (rails.py) is struck as a wall is, just in front of it."""
    end, struck = _travel_open(space, x, y, z, heading, distance, targets, owner)
    stop = struck[0] if struck is not None else end
    t = rail_crossing(space, (x, y, z), stop)
    if t is None:
        return end, struck
    hx, hy, hz = heading
    back = max(0.0, t * math.dist((x, y, z), stop) - RAIL_GAP)
    at = (x + hx * back, y + hy * back, z + hz * back)
    return at, (at, None)


RAIL_GAP = 0.02                                 # how far in front of a railing a bullet striking it stops


def _travel_open(space, x, y, z, heading, distance, targets=(), owner=None):
    """travel, through everything but railings."""
    arrays = space.open_arrays() if hasattr(space, "open_arrays") else None
    if arrays is not None:
        targets = targets if isinstance(targets, Targets) else Targets(targets)
        hx, hy, hz = heading
        what, x, y, z, i = _travel(float(x), float(y), float(z), float(hx), float(hy), float(hz), float(distance),
                                   targets.bodies, targets.not_hit_by(owner), MAX_STEP, *arrays)
        if what == FLEW:
            return (x, y, z), None
        return (x, y, z), ((x, y, z), None if what == WALL else targets.ids[i])
    steps = max(1, math.ceil(distance / MAX_STEP))
    move = distance / steps
    hx, hy, hz = heading
    for _ in range(steps):
        nx, ny, nz = x + hx * move, y + hy * move, z + hz * move
        if not space.point_open(nx, ny, nz):
            return (x, y, z), ((x, y, z), None)
        target = struck_player(targets, owner, nx, ny, nz)
        if target is not None:
            return (nx, ny, nz), ((nx, ny, nz), target)
        x, y, z = nx, ny, nz
    return (x, y, z), None


FLEW, WALL, BODY = 0, 1, 2       # what _travel says a bullet did


@njit(cache=True)
def _travel(x, y, z, hx, hy, hz, distance, bodies, skip, max_step, floor_plane, ceil_plane, span_on, wall_on, barrier,
            pane_tex, pane_top, pane_floor, pane_open, team):
    """travel, compiled: the same steps and the same tests (point_open, then struck_player's). Returns (FLEW, WALL or
    BODY, x, y, z where it is, the index in `bodies` of the one it struck). Only the bodies the line can come near
    are looked at on each step."""
    steps = max(1, int(math.ceil(distance / max_step)))
    move = distance / steps
    ex, ey, ez = x + hx * distance, y + hy * distance, z + hz * distance
    low, high = min(z, ez), max(z, ez)
    near = np.empty(bodies.shape[0], np.int64)          # the bodies the line passes within reach of, in order
    count = 0
    sx, sy = ex - x, ey - y
    length2 = sx * sx + sy * sy
    for i in range(bodies.shape[0]):
        if skip[i]:
            continue
        tx, ty, tz, height, radius = bodies[i, 0], bodies[i, 1], bodies[i, 2], bodies[i, 3], bodies[i, 4]
        if high < tz - 1e-6 or low > tz + height + 1e-6:
            continue
        f = 0.0 if length2 <= 0.0 else max(0.0, min(1.0, ((tx - x) * sx + (ty - y) * sy) / length2))
        cx, cy = x + sx * f - tx, y + sy * f - ty
        if cx * cx + cy * cy > (radius + 1e-6) * (radius + 1e-6):
            continue
        near[count] = i
        count += 1
    for _ in range(steps):
        nx, ny, nz = x + hx * move, y + hy * move, z + hz * move
        if not point_open(nx, ny, nz, floor_plane, ceil_plane, span_on, wall_on, barrier, pane_tex, pane_top,
                          pane_floor, pane_open, team):
            return WALL, x, y, z, -1
        for k in range(count):
            i = near[k]
            tx, ty, tz, height, radius = bodies[i, 0], bodies[i, 1], bodies[i, 2], bodies[i, 3], bodies[i, 4]
            if tz <= nz <= tz + height and (nx - tx) ** 2 + (ny - ty) ** 2 <= radius * radius:
                return BODY, nx, ny, nz, i
        x, y, z = nx, ny, nz
    return FLEW, x, y, z, -1


def melee_strike(space, player, gun, ammo=None, targets=(), owner=None):
    """What one swing of the melee weapon `gun` by `player` strikes, as a Hit, or None if it strikes nothing.
    It strikes the nearest target (see struck_player) whose body comes within the gun's reach of the eye and
    within its arc of where the player is looking (left and right; up and down it reaches the whole body), with
    no wall in between. Failing that, a wall, floor or ceiling straight ahead within reach. `ammo` gives the
    hit's damage multiplier, effects, lights and explosion (None: plain, none)."""
    ammo = ammo or AmmoType()
    ex, ey, ez = player.x, player.y, player.eye_z
    best = None
    for pid, tx, ty, tz, *size in targets:
        if pid == owner:
            continue
        height = size[0] if size else PLAYER_HEIGHT
        radius = size[1] if len(size) > 1 else PLAYER_RADIUS
        across = math.hypot(tx - ex, ty - ey)
        near_z = max(tz, min(tz + height, ez))
        gap = math.hypot(max(0.0, across - radius), near_z - ez)
        if gap > gun.reach or (best is not None and gap >= best[0]):
            continue
        if across > radius:                                 # (standing inside it: always struck)
            off = abs((math.atan2(ty - ey, tx - ex) - player.angle + math.pi) % (2 * math.pi) - math.pi)
            if off - math.asin(radius / across) > math.radians(gun.arc) / 2:
                continue
            sx, sy = tx - (tx - ex) / across * radius, ty - (ty - ey) / across * radius     # its near side
        else:
            sx, sy = ex, ey
        if not _clear_between(space, ex, ey, ez, sx, sy, near_z) or rail_crossing(space, (ex, ey, ez),
                                                                                  (sx, sy, near_z)) is not None:
            continue
        best = (gap, pid, sx, sy, near_z)
    cp = math.cos(player.pitch)
    dx, dy, dz = math.cos(player.angle) * cp, math.sin(player.angle) * cp, math.sin(player.pitch)
    blast = blast_of(gun, ammo)
    damage = gun.damage * ammo.damage_mult
    if best is not None:
        _, pid, hx, hy, hz = best
        return Hit(hx, hy, hz, damage, owner, pid, ammo.player_hit_effects, ammo.player_hit_lights, dx, dy, dz, blast,
                   ammo, gun=gun.name)
    steps = max(1, math.ceil(gun.reach / (MAX_STEP / 2)))
    px, py, pz = ex, ey, ez
    railing = rail_crossing(space, (ex, ey, ez), (ex + dx * gun.reach, ey + dy * gun.reach, ez + dz * gun.reach))
    for i in range(1, steps + 1):
        nx, ny, nz = ex + dx * gun.reach * i / steps, ey + dy * gun.reach * i / steps, ez + dz * gun.reach * i / steps
        if not space.point_open(nx, ny, nz) or (railing is not None and i / steps >= railing):
            return Hit(px, py, pz, damage, owner, None, ammo.world_hit_effects, ammo.world_hit_lights, dx, dy, dz,
                       blast, ammo, gun=gun.name)
        px, py, pz = nx, ny, nz
    return None


def fly_thrown(space, b, dt, targets=(), bounces=None):
    """Move a thrown thing `b` (a Projectile with `thrown` set) dt seconds: it falls, and bounces off whatever it meets
    (keeping its bounce share of the speed into it; landing it also loses some along the floor) or goes off there, as
    its Throwable says, and rolls once it lands too slowly to bounce again. Its bottom (b.z less half its size) is what
    meets things. It goes off when its fuse runs out, or with no fuse once it lies still. Returns (went off, [(id, x,
    y, z)] of the players it hit for the first time). The bounces off walls and floors fast enough to hear are added
    to `bounces` as (x, y, z, Throwable)."""
    t = b.thrown
    b.flown += dt
    half = b.size / 2
    gravity, bounce = t.gravity, t.bounce
    x, y, z = b.x, b.y, b.z - half
    if b.rolling:
        if space.point_open(x, y, z - THROW_STEP):
            b.rolling = False                       # (the floor went: off a ledge, or a door opened under it)
        else:
            drag = math.exp(-ROLL_DRAG * dt)
            b.vx, b.vy, b.vz = b.vx * drag, b.vy * drag, 0.0
    speed = math.sqrt(b.vx * b.vx + b.vy * b.vy + b.vz * b.vz) + (0.0 if b.rolling else gravity * dt)
    steps = max(1, math.ceil(speed * dt / THROW_STEP))
    h = dt / steps
    hits, went_off = [], False
    for _ in range(steps):
        if not b.rolling:
            b.vz -= gravity * h
        nx, ny, nz = x + b.vx * h, y + b.vy * h, z + b.vz * h
        target = struck_player(targets, b.owner, nx, ny, nz + half)
        if target is not None:
            if target not in b.struck:
                b.struck += (target,)
                hits.append((target, nx, ny, nz + half))
            if t.on_player == "explode":
                x, y, z, went_off = nx, ny, nz, True
                break
            b.vx, b.vy = -b.vx * bounce, -b.vy * bounce     # (off a player: back the way it came)
            continue
        if space.point_open(nx, ny, nz):
            x, y, z = nx, ny, nz
            continue
        if t.on_world == "explode":
            went_off = True
            break
        into = math.sqrt(b.vx * b.vx + b.vy * b.vy + b.vz * b.vz)
        if not space.point_open(nx, y, z):
            b.vx, nx = -b.vx * bounce, x
        if not space.point_open(nx, ny, z):
            b.vy, ny = -b.vy * bounce, y
        if not space.point_open(nx, ny, nz):
            if b.vz < 0.0:                          # landing
                b.vx, b.vy = b.vx * LANDING_GRIP, b.vy * LANDING_GRIP
                if -b.vz * bounce < REST_SPEED:
                    b.vz, b.rolling = 0.0, True
                    z = settle(space, nx, ny, z)
                else:
                    b.vz = -b.vz * bounce
            else:
                b.vz = -b.vz * bounce
            nz = z
        if space.point_open(nx, ny, nz):
            x, y, z = nx, ny, nz
        else:                                       # (a corner: back out the way it came)
            b.vx, b.vy, b.vz = -b.vx * bounce, -b.vy * bounce, -b.vz * bounce
        if bounces is not None and into >= BOUNCE_SOUND:
            bounces.append((x, y, z, t))
    b.x, b.y, b.z = x, y, z + half
    if t.fuse > 0.0:
        went_off = went_off or b.flown >= t.fuse
    else:
        still = b.rolling and math.hypot(b.vx, b.vy) < STILL
        went_off = went_off or still or b.flown >= MAX_FLIGHT
    return went_off, hits


def settle(space, x, y, z):
    """The lowest open height at (x, y) a little below z (which is open): where a thing resting on the floor is."""
    low, high = z - THROW_STEP, z
    if space.point_open(x, y, low):
        return low
    for _ in range(8):
        mid = (low + high) / 2
        if space.point_open(x, y, mid):
            high = mid
        else:
            low = mid
    return high


def blast_of(gun, ammo):
    """The explosion a shot of `gun` with `ammo` makes (its AmmoType, with the blast damage times the gun's
    blast_mult: a mo-powa gun's is boosted), or None for ammo that does not explode."""
    if not ammo.explodes:
        return None
    return ammo if gun.blast_mult == 1.0 else replace(ammo, blast_damage=ammo.blast_damage * gun.blast_mult)


class Projectiles:
    def __init__(self, rng=None):
        self.bullets = []
        self.bounces = []           # (x, y, z, Throwable) of thrown things' bounces loud enough to hear, until taken
        self.next_ident = 1
        self.rng = rng or random.Random()

    def fire(self, player, gun, ammo=None, owner=None, team=None):
        """One pull of the trigger: shoot `gun` from the player's eye, along where they are looking (a
        little off if it has spread). `ammo` is the AmmoType it fires (what the bullet looks like and
        how it flies); None is a plain default bullet. A multi shot sends all its pellets, each aimed on
        its own. `owner` is the id of the player firing, `team` their team (its barriers let the bullets through)."""
        ammo = ammo or AmmoType()
        for _ in range(max(1, gun.pellets) if gun.shot == "multi" else 1):
            self.fire_one(player, gun, ammo, owner, team)

    def aim(self, player, gun):
        """Where one bullet of `gun` fired by `player` starts and the way it heads (a unit vector): from the muzzle,
        along where they are looking, a little off at random if the gun has spread (less crouched and standing)."""
        yaw, pitch = player.angle, player.pitch
        if gun.spread > 0.0:
            steady = getattr(player, "crouched", False) and getattr(player, "on_ground", False)
            spread = math.radians(gun.spread) * (CROUCH_SPREAD if steady else 1.0)     # (crouched: steadier)
            yaw += self.rng.uniform(-spread, spread)
            pitch += self.rng.uniform(-spread, spread)
        cp = math.cos(pitch)
        dx, dy, dz = math.cos(yaw) * cp, math.sin(yaw) * cp, math.sin(pitch)
        sx, sy, sz = muzzle_shift(gun, player.angle)
        return ((player.x + dx * MUZZLE + sx, player.y + dy * MUZZLE + sy, player.eye_z - 0.03 + dz * MUZZLE + sz),
                (dx, dy, dz))

    def fire_one(self, player, gun, ammo, owner=None, team=None):
        (x, y, z), (dx, dy, dz) = self.aim(player, gun)
        self.bullets.append(Projectile(
            x, y, z, dx * ammo.speed, dy * ammo.speed, dz * ammo.speed,
            ammo.tile, ammo.size, gun.damage * ammo.damage_mult, ammo.range, self.next_ident, ammo.trail, ammo.light,
            (ammo.trail_offset_x, ammo.trail_offset_y, ammo.trail_offset_z) if ammo.trail_override else None, owner,
            ammo.player_hit_effects, ammo.player_hit_lights, ammo.world_hit_effects, ammo.world_hit_lights,
            blast_of(gun, ammo), team, ammo, head_mult=gun.head_mult, legs_mult=gun.legs_mult, gun=gun.name))
        self.next_ident += 1

    def throw(self, player, thrown, owner=None, team=None):
        """Throw one of `thrown` (a mapfile.Throwable) from the player's eye (always in the open), along where they
        are looking tipped up by its throw_lift, at its speed. `owner` is the id of the thrower (it never hits them),
        `team` their team (its barriers let it through)."""
        pitch = max(-math.pi / 2, min(math.pi / 2, player.pitch + math.radians(thrown.throw_lift)))
        cp, speed = math.cos(pitch), thrown.speed
        dx, dy, dz = math.cos(player.angle) * cp, math.sin(player.angle) * cp, math.sin(pitch)
        self.bullets.append(Projectile(
            player.x, player.y, player.eye_z - 0.03, dx * speed, dy * speed, dz * speed, thrown.tile, thrown.size,
            thrown.damage, 0.0, self.next_ident, thrown.trail, thrown.light, None, owner,
            blast=None, team=team, thrown=thrown))
        self.next_ident += 1

    def raycast(self, space, player, gun, ammo=None, targets=(), owner=None):
        """One pull of the trigger of a gun that fires raycast shots: no bullet flies, each one (every pellet of a
        multi shot) strikes at once the first thing on its line within the ammo's range. `space` is the world as the
        shooter's team sees it (its barriers let the shots through), `targets` as for update. Returns
        [(start, end, Hit or None)] for every shot: where it left the muzzle and where it ended (each x, y, z, for
        its tracer), and what it struck (None if it reached its range in open space)."""
        ammo = ammo or AmmoType()
        shots = []
        targets = Targets(targets)                  # (once for every pellet)
        for _ in range(max(1, gun.pellets) if gun.shot == "multi" else 1):
            start, heading = self.aim(player, gun)
            end, struck = travel(space, *start, heading, ammo.range, targets, owner)
            hit = None
            if struck is not None:
                (hx, hy, hz), target = struck
                effects, lights = ((ammo.world_hit_effects, ammo.world_hit_lights) if target is None
                                   else (ammo.player_hit_effects, ammo.player_hit_lights))
                zone = "" if target is None else targets.zone(target, hz)
                hit = Hit(hx, hy, hz, gun.damage * ammo.damage_mult, owner, target, effects, lights, *heading,
                          blast_of(gun, ammo), ammo, zone=zone, zone_mult=zone_mult(gun, zone), gun=gun.name)
            shots.append((start, end, hit))
        return shots

    def update(self, world, dt, targets=()):
        """Move every bullet and thrown thing dt seconds. Returns the Hit of each bullet that struck something, and of
        each thrown thing that hit a player or went off (Hit.thrown). `targets` are what a bullet can strike: (id, x,
        y, z of the feet[, height[, radius]]), see struck_player."""
        hits, alive = [], []
        packed = Targets(targets) if any(b.thrown is None for b in self.bullets) else None   # (once for all of them)
        for b in self.bullets:
            space = world.for_team(b.team)          # (a barrier lets only its own team's bullets through)
            if b.thrown is not None:
                t = b.thrown
                went_off, struck = fly_thrown(space, b, dt, targets, self.bounces)
                for target, hx, hy, hz in struck:
                    hits.append(Hit(hx, hy, hz, t.damage, b.owner, target, thrown=t))
                if went_off:
                    hits.append(Hit(b.x, b.y, b.z - b.size / 2, 0.0, b.owner, None, (), (), 0.0, 0.0, -1.0,
                                    t if t.explodes else None, None, t, True))
                if not went_off:
                    alive.append(b)
                continue
            speed = math.sqrt(b.vx * b.vx + b.vy * b.vy + b.vz * b.vz)
            distance = min(speed * dt, b.range_left)
            heading = (b.vx / speed, b.vy / speed, b.vz / speed)
            (b.x, b.y, b.z), struck = travel(space, b.x, b.y, b.z, heading, distance, packed, b.owner)
            if struck is not None:
                (hx, hy, hz), target = struck
                effects, lights = (b.world_effects, b.world_lights) if target is None else (b.player_effects, b.player_lights)
                zone = "" if target is None else packed.zone(target, hz)
                mult = b.head_mult if zone == "head" else b.legs_mult if zone == "legs" else 1.0
                hits.append(Hit(hx, hy, hz, b.damage, b.owner, target, effects, lights, *heading, b.blast, b.ammo,
                                zone=zone, zone_mult=mult, gun=b.gun))
                continue
            b.range_left -= distance
            if b.range_left > 1e-9:
                alive.append(b)
        self.bullets = alive
        return hits

    def sprites(self):
        """(x, y, z, size, tile, spin, alpha, glow) of every bullet for the renderer (z is the bottom of the sprite)."""
        return [(b.x, b.y, b.z - b.size / 2, b.size, b.tile, 0.0, 1.0, 1.0 if b.light else 0.0) for b in self.bullets]
