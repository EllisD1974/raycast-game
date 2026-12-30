"""Particles: the little sprites of smoke, sparks and flashes that an Effect (mapfile.py) sends out.

No pygame, and nothing here changes the game: every player works the particles out on their own
machine, and only the picture depends on them. A ParticleSystem is fed three kinds of emitter:

    play(name, x, y, z, direction)    once: a burst, or a stream for its duration (a muzzle flash)
    attach(key, name, x, y, z, ...)   every frame while the thing is there: a stream leaves a trail along
                                      the path the point took, a burst repeats at the effect's interval
    Both take an optional `offset` (x, y, z) that replaces the effect's own start offset: whatever uses an effect
    (a gun, an ammo type, an item) can say where it starts. It is along the heading of the direction the effect is
    played in (x ahead, y to the right), or the map's axes where there is none (an item).
    keep(keys)                        after a frame's attach calls: forget attached emitters not in `keys`

then update(dt) moves everything on and sprites() gives what the renderer draws, as
(x, y, z, size, tile, spin, alpha, glow[, color]) with z the bottom of the sprite (glow is 1 for particles that
carry a light: they are drawn at full brightness). `color` is only there for an effect with a hue or tint: the 9
numbers of a 3 x 3 matrix (rows of red, green, blue) its picture's colors are put through.
"""
import math
import random
from dataclasses import dataclass

import numpy as np
from numba import njit

from mapfile import MAX_DAMAGE_STACK
from world import NO_TEAM, point_open

MAX_PARTICLES = 600             # the most alive at once; new ones are dropped beyond it
ONE_SHOT_STREAM = 0.15          # seconds a stream played once runs when its effect gives no duration
EMIT_RANGE = 24.0               # emitters further than this from the viewer are not worked out
UP = (0.0, 0.0, 1.0)
IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def effect_color(effect):
    """The color matrix an effect's particles are drawn through (IDENTITY for the original colors)."""
    if effect.color == "hue":
        return color_matrix(effect.hue)
    if effect.color == "rgb":
        return color_matrix(0.0, effect.tint_r, effect.tint_g, effect.tint_b)
    return IDENTITY


def color_matrix(hue, r=255, g=255, b=255):
    """The 3 x 3 matrix (9 numbers, row by row) that turns a color's hue by `hue` degrees (keeping how bright it
    looks) and then multiplies it by the tint (r, g, b out of 255)."""
    c, s = math.cos(math.radians(hue)), math.sin(math.radians(hue))
    turn = ((0.213 + c * 0.787 - s * 0.213, 0.715 - c * 0.715 - s * 0.715, 0.072 - c * 0.072 + s * 0.928),
            (0.213 - c * 0.213 + s * 0.143, 0.715 + c * 0.285 + s * 0.140, 0.072 - c * 0.072 - s * 0.283),
            (0.213 - c * 0.213 - s * 0.787, 0.715 - c * 0.715 + s * 0.715, 0.072 + c * 0.928 + s * 0.072))
    matrix = tuple(value * tint / 255.0 for row, tint in zip(turn, (r, g, b)) for value in row)
    return IDENTITY if all(abs(a - b) < 1e-9 for a, b in zip(matrix, IDENTITY)) else matrix


@dataclass
class Particle:
    """One particle as ParticleSystem.particles shows it (a copy: changing it changes nothing)."""
    effect: object
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    life: float
    age: float = 0.0


@dataclass
class Sprites:
    """Many camera-facing sprites as arrays, one entry each (see Renderer.draw): what ParticleSystem.sprite_arrays
    hands the renderer instead of a tuple per particle. z is the bottom of each, colors are [n, 3, 4] (color_rows)."""
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    size: np.ndarray
    tile: np.ndarray
    alpha: np.ndarray
    glow: np.ndarray
    colors: np.ndarray


