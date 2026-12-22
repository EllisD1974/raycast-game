"""Bullets in flight. No pygame: main.py draws them as sprites that face the player.

A projectile flies in a straight line, in small steps so it cannot skip through a thin wall, until
it runs out of range or is no longer in open space (inside a wall, a floor, a ceiling, glass or another
team's barrier).
A melee weapon sends no bullet: melee_strike works out at once what its swing strikes.
A bullet also stops in any player it passes through other than the one who fired it (a player is an
upright cylinder PLAYER_RADIUS wide and PLAYER_HEIGHT tall). Either way a hit removes the bullet and is
reported (position, the damage it carries, who fired it and who it struck) for the game to act on.
"""
import math
import random
from dataclasses import dataclass, replace

from constants import CROUCH_SPREAD, PLAYER_HEIGHT, PLAYER_RADIUS
from mapfile import AmmoType

MAX_STEP = 0.1                  # cells a bullet moves between collision checks
MUZZLE = 0.25                   # how far in front of the eye a bullet starts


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


def _clear_between(space, x0, y0, z0, x1, y1, z1):
    """Whether nothing solid stands on the straight line between the two points."""
    length = math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2)
    steps = max(1, math.ceil(length / (MAX_STEP / 2)))
    return all(space.point_open(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, z0 + (z1 - z0) * i / steps)
               for i in range(1, steps))


def travel(space, x, y, z, heading, distance, targets=(), owner=None):
    """Move a bullet at (x, y, z) `distance` cells along `heading` (a unit vector), in small steps so it cannot skip
    through a thin wall. Returns where it ends up and what it struck: ((x, y, z), None) if nothing, else (where it
    stopped, ((x, y, z) of the hit, the id of the target it struck or None for a wall, floor or ceiling)). A wall
    hit is reported at the last open point before it; a target at the point inside its body."""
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
        if not _clear_between(space, ex, ey, ez, sx, sy, near_z):
            continue
        best = (gap, pid, sx, sy, near_z)
    cp = math.cos(player.pitch)
    dx, dy, dz = math.cos(player.angle) * cp, math.sin(player.angle) * cp, math.sin(player.pitch)
    blast = blast_of(gun, ammo)
    damage = gun.damage * ammo.damage_mult
    if best is not None:
        _, pid, hx, hy, hz = best
        return Hit(hx, hy, hz, damage, owner, pid, ammo.player_hit_effects, ammo.player_hit_lights, dx, dy, dz, blast,
                   ammo)
    steps = max(1, math.ceil(gun.reach / (MAX_STEP / 2)))
    px, py, pz = ex, ey, ez
    for i in range(1, steps + 1):
        nx, ny, nz = ex + dx * gun.reach * i / steps, ey + dy * gun.reach * i / steps, ez + dz * gun.reach * i / steps
        if not space.point_open(nx, ny, nz):
            return Hit(px, py, pz, damage, owner, None, ammo.world_hit_effects, ammo.world_hit_lights, dx, dy, dz,
                       blast, ammo)
        px, py, pz = nx, ny, nz
    return None


def blast_of(gun, ammo):
    """The explosion a shot of `gun` with `ammo` makes (its AmmoType, with the blast damage times the gun's
    blast_mult: a mo-powa gun's is boosted), or None for ammo that does not explode."""
    if not ammo.explodes:
        return None
    return ammo if gun.blast_mult == 1.0 else replace(ammo, blast_damage=ammo.blast_damage * gun.blast_mult)


class Projectiles:
    def __init__(self, rng=None):
        self.bullets = []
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
            blast_of(gun, ammo), team, ammo))
        self.next_ident += 1

    def raycast(self, space, player, gun, ammo=None, targets=(), owner=None):
        """One pull of the trigger of a gun that fires raycast shots: no bullet flies, each one (every pellet of a
        multi shot) strikes at once the first thing on its line within the ammo's range. `space` is the world as the
        shooter's team sees it (its barriers let the shots through), `targets` as for update. Returns
        [(start, end, Hit or None)] for every shot: where it left the muzzle and where it ended (each x, y, z, for
        its tracer), and what it struck (None if it reached its range in open space)."""
        ammo = ammo or AmmoType()
        shots = []
        for _ in range(max(1, gun.pellets) if gun.shot == "multi" else 1):
            start, heading = self.aim(player, gun)
            end, struck = travel(space, *start, heading, ammo.range, targets, owner)
            hit = None
            if struck is not None:
                (hx, hy, hz), target = struck
                effects, lights = ((ammo.world_hit_effects, ammo.world_hit_lights) if target is None
                                   else (ammo.player_hit_effects, ammo.player_hit_lights))
                hit = Hit(hx, hy, hz, gun.damage * ammo.damage_mult, owner, target, effects, lights, *heading,
                          blast_of(gun, ammo), ammo)
            shots.append((start, end, hit))
        return shots

    def update(self, world, dt, targets=()):
        """Move every bullet dt seconds. Returns the Hit of each bullet that struck something. `targets` are
        what a bullet can strike: (id, x, y, z of the feet[, height[, radius]]), see struck_player."""
        hits, alive = [], []
        for b in self.bullets:
            space = world.for_team(b.team)          # (a barrier lets only its own team's bullets through)
            speed = math.sqrt(b.vx * b.vx + b.vy * b.vy + b.vz * b.vz)
            distance = min(speed * dt, b.range_left)
            heading = (b.vx / speed, b.vy / speed, b.vz / speed)
            (b.x, b.y, b.z), struck = travel(space, b.x, b.y, b.z, heading, distance, targets, b.owner)
            if struck is not None:
                (hx, hy, hz), target = struck
                effects, lights = (b.world_effects, b.world_lights) if target is None else (b.player_effects, b.player_lights)
                hits.append(Hit(hx, hy, hz, b.damage, b.owner, target, effects, lights, *heading, b.blast, b.ammo))
                continue
            b.range_left -= distance
            if b.range_left > 1e-9:
                alive.append(b)
        self.bullets = alive
        return hits

    def sprites(self):
        """(x, y, z, size, tile, spin, alpha, glow) of every bullet for the renderer (z is the bottom of the sprite)."""
        return [(b.x, b.y, b.z - b.size / 2, b.size, b.tile, 0.0, 1.0, 1.0 if b.light else 0.0) for b in self.bullets]
