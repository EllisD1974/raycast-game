"""What thrown things (and other ammo that goes off) leave behind: smoke and fire clouds, and the flash. No pygame.

A cloud sits on the floor where it went off and lasts its ammo type's cloud_time. Smoke is a dome cloud_radius wide
and as tall: it grows to its full size over GROW seconds, hides what is in and behind it (a player inside sees only
smoke, see veil; names behind it are not shown, see hidden) and thins out over its last FADE seconds. Fire is a low
patch that hurts whoever stands in it every BURN_TICK seconds.

A flash blinds each player who sees it (nothing solid and no smoke in between) for up to the ammo type's
blind_time: all of it close up looking straight at it, less the further away (none at blind_radius) and the
further they look aside (see blinding). Their screen is white while it lasts, fading out over its last
BLIND_FADE seconds.

Both are drawn from what the host sends (Cloud.to_list), so a joiner sees the same clouds.
"""
import math
import random
from dataclasses import dataclass
from types import SimpleNamespace

from constants import EYE_HEIGHT
from projectiles import Projectiles, fly_thrown

GROW = 1.0                      # seconds smoke takes to spread to its full size
FADE = 2.0                      # seconds over which a cloud thins out at its end
BURN_TICK = 0.5                 # seconds between the hurts of standing in fire
FIRE_HEIGHT = 0.6               # how high fire reaches above its floor (feet below that burn)
FIRE_BELOW = 0.3                # ... and below it (a player hopping in it still burns)
BLIND_FADE = 1.5                # seconds over which a blinded player's white screen fades out at the end
BEHIND = 0.1                    # share of a flash a player looking straight away from it still gets
SEE_STEP = 0.25                 # cells between the points checked for smoke along a line of sight
MAX_CLOUDS = 64                 # most clouds at once (the oldest go first)
MAX_PUFFS = 40                  # most puffs a cloud is drawn with


@dataclass
class Cloud:
    """One smoke or fire cloud in the world."""
    ident: int
    kind: str                   # "smoke" or "fire"
    x: float
    y: float
    z: float                    # the floor it sits on
    radius: float
    time: float                 # seconds it lasts in all
    left: float                 # seconds still to go
    tile: int = -1              # atlas tile of its puffs (-1: none)
    color: tuple = (200, 200, 200)
    effect: str = ""            # stream Effect played from it
    damage: float = 0.0         # fire: damage a second
    owner: int = None           # who threw it (fire hurts as theirs)
    burn: float = 0.0           # fire: seconds until it next hurts

    def size(self):
        """How far it reaches now: smoke grows to its radius over GROW seconds, fire is there at once."""
        if self.kind != "smoke":
            return self.radius
        return self.radius * (0.3 + 0.7 * min(1.0, (self.time - self.left) / GROW))

    def thickness(self):
        """How solid it is now (0 to 1): thinning out over its last FADE seconds."""
        return max(0.0, min(1.0, self.left / FADE))

    def contains(self, x, y, z):
        """Whether the point is inside it: smoke is a dome as tall as it is wide, fire a low patch."""
        r = self.size()
        if (x - self.x) ** 2 + (y - self.y) ** 2 > r * r:
            return False
        if self.kind == "fire":
            return self.z - FIRE_BELOW <= z <= self.z + FIRE_HEIGHT
        return self.z - 0.1 <= z <= self.z + r

    def to_list(self):
        """What a joiner is told of it (see from_list)."""
        return [self.ident, self.kind, round(self.x, 3), round(self.y, 3), round(self.z, 3), self.radius, self.time,
                round(self.left, 3), self.tile, list(self.color), self.effect]

    @classmethod
    def from_list(cls, data):
        """A cloud as a host sent it, or None for anything malformed (it came off the network)."""
        try:
            ident, kind, x, y, z, radius, time, left, tile, color, effect = data
            numbers = (x, y, z, radius, time, left)
            rgb = isinstance(color, list) and len(color) == 3 and all(type(c) in (int, float) for c in color)
            if (kind not in ("smoke", "fire") or not all(type(v) in (int, float) for v in numbers)
                    or type(ident) is not int or type(tile) is not int or not isinstance(effect, str) or not rgb):
                return None
            return cls(ident, kind, float(x), float(y), float(z), max(0.0, min(10.0, float(radius))),
                       max(0.01, float(time)), float(left), tile, tuple(max(0, min(255, int(c))) for c in color),
                       effect[:24])
        except (TypeError, ValueError):
            return None