class ParticleSystem:
    """The particles are kept in arrays, one entry each, in the order they were sent out (the first `n` entries are
    the live ones), and moved by a compiled step: a fire or a smoke of hundreds costs next to nothing to run."""

    def __init__(self, effects=(), world=None, rng=None):
        """`effects` is the level's list of Effect; `world` (optional) lets particles stop at walls."""
        self.effects = {e.name: e for e in effects}
        self.world = world
        self.rng = rng or random.Random()
        self.n = 0
        self.pos = np.zeros((MAX_PARTICLES, 3), np.float64)        # x, y, z
        self.before = np.zeros((MAX_PARTICLES, 3), np.float64)     # x, y, z before the last update (sprite_arrays)
        self.vel = np.zeros((MAX_PARTICLES, 3), np.float64)        # vx, vy, vz
        self.life = np.zeros(MAX_PARTICLES, np.float64)
        self.age = np.zeros(MAX_PARTICLES, np.float64)
        self.kind = np.zeros(MAX_PARTICLES, np.int64)              # index of its Effect in self.kinds
        self.kinds = []                 # the Effects the particles came from (forgotten when none are left)
        self.kind_of = {}               # id(effect) -> its index in self.kinds
        self.streams = []               # one-shot streams still running: [effect, x, y, z, direction, time left, owed]
        self.attached = {}              # key -> state of an emitter that stays attached

    @property
    def particles(self):
        """Every live particle, oldest first, as Particle copies (for looking at; the arrays are what is drawn)."""
        n = self.n
        return [Particle(self.kinds[k], *pos, *vel, life, age) for pos, vel, life, age, k in
                zip(self.pos[:n].tolist(), self.vel[:n].tolist(), self.life[:n].tolist(), self.age[:n].tolist(),
                    self.kind[:n].tolist(), strict=True)]

    def count(self):
        return self.n

    # ------------------------------------------------------------------ emitting

    def play(self, name, x, y, z, direction=UP, offset=None):
        """Play an effect once at a point: a burst now, or a stream for its duration."""
        effect = self.effects.get(name)
        if effect is None:
            return
        if effect.kind == "burst":
            self._emit(effect, effect.count, x, y, z, direction, offset)
        else:
            self.streams.append([effect, x, y, z, direction, effect.duration or ONE_SHOT_STREAM, 0.0, offset])

    def attach(self, key, name, x, y, z, direction=UP, dt=0.0, offset=None):
        """An emitter that follows a point, called every frame while it exists. A stream sends out its rate
        a second along the path the point traveled since the last call; a burst plays when first attached
        and again every `interval` seconds (never again if that is 0)."""
        effect = self.effects.get(name)
        if effect is None:
            self.attached.pop(key, None)
            return
        state = self.attached.get(key)
        if state is None or state["name"] != name:
            state = self.attached[key] = {"name": name, "last": (x, y, z), "owed": 0.0, "wait": 0.0}
            if effect.kind == "burst":
                self._emit(effect, effect.count, x, y, z, direction, offset)
            state["wait"] = effect.interval
            return
        if effect.kind == "stream":
            state["owed"] += effect.rate * dt
            n = int(state["owed"])
            state["owed"] -= n
            lx, ly, lz = state["last"]
            for i in range(n):                              # spread along the path, so a fast mover leaves no gaps
                f = (i + 1) / n
                self._emit(effect, 1, lx + (x - lx) * f, ly + (y - ly) * f, lz + (z - lz) * f, direction, offset)
        elif effect.interval > 0:
            state["wait"] -= dt
            if state["wait"] <= 0:
                state["wait"] += effect.interval
                self._emit(effect, effect.count, x, y, z, direction, offset)
        state["last"] = (x, y, z)

    def keep(self, keys):
        """Forget the attached emitters whose key is not in `keys` (their thing is gone), and get ready for
        the next frame's attach calls."""
        keys = set(keys)
        for key in [k for k in self.attached if k not in keys]:
            del self.attached[key]

    def _emit(self, effect, n, x, y, z, direction, offset=None):
        (ox, oy, oz), direction = placement(effect, direction, offset)
        x, y, z = x + ox, y + oy, z + oz
        kind = self.kind_of.get(id(effect))
        if kind is None:
            kind = self.kind_of[id(effect)] = len(self.kinds)
            self.kinds.append(effect)
        for _ in range(n):
            if self.n >= MAX_PARTICLES:
                return
            rng = self.rng
            dx, dy, dz = cone(direction, math.radians(effect.spread), rng)
            speed = effect.speed * (1.0 + effect.speed_var * rng.uniform(-1.0, 1.0))
            life = max(0.02, effect.life * (1.0 + effect.life_var * rng.uniform(-1.0, 1.0)))
            px, py, pz = x, y, z
            if effect.radius > 0:
                ox, oy, oz = cone(UP, math.pi, rng)
                reach = effect.radius * rng.random() ** (1 / 3)
                px, py, pz = x + ox * reach, y + oy * reach, z + oz * reach
            i = self.n
            self.pos[i] = self.before[i] = px, py, pz
            self.vel[i] = dx * speed, dy * speed, dz * speed
            self.life[i], self.age[i], self.kind[i] = life, 0.0, kind
            self.n = i + 1

    # ------------------------------------------------------------------ moving

    def update(self, dt):
        """Move every particle on by dt seconds, drop the dead ones and run the one-shot streams."""
        for stream in self.streams:
            effect, x, y, z, direction, left, owed, offset = stream
            step = min(dt, left)
            owed += effect.rate * step
            n = int(owed)
            stream[5], stream[6] = left - step, owed - n
            self._emit(effect, n, x, y, z, direction, offset)
        self.streams = [s for s in self.streams if s[5] > 0]
        if self.n == 0:
            self.kinds, self.kind_of = [], {}           # (none are left from them: start the list again)
            return
        gravity = np.array([e.gravity for e in self.kinds], np.float64)
        drag = np.array([e.drag for e in self.kinds], np.float64)
        world = self.world
        collide = np.array([bool(e.collide) and world is not None for e in self.kinds], np.bool_)
        if world is None:
            world = _NO_WORLD
        arrays = world.open_arrays() if hasattr(world, "open_arrays") else None
        if arrays is None:                              # (a stand-in with only point_open, as the editor's)
            self._step_slowly(gravity, drag, collide, dt)
            return
        self.n = _step(self.n, self.pos, self.before, self.vel, self.life, self.age, self.kind, gravity, drag, collide,
                       float(dt), *arrays)

    def _step_slowly(self, gravity, drag, collide, dt):
        """_step for a world that is only something with a point_open (x, y, z)."""
        kept = 0
        for i in range(self.n):
            age = self.age[i] + dt
            if age >= self.life[i]:
                continue
            k = self.kind[i]
            vx, vy, vz = self.vel[i, 0], self.vel[i, 1], self.vel[i, 2] - gravity[k] * dt
            if drag[k] > 0:
                slow = max(0.0, 1.0 - drag[k] * dt)
                vx, vy, vz = vx * slow, vy * slow, vz * slow
            nx, ny, nz = self.pos[i, 0] + vx * dt, self.pos[i, 1] + vy * dt, self.pos[i, 2] + vz * dt
            if collide[k] and not self.world.point_open(nx, ny, nz):
                continue
            self.before[kept] = self.pos[i]
            self.pos[kept], self.vel[kept] = (nx, ny, nz), (vx, vy, vz)
            self.life[kept], self.age[kept], self.kind[kept] = self.life[i], age, k
            kept += 1
        self.n = kept

    # ------------------------------------------------------------------ drawing

    def _looks(self):
        """(size, alpha) of each live particle now, from how far through its life it is."""
        n = self.n
        table = np.array([(e.size_start, e.size_end, e.alpha_start, e.alpha_end) for e in self.kinds],
                         np.float64).reshape(-1, 4)[self.kind[:n]]
        t = self.age[:n] / self.life[:n]
        size = table[:, 0] + (table[:, 1] - table[:, 0]) * t
        alpha = table[:, 2] + (table[:, 3] - table[:, 2]) * t
        return size, alpha

    def sprite_arrays(self, blend=1.0):
        """What sprites() gives, as Sprites arrays for the renderer, or None when nothing is to be drawn. With `blend`
        under 1 each is that far from where it was before the last update to where it is (the picture between two
        game steps)."""
        n = self.n
        if n == 0:
            return None
        size, alpha = self._looks()
        shown = (size > 0.0) & (alpha > 0.0)
        if not shown.any():
            return None
        kind = self.kind[:n][shown]
        tiles = np.array([e.tile for e in self.kinds], np.int64)[kind]
        glow = np.array([1.0 if e.light else 0.0 for e in self.kinds], np.float64)[kind]
        colors = np.array([color_rows(effect_color(e)) for e in self.kinds], np.float64).reshape(-1, 3, 4)[kind]
        pos, size = self.pos[:n][shown], size[shown]
        if blend < 1.0:
            before = self.before[:n][shown]
            pos = before + (pos - before) * blend
        return Sprites(pos[:, 0], pos[:, 1], pos[:, 2] - size / 2, size, tiles, alpha[shown], glow, colors)

    def sprites(self):
        """(x, y, z, size, tile, spin, alpha, glow[, color]) of every particle, for the renderer."""
        n = self.n
        if n == 0:
            return []
        size, alpha = self._looks()
        out = []
        for (x, y, z), s, a, k in zip(self.pos[:n].tolist(), size.tolist(), alpha.tolist(), self.kind[:n].tolist(),
                                      strict=True):
            if s <= 0.0 or a <= 0.0:
                continue
            e = self.kinds[k]
            sprite = (x, y, z - s / 2, s, e.tile, 0.0, a, 1.0 if e.light else 0.0)
            color = effect_color(e)
            out.append(sprite + (color,) if color != IDENTITY else sprite)
        return out

    def light_arrays(self):
        """(positions [n, 3], index into names of each one's light, strength [n], names) of the particles giving off
        a light now (see light_sources), or None when none do."""
        n = self.n
        lit = [i for i, e in enumerate(self.kinds) if e.light]
        if n == 0 or not lit:
            return None
        kind = self.kind[:n]
        _size, strength = self._looks()
        on = np.isin(kind, lit) & (strength > 0.0)
        if not on.any():
            return None
        names = [e.light for e in self.kinds]
        return self.pos[:n][on], kind[on], strength[on], names

    def light_sources(self):
        """(x, y, z, light name, strength) of every particle whose effect gives off a light; the light fades
        as the particle does."""
        n = self.n
        lit = [i for i, e in enumerate(self.kinds) if e.light]
        if n == 0 or not lit:
            return []
        kind = self.kind[:n]
        _size, strength = self._looks()
        on = np.isin(kind, lit) & (strength > 0.0)
        names = [e.light for e in self.kinds]
        return [(x, y, z, names[k], a) for (x, y, z), k, a in
                zip(self.pos[:n][on].tolist(), kind[on].tolist(), strength[on].tolist(), strict=True)]


