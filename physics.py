"""Player movement: walls, stairs, ramps, floors above floors, gravity and jumping. No pygame."""
import math
from dataclasses import dataclass

import numpy as np
from numba import njit

from constants import (CROUCH_HEIGHT, CROUCH_MULTIPLIER, CROUCH_VIEW_SPEED, EYE_HEIGHT, GRAVITY, JUMP_SPEED,
                       MAX_PITCH_DEG, MOVE_SPEED, PLAYER_HEIGHT, PLAYER_RADIUS, SPRINT_MULTIPLIER, STEP_HEIGHT)
from raykernel import plane_z
from world import span_at

EPS = 1e-6
# The player's box is a hair smaller than PLAYER_RADIUS, so a box that merely touches an edge
# (floating point makes "exactly on the boundary" ambiguous) counts as being on one side of it.
# Every check uses the same corners, so they always agree about which cells the box is in.
SKIN = 1e-3
CORNERS = tuple((ox, oy) for ox in (-(PLAYER_RADIUS - SKIN), PLAYER_RADIUS - SKIN)
                for oy in (-(PLAYER_RADIUS - SKIN), PLAYER_RADIUS - SKIN))
CORNER_ARRAY = np.array(CORNERS, np.float64)

MAX_PITCH = math.radians(MAX_PITCH_DEG)
AIR_ACCEL = 15.0            # cells/s^2 the player can steer toward the keys in the air
PUSH_SPEED = MOVE_SPEED     # cells/s the player is slid sideways out of a ceiling edge
PUSH_STEPS = tuple(round(0.01 * i, 2) for i in range(1, int(PLAYER_RADIUS * 100) + 6))
CROUCH_DROP = PLAYER_HEIGHT - CROUCH_HEIGHT     # how much shorter crouching makes the player


@dataclass
class Player:
    x: float
    y: float
    z: float                    # height of the feet
    angle: float = 0.0          # radians; 0 faces +x, increasing turns right
    vz: float = 0.0
    on_ground: bool = True
    span: int = 0               # index of the floor under the player's center; kept while moving
    vx: float = 0.0             # horizontal velocity, cells per second. On the ground it simply
    vy: float = 0.0             # follows the keys; in the air it is momentum (see step)
    pitch: float = 0.0          # radians; positive looks up. Only affects the view
    crouched: bool = False      # holding Ctrl: the body is CROUCH_HEIGHT tall instead of PLAYER_HEIGHT
    view_h: float = PLAYER_HEIGHT   # the height the view follows: it moves to the body's height over a moment
    walked: float = 0.0         # cells moved along the ground, all told (for the walking pictures: character.pose)
    walking: bool = False       # whether the last step moved it along the ground

    @property
    def height(self):
        """How tall the body is now (what hits it and what has to fit under a ceiling)."""
        return CROUCH_HEIGHT if self.crouched else PLAYER_HEIGHT

    @property
    def eye_z(self):
        return self.z + self.view_h - (PLAYER_HEIGHT - EYE_HEIGHT)


def look(p, pitch_delta):
    """Tilt the view up (positive) or down by pitch_delta radians, never past MAX_PITCH."""
    p.pitch = max(-MAX_PITCH, min(MAX_PITCH, p.pitch + pitch_delta))


def spawn(level, world):
    """A player standing at the level's start, on the floor (span) the level says."""
    return spawn_at(world, level.start_x, level.start_y, level.start_span, level.start_angle)


def spawn_at(world, x, y, span, angle):
    """A player standing at (x, y) on floor `span` (the ground floor if that floor has no room there), facing `angle`."""
    span = span if span < world.floors and world.span_on[span, int(y), int(x)] else 0
    return Player(x, y, world.floor_of(span, x, y), angle=angle, span=span)


def can_stand(world, x, y, z, span=None, grounded=True, height=PLAYER_HEIGHT):
    """True if the player's box fits at (x, y) with feet at height z: every corner must have
    a floor no higher than a step above the feet, and room for the player's `height`. Which
    floor a corner stands on depends on z and the floor the player is on (see World.span_at),
    so the player walks under an upper floor at z = 0 and on top of it at its own height."""
    if hasattr(world, "move_arrays"):
        return _can_stand(float(x), float(y), float(z), -1 if span is None else int(span), bool(grounded),
                          float(height), CORNER_ARRAY, *world.move_arrays())
    for ox, oy in CORNERS:
        s = world.span_at(x + ox, y + oy, z, span, grounded)
        if s < 0:
            return False
        floor = world.floor_of(s, x + ox, y + oy)
        ceiling = world.ceil_of(s, x + ox, y + oy)
        if floor - z > STEP_HEIGHT + EPS:
            return False
        if ceiling - max(z, floor) < height:
            return False
    return True