def cloud_from(ammo, ident, x, y, z, owner=None, floor=None):
    """The Cloud `ammo` (an AmmoType whose cloud is not "none") leaves going off at (x, y, z), on `floor` (the height
    of the floor under it; z when not known)."""
    return Cloud(ident, ammo.cloud, x, y, z if floor is None or not math.isfinite(floor) else floor,
                 ammo.cloud_radius, ammo.cloud_time, ammo.cloud_time, ammo.cloud_tile,
                 (ammo.cloud_r, ammo.cloud_g, ammo.cloud_b), ammo.cloud_effect,
                 ammo.cloud_damage if ammo.cloud == "fire" else 0.0, owner, 0.0)


def age(clouds, dt):
    """The clouds still there dt seconds on (each with dt less to go)."""
    for cloud in clouds:
        cloud.left -= dt
    return [cloud for cloud in clouds if cloud.left > 0.0][-MAX_CLOUDS:]


def burning(clouds, dt):
    """[(cloud, seconds of burn)] of the fires due to hurt this step: each every BURN_TICK seconds."""
    out = []
    for cloud in clouds:
        if cloud.kind != "fire" or cloud.damage <= 0.0:
            continue
        cloud.burn -= dt
        if cloud.burn <= 0.0:
            cloud.burn += BURN_TICK
            out.append(cloud)
    return out


def in_fire(cloud, body):
    """Whether a body (x, y, z of the feet, and a radius) stands in a fire."""
    reach = cloud.size() + getattr(body, "radius", 0.0)
    return ((body.x - cloud.x) ** 2 + (body.y - cloud.y) ** 2 <= reach * reach
            and cloud.z - FIRE_BELOW <= body.z <= cloud.z + FIRE_HEIGHT)


def smoke_between(clouds, a, b):
    """Whether smoke hides b (x, y, z) from a: some point on the line between them is in a smoke cloud."""
    smokes = [c for c in clouds if c.kind == "smoke" and c.thickness() > 0.3]
    if not smokes:
        return False
    length = math.dist(a, b)
    steps = max(1, math.ceil(length / SEE_STEP))
    for i in range(steps + 1):
        f = i / steps
        x, y, z = (a[k] + (b[k] - a[k]) * f for k in range(3))
        if any(c.contains(x, y, z) for c in smokes):
            return True
    return False


def veil(clouds, eye):
    """(r, g, b, strength 0 to 1) of the smoke an eye at (x, y, z) is inside, or None when it is in none: thicker
    toward the middle of the cloud."""
    best = None
    for c in clouds:
        if c.kind != "smoke" or not c.contains(*eye):
            continue
        r = c.size()
        depth = 1.0 - math.hypot(eye[0] - c.x, eye[1] - c.y) / r if r > 0 else 1.0
        strength = min(1.0, 0.75 + 0.5 * depth) * c.thickness()
        if best is None or strength > best[3]:
            best = (*c.color, strength)
    return best


def blinding(blind_time, blind_radius, x, y, z, eye, angle, pitch):
    """Seconds a flash at (x, y, z) blinds a player whose eye is at `eye`, looking along `angle` and `pitch`: the full
    blind_time close up, straight on; less with distance (none at blind_radius) and looking aside (BEHIND with their
    back to it). Whether they can see it at all is for the caller."""
    dx, dy, dz = x - eye[0], y - eye[1], z - eye[2]
    distance = math.sqrt(dx * dx + dy * dy + dz * dz)
    if distance >= blind_radius:
        return 0.0
    if distance < 1e-6:
        facing = 1.0
    else:
        cp = math.cos(pitch)
        cos = (math.cos(angle) * cp * dx + math.sin(angle) * cp * dy + math.sin(pitch) * dz) / distance
        facing = BEHIND + (1.0 - BEHIND) * ((1.0 + cos) / 2.0) ** 2
    return blind_time * facing * (1.0 - distance / blind_radius)