def color_rows(color):
    """A sprite's color as draw_sprites takes it: 12 numbers, three rows of (r, g, b, add) (see mopowa.py), from those
    or from 9, a 3 x 3 matrix (color_matrix) that adds nothing."""
    if len(color) == 12:
        return color
    return tuple(color[0:3]) + (0.0,) + tuple(color[3:6]) + (0.0,) + tuple(color[6:9]) + (0.0,)


def placement(effect, direction, offset=None):
    """((x, y, z) offset to start the particles at, direction to send them in) for an effect played in the
    automatic `direction`. The effect's offset and, if it has chosen one, its own direction are along the map's
    axes, or along the automatic direction's heading when `relative` is set (x forward, y to its right).
    An `offset` from whatever uses the effect replaces the effect's own offset, and is always along the heading
    (the map's axes where there is no heading, as for an item)."""
    hx, hy = direction[0], direction[1]
    length = math.hypot(hx, hy)
    if effect.relative and length > 1e-6:
        fx, fy = hx / length, hy / length               # forward on the map; the right of that is (-fy, fx)

        def turned(vx, vy, vz):
            return (fx * vx - fy * vy, fy * vx + fx * vy, vz)
    else:
        def turned(vx, vy, vz):
            return (vx, vy, vz)
    if offset is not None:
        if length > 1e-6:
            fx, fy = hx / length, hy / length
            offset = (fx * offset[0] - fy * offset[1], fy * offset[0] + fx * offset[1], offset[2])
        else:
            offset = tuple(offset)
    elif effect.offset_x or effect.offset_y or effect.offset_z:
        offset = turned(effect.offset_x, effect.offset_y, effect.offset_z)
    else:
        offset = (0.0, 0.0, 0.0)
    if effect.aim == "custom" and (effect.dir_x or effect.dir_y or effect.dir_z):
        direction = turned(effect.dir_x, effect.dir_y, effect.dir_z)
    return offset, direction