def set_crouch(world, p, crouch, dt):
    """Crouch while `crouch` (Ctrl) is held, and stand up again once it is let go and there is room to. On the
    ground crouching lowers the head; in the air it pulls the legs up instead (the head stays), so a crouch-jump
    clears higher ledges, and standing up in the air lets the legs back down. The view follows the body's
    height over a moment rather than jumping (view_h)."""
    if crouch and not p.crouched:
        p.crouched = True
        if not p.on_ground:
            p.z += CROUCH_DROP
            p.view_h -= CROUCH_DROP                 # (the eye stays where it was)
    elif not crouch and p.crouched:
        if p.on_ground:
            p.crouched = not can_stand(world, p.x, p.y, p.z, p.span, True, PLAYER_HEIGHT)
        else:
            span = world.span_at(p.x, p.y, p.z, p.span, False)
            floor = world.floor_of(span, p.x, p.y) if span >= 0 else p.z
            z = max(p.z - CROUCH_DROP, min(floor, p.z))
            if can_stand(world, p.x, p.y, z, p.span, False, PLAYER_HEIGHT):     # the legs come back down
                p.view_h += p.z - z
                p.z, p.crouched = z, False
            elif can_stand(world, p.x, p.y, p.z, p.span, False, PLAYER_HEIGHT):  # no room under: the head goes up
                p.crouched = False
    target, most = p.height, CROUCH_VIEW_SPEED * dt
    p.view_h += max(-most, min(most, target - p.view_h))


def ledge_floor(world, x, y, z, span, grounded):
    """Height of the highest floor under any corner of the player's box that still holds the
    player up (no more than a step below their feet), or None if no corner does."""
    best = None
    for ox, oy in CORNERS:
        s = world.span_at(x + ox, y + oy, z, span, grounded)
        if s < 0:
            continue
        floor = world.floor_of(s, x + ox, y + oy)
        if floor >= z - STEP_HEIGHT - EPS and (best is None or floor > best):
            best = floor
    return best


def push_out(world, p, dt):
    """Slide a player whose box no longer fits sideways to the nearest place where it does.

    This happens when a ramp rises under a player who is hugging its edge: the body overlaps
    the next cell, whose ceiling (for example the underside of a floor slab) comes down to meet
    the head. Nothing is wrong with walking on, only with where the player is standing, so
    they are nudged toward the middle instead of being left wedged between ramp and ceiling.
    Any sideways direction is allowed, even against the way the player is pressing (into the
    wall that wedges them), but never one that lowers them: backing down the ramp would only
    let them walk up into the same spot again. The push is limited in speed."""
    best = None
    for ux, uy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        for m in PUSH_STEPS:
            nx, ny = p.x + ux * m, p.y + uy * m
            span = world.span_at(nx, ny, p.z, p.span, True)
            if span < 0:
                continue
            z = world.floor_of(span, nx, ny)        # they would be standing on the floor there
            if z < p.z - 0.005:
                continue                            # that is a way back down, not a way out
            if z - p.z <= STEP_HEIGHT and can_stand(world, nx, ny, z, p.span, True, p.height):
                if best is None or m < best[0]:
                    best = (m, ux, uy)
                break
    if best is not None:
        m, ux, uy = best
        m = min(m, PUSH_SPEED * dt)
        p.x += ux * m
        p.y += uy * m


def rail_stops(world, body, x, y, height):
    """True if a railing (rails.py) stops `body` moving to (x, y) in `world`."""
    rails = getattr(world, "rails", None)
    return rails is not None and rails.count > 0 and rails.stops(body, x, y, height)