def blind_strength(left):
    """How white a blinded player's screen is (0 to 1) with `left` seconds of it to go."""
    return max(0.0, min(1.0, left / BLIND_FADE))


def sprites(clouds, clock):
    """The puffs every cloud is drawn with at game time `clock`, as the renderer takes sprites (see
    renderer.Renderer.draw): smoke as big slowly turning gray puffs filling its dome, fire as small flickering
    flames over its patch that light themselves. A cloud with no tile has none."""
    out = []
    for c in clouds:
        if c.tile < 0:
            continue
        rng = random.Random(c.ident)
        r, fade = c.size(), c.thickness()
        tint = (c.color[0] / 255, 0.0, 0.0, 0.0, c.color[1] / 255, 0.0, 0.0, 0.0, c.color[2] / 255)
        if c.kind == "smoke":
            count = max(10, min(MAX_PUFFS, round(c.radius * c.radius * 5)))
            for _ in range(count):
                turn, spread, up = rng.uniform(0, math.tau), math.sqrt(rng.random()) * 0.7, rng.random()
                size = r * rng.uniform(0.9, 1.3)
                drift = clock * rng.uniform(0.05, 0.15)
                px = c.x + math.cos(turn + drift) * spread * r
                py = c.y + math.sin(turn + drift) * spread * r
                out.append((px, py, c.z + up * r * 0.4 - size * 0.3, size, c.tile, clock * rng.uniform(-0.3, 0.3),
                            0.92 * fade, 0.0, tint))
        else:
            count = max(6, min(MAX_PUFFS, round(c.radius * c.radius * 5)))
            for _ in range(count):
                turn, spread = rng.uniform(0, math.tau), math.sqrt(rng.random()) * 0.9
                phase, speed = rng.uniform(0, math.tau), rng.uniform(6.0, 11.0)
                size = rng.uniform(0.3, 0.55) * (0.8 + 0.25 * math.sin(clock * speed + phase))
                out.append((c.x + math.cos(turn) * spread * r, c.y + math.sin(turn) * spread * r, c.z, size, c.tile,
                            0.0, 0.9 * fade, 1.0, tint))
    return out


def attach_effects(system, clouds, dt):
    """Play each cloud's Effect from it for as long as it lasts (see particles.ParticleSystem.attach). Returns their
    keys."""
    keys = []
    for c in clouds:
        if c.effect:
            key = ("cloud", c.ident)
            keys.append(key)
            system.attach(key, c.effect, c.x, c.y, c.z + (0.05 if c.kind == "fire" else c.size() / 2),
                          (0.0, 0.0, 1.0), dt, None)
    return keys


class _FlatGround:
    """Open space over a flat floor at height 0 (for throw_arc)."""

    @staticmethod
    def point_open(_x, _y, z):
        return z >= 0.0


def throw_arc(thrown, pitch=0.0, eye_height=EYE_HEIGHT, dt=1 / 60, longest=12.0):
    """How a throw of `thrown` (a mapfile.Throwable) by a player looking `pitch` radians up goes over flat open
    ground, with the game's own flight (projectiles.fly_thrown): ([(distance, height)] of its path, (distance,
    height, seconds) where it went off, or None if it had not after `longest` seconds)."""
    thrower = SimpleNamespace(x=0.0, y=0.0, angle=0.0, pitch=pitch, eye_z=eye_height)
    flying = Projectiles()
    flying.throw(thrower, thrown)
    b = flying.bullets[0]
    path, t = [(0.0, b.z)], 0.0
    while t < longest:
        t += dt
        went_off, _ = fly_thrown(_FlatGround, b, dt)
        path.append((b.x, b.z - b.size / 2))
        if went_off:
            return path, (b.x, b.z - b.size / 2, t)
    return path, None