def cone(direction, half_angle, rng):
    """A random unit vector within `half_angle` radians of `direction`, evenly spread over that cap."""
    dx, dy, dz = direction
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length == 0.0:
        dx, dy, dz, length = 0.0, 0.0, 1.0, 1.0
    dx, dy, dz = dx / length, dy / length, dz / length
    if half_angle <= 0.0:
        return dx, dy, dz
    cos_theta = 1.0 - rng.random() * (1.0 - math.cos(min(half_angle, math.pi)))
    sin_theta = math.sqrt(max(0.0, 1.0 - cos_theta * cos_theta))
    phi = rng.random() * math.tau
    ax, ay, az = (1.0, 0.0, 0.0) if abs(dz) > 0.9 else (0.0, 0.0, 1.0)      # any vector that is not along `direction`
    ux, uy, uz = dy * az - dz * ay, dz * ax - dx * az, dx * ay - dy * ax    # perpendicular to it
    ul = math.sqrt(ux * ux + uy * uy + uz * uz)
    ux, uy, uz = ux / ul, uy / ul, uz / ul
    vx, vy, vz = dy * uz - dz * uy, dz * ux - dx * uz, dx * uy - dy * ux    # perpendicular to both
    cx, cy = sin_theta * math.cos(phi), sin_theta * math.sin(phi)
    return (dx * cos_theta + ux * cx + vx * cy,
            dy * cos_theta + uy * cx + vy * cy,
            dz * cos_theta + uz * cx + vz * cy)