def step(world, p, forward, strafe, turn, jump, dt, sprint=False, crouch=False, speed=MOVE_SPEED):
    """Advance the player by dt seconds. forward/strafe/turn are in -1..1. `speed` is the walking speed in cells per
    second (enemies have their own; players walk at MOVE_SPEED).

    On the ground the horizontal velocity follows the keys at once, SPRINT_MULTIPLIER times
    faster while `sprint` is held together with a movement key, CROUCH_MULTIPLIER times as fast
    while crouched (`crouch` held: see set_crouch; no sprinting then). In the air it is momentum:
    leaving a ledge or jumping keeps the speed you had (sprint speed included), you can steer
    toward the keys at AIR_ACCEL, and letting go of the keys does not stop you. You cannot
    start sprinting in the air. Hitting a wall stops that component of the velocity."""
    p.angle += turn
    set_crouch(world, p, crouch, dt)
    height = p.height
    wish_x = math.cos(p.angle) * forward - math.sin(p.angle) * strafe
    wish_y = math.sin(p.angle) * forward + math.cos(p.angle) * strafe
    if p.on_ground:
        ground_speed = speed * (CROUCH_MULTIPLIER if p.crouched else
                                SPRINT_MULTIPLIER if sprint and (forward or strafe) else 1.0)
        p.vx, p.vy = wish_x * ground_speed, wish_y * ground_speed
    elif forward or strafe:
        # Steer each axis whose key is held (forward/back, left/right) in the direction the player
        # faces, and leave the other axis's momentum alone: tapping A or D during a forward jump
        # strafes without losing the forward speed, like walking. Walking speed is the target on an
        # axis, but a player already faster along it (a sprinting jump) keeps that speed. The total speed
        # stays within the larger of walking speed and the speed the player had.
        limit = max(speed, math.hypot(p.vx, p.vy))
        fx, fy = math.cos(p.angle), math.sin(p.angle)
        rx, ry = -math.sin(p.angle), math.cos(p.angle)
        for key, (ux, uy) in ((forward, (fx, fy)), (strafe, (rx, ry))):
            if not key:
                continue
            along = p.vx * ux + p.vy * uy
            target = key * max(speed, abs(along))
            change = max(-AIR_ACCEL * dt, min(AIR_ACCEL * dt, target - along))
            p.vx += change * ux      # (a change in the world frame, so turning does not swing the momentum)
            p.vy += change * uy
        moving = math.hypot(p.vx, p.vy)
        if moving > limit:                          # steering bends the momentum, it never adds speed
            p.vx, p.vy = p.vx * limit / moving, p.vy * limit / moving

    dx, dy = p.vx * dt, p.vy * dt
    was_x, was_y = p.x, p.y
    if can_stand(world, p.x + dx, p.y, p.z, p.span, p.on_ground, height) \
            and not rail_stops(world, p, p.x + dx, p.y, height):    # axes separately: slide along walls
        p.x += dx
    else:
        p.vx = 0.0
    if can_stand(world, p.x, p.y + dy, p.z, p.span, p.on_ground, height) \
            and not rail_stops(world, p, p.x, p.y + dy, height):
        p.y += dy
    else:
        p.vy = 0.0
    moved = math.hypot(p.x - was_x, p.y - was_y) if p.on_ground else 0.0
    p.walked, p.walking = p.walked + moved, moved > 0.0

    span = world.span_at(p.x, p.y, p.z, p.span, p.on_ground)       # the floor under the center
    if span < 0:                                    # nowhere to stand (should not happen)
        return
    p.span = span
    ground = world.floor_of(span, p.x, p.y)
    ceiling = world.ceil_of(span, p.x, p.y)
    if p.on_ground and p.z - ground > STEP_HEIGHT + EPS:
        # The center is past an edge. Only fall once the whole box is off it: while any corner
        # is still on the ledge the player stays up. Otherwise they would drop into the gap with
        # part of their body still inside the floor slab they walked off.
        held = ledge_floor(world, p.x, p.y, p.z, p.span, True)
        if held is not None and can_stand(world, p.x, p.y, held, p.span, True, height):
            ground = held       # (only if that is a place the box fits: else falling clears the ceiling)
    if p.on_ground and jump:
        p.vz, p.on_ground = JUMP_SPEED, False
    if p.on_ground:
        if p.z - ground <= STEP_HEIGHT + EPS:       # follow ramps and stairs, up or down
            p.z, p.vz = ground, 0.0
        else:                                       # walked off a ledge
            p.on_ground = False
    if not p.on_ground:
        p.vz -= GRAVITY * dt
        p.z += p.vz * dt
        if p.z <= ground:
            p.z, p.vz, p.on_ground = ground, 0.0, True
        elif p.z + height > ceiling:                # bumped the head
            p.z = ceiling - height
            p.vz = min(p.vz, 0.0)

    if p.on_ground and not can_stand(world, p.x, p.y, p.z, p.span, True, height):
        push_out(world, p, dt)                      # wedged between a rising ramp and a ceiling edge


@njit(cache=True)
def _can_stand(x, y, z, span, grounded, height, corners, blocked, wall_on, span_on, floor_plane, ceil_plane, barrier,
               team, has_barriers, pane_block, mover_block):
    """can_stand, compiled (`span` -1 for none; the rest as World.move_arrays gives them)."""
    for k in range(corners.shape[0]):
        px, py = x + corners[k, 0], y + corners[k, 1]
        s = span_at(px, py, z, span, grounded, blocked, wall_on, span_on, floor_plane, ceil_plane, barrier, team,
                    has_barriers, pane_block, mover_block)
        if s < 0:
            return False
        cx, cy = int(math.floor(px)), int(math.floor(py))
        floor = plane_z(floor_plane, s, cx, cy, px - cx, py - cy)
        ceiling = plane_z(ceil_plane, s, cx, cy, px - cx, py - cy)
        if floor - z > STEP_HEIGHT + EPS:
            return False
        if ceiling - max(z, floor) < height:
            return False
    return True