def follow(system, bullets, viewer=None, dt=0.0):
    """Attach each bullet's trail effect to it. `bullets` yields (id, trail effect name, x, y, z, vx, vy,
    vz[, offset]); the trail sprays back along where the bullet came from, and an offset (or None) replaces the
    effect's own start offset."""
    keys = []
    for ident, trail, x, y, z, vx, vy, vz, *offset in bullets:
        if not trail:
            continue
        key = ("bullet", ident)
        keys.append(key)
        system.attach(key, trail, x, y, z, (-vx, -vy, -vz), dt, offset[0] if offset else None)
    return keys


def emitters_in_view(system, items, viewer, dt):
    """Attach the effects of the items that emit, for the items that are there and near enough the viewer
    (x, y) to be seen. Returns their keys."""
    keys = []
    for index, item in enumerate(items.items):
        e = item.entity
        if not e.emits or not item.present:
            continue
        if viewer is not None and math.hypot(e.x - viewer[0], e.y - viewer[1]) > EMIT_RANGE:
            continue
        key = ("item", index)
        keys.append(key)
        offset = (e.emits_offset_x, e.emits_offset_y, e.emits_offset_z) if e.emits_override else None
        system.attach(key, e.emits, e.x, e.y, item.z + e.size / 2, UP, dt, offset)
    return keys


def stack_shift(n):
    """Where the nth copy (0 first) of a stacking While damaged effect starts, from the first: a little way round a
    widening spiral, so the copies read as separate puffs."""
    if n == 0:
        return 0.0, 0.0
    angle, reach = n * 2.4, STACK_SPREAD * math.sqrt(n)
    return math.cos(angle) * reach, math.sin(angle) * reach


STACK_SPREAD = 0.12                             # cells between the copies of a stacking While damaged effect


def damaged_emitters(system, key, thing, hits, x, y, z, dt, keys):
    """Attach `thing`'s While damaged effects (damaged_effects) at (x, y, z): once, or for a stacking one once for
    each of its `hits` (up to MAX_DAMAGE_STACK)."""
    copies = max(1, min(MAX_DAMAGE_STACK, int(hits))) if thing.damaged_stack else 1
    for n in range(copies):
        sx, sy = stack_shift(n)
        for name in thing.damaged_effects:
            keys.append(key + (n, name))
            system.attach(keys[-1], name, x + sx, y + sy, z, UP, dt)


def damaged_in_view(system, level, world, items, targets, item_hits, viewer, dt):
    """Attach the While damaged effects (Target.damaged_effects, Entity.damaged_effects) of the targets in `targets`
    ({name: strikes}: from the middle of their cells, half way up their floor's room there) and of the shootable
    items in `item_hits` ({index in `items`: strikes}: as an item's own emits, from its middle), near enough the
    viewer (x, y) to be seen: once each, or once for every strike for those that stack. Returns their keys."""
    keys = []
    for name, hits in targets.items():
        target = level.target_named(name)
        if target is None or not target.damaged_effects or not target.cells:
            continue
        x = sum(c[0] for c in target.cells) / len(target.cells) + 0.5
        y = sum(c[1] for c in target.cells) / len(target.cells) + 0.5
        if viewer is not None and math.hypot(x - viewer[0], y - viewer[1]) > EMIT_RANGE:
            continue
        floor = min(target.floor, world.floors - 1)
        low, high = world.floor_of(floor, x, y), world.ceil_of(floor, x, y)
        damaged_emitters(system, ("damaged", name), target, hits, x, y, low + max(0.0, high - low) / 2, dt, keys)
    for index, hits in item_hits.items():
        if not 0 <= index < len(items.items):
            continue
        item = items.items[index]
        e = item.entity
        if not e.damaged_effects or not item.present:
            continue
        if viewer is not None and math.hypot(e.x - viewer[0], e.y - viewer[1]) > EMIT_RANGE:
            continue
        damaged_emitters(system, ("damaged_item", index), e, hits, e.x, e.y, item.z + e.size / 2, dt, keys)
    return keys


class _NoWorld:
    """Stands in for a world when there is none (nothing collides then, so these are never looked at)."""
    floor_plane = ceil_plane = np.zeros((1, 1, 1, 3), np.float32)
    span_on = wall_on = np.zeros((1, 1, 1), np.uint8)
    barrier = np.zeros((1, 1), np.int32)
    pane_tex = np.full((1, 1), -1, np.int32)
    pane_top = np.zeros((1, 1), np.float32)
    pane_floor = np.zeros((1, 1), np.int32)
    pane_open = np.zeros((1, 1), np.uint8)

    def open_arrays(self):
        return (self.floor_plane, self.ceil_plane, self.span_on, self.wall_on, self.barrier, self.pane_tex,
                self.pane_top, self.pane_floor, self.pane_open, NO_TEAM)


_NO_WORLD = _NoWorld()


@njit(cache=True)
def _step(n, pos, before, vel, life, age, kind, gravity, drag, collide, dt, floor_plane, ceil_plane, span_on, wall_on,
          barrier, pane_tex, pane_top, pane_floor, pane_open, team):
    """Move the first n particles on by dt seconds (see ParticleSystem.update), keeping those still alive at the
    front in the same order. Returns how many are left."""
    kept = 0
    for i in range(n):
        a = age[i] + dt
        if a >= life[i]:
            continue
        k = kind[i]
        vx, vy, vz = vel[i, 0], vel[i, 1], vel[i, 2] - gravity[k] * dt
        if drag[k] > 0:
            slow = max(0.0, 1.0 - drag[k] * dt)
            vx, vy, vz = vx * slow, vy * slow, vz * slow
        nx, ny, nz = pos[i, 0] + vx * dt, pos[i, 1] + vy * dt, pos[i, 2] + vz * dt
        if collide[k] and not point_open(nx, ny, nz, floor_plane, ceil_plane, span_on, wall_on, barrier, pane_tex,
                                         pane_top, pane_floor, pane_open, team):
            continue
        before[kept, 0], before[kept, 1], before[kept, 2] = pos[i, 0], pos[i, 1], pos[i, 2]
        pos[kept, 0], pos[kept, 1], pos[kept, 2] = nx, ny, nz
        vel[kept, 0], vel[kept, 1], vel[kept, 2] = vx, vy, vz
        life[kept], age[kept], kind[kept] = life[i], a, k
        kept += 1
    return kept
