"""Finding the way to a target across the map, for enemies. No pygame.

The map is a graph of places: one per floor of each cell that a body can stand in (the floor's room is there, no wall
or glass fills it, it is tall enough, and nothing set with World.set_blocks stops the body). A body can go from a
place to each of the 8 cells around it when the floor at the edge between them is at most a step up (stairs and ramps)
or any distance down (stepping off a ledge), landing on the floor World.span_at would put it on. A diagonal needs
both cells beside it passable too, so nothing cuts a wall's corner.

Bodies that climb (Pathing's `climbs`: enemies whose kind has a climb_speed) can also go straight (not diagonally)
from a place the map lets them climb from (World.climb_on: the site layer's CLIMB_SITE) up onto a floor of the cell
beside it too high to step onto, when there is room to climb up the side of their own cell and to stand up there.
Such a move costs a cell more per cell climbed, so a way round on foot is taken when it is not much longer; `climb`
marks those moves (enemies climb them instead of walking them: see zombies.ZombieRound.climb).

A FlowField is the distance from every place to one target, worked out once by searching outwards from the target.
Every enemy chasing that target then only looks at the places around it and heads for the nearest one, so many
enemies cost one search per target, not one each. Pathing keeps the graph and the fields, and works them out again
when the world changes (its revision: a door opening, a window boarded up) or a target moves to another place.

The graph is kept in arrays (for each place and each of the 8 moves: the floor it lands on and what it costs) and both
it and the fields are worked out by compiled code, so a whole map's graph takes a moment, not a stutter, each time a
barricade is torn down or a door opens.
"""
import heapq
import math

import numpy as np
from numba import njit

from constants import PLAYER_HEIGHT, STEP_HEIGHT
from raykernel import plane_z

EPS = 1e-6
STRAIGHT, DIAGONAL = 10, 14                     # the cost of a move (a diagonal is about sqrt(2) times as far)
UNREACHABLE = np.iinfo(np.int32).max
DIRECT_RANGE = 3.0                              # cells: closer than this, in sight and a straight walk, head right at it
# Moves to the 8 cells around, (dx, dy, cost): the 4 straight ones first, as each diagonal needs the two beside it.
MOVES = ((1, 0, STRAIGHT), (-1, 0, STRAIGHT), (0, 1, STRAIGHT), (0, -1, STRAIGHT),
         (1, 1, DIAGONAL), (-1, 1, DIAGONAL), (1, -1, DIAGONAL), (-1, -1, DIAGONAL))
MOVE_ARRAY = np.array(MOVES, np.int64)
NO_TEAM = -1                                    # (the team of a world that lets no barrier's team through)


def edge_point(d):
    """Where a move of d (-1, 0 or 1) along one axis leaves its cell, and where it enters the next one."""
    return (0.5, 0.5) if d == 0 else ((1.0, 0.0) if d > 0 else (0.0, 1.0))


class FlowField:
    """The cost (STRAIGHT per cell, DIAGONAL per diagonal step) of the way from every place to the target place,
    UNREACHABLE where there is none. `cost` is indexed [floor, y, x]."""

    def __init__(self, target, cost):
        self.target = target                    # (floor, x, y)
        self.cost = cost

    def at(self, s, cx, cy):
        return int(self.cost[s, cy, cx])

    def reachable(self, s, cx, cy):
        return bool(self.cost[s, cy, cx] < UNREACHABLE)


class Pathing:
    """The places of `world` (the for_enemies view, for enemies) for bodies `height` tall, and the flow fields to
    targets in it."""

    def __init__(self, world, height=PLAYER_HEIGHT, climbs=False):
        self.world = world
        self.height = height
        self.climbs = climbs                    # whether bodies climb where the map lets them (see above)
        self.revision = None
        self.open_at = None                     # bool [floor, y, x]: a body can be in that place
        self.dest = None                        # int [floor, y, x, move]: the floor that move lands on, -1: none
        self.step = None                        # int [floor, y, x, move]: what that move costs
        self.climb = None                       # bool [floor, y, x, move]: that move climbs up a wall
        self._moves = None                      # (moves, worked out from the arrays when asked for)
        self.fields = {}                        # target place -> FlowField

    # ------------------------------------------------------------------ the graph

    def refresh(self):
        """Work the graph out again if the world changed since (and forget the fields made on the old one)."""
        revision = int(self.world.revision[0])
        if revision == self.revision:
            return
        self.revision = revision
        self.fields, self._moves = {}, None
        w = self.world
        enemies = bool(getattr(w, "enemies", False))
        team = NO_TEAM if getattr(w, "team", None) is None else int(w.team)
        climb_on = getattr(w, "climb_on", None)
        if not self.climbs or climb_on is None:
            climb_on = np.zeros_like(w.span_on)
        self.open_at, self.dest, self.step, self.climb = _build(
            w.span_on, w.wall_on, w.blocked, w.pane_block, w.enemy_block if enemies else w.player_block,
            w.enemy_cost if enemies else np.zeros_like(w.enemy_cost), w.barrier, team, bool(w.has_barriers),
            w.floor_plane, w.ceil_plane, float(self.height), MOVE_ARRAY, climb_on)
        rails = getattr(w, "rails", None)
        if rails is not None and rails.count:
            rails.block_moves(self.dest, self.height)       # (no way across a railing)

    @property
    def moves(self):
        """(floor, x, y) -> [((floor, x, y), cost)]: the moves out of each place, in MOVES order."""
        self.refresh()
        if self._moves is None:
            self._moves = {}
            for s, cy, cx in zip(*np.nonzero(self.open_at), strict=True):
                s, cx, cy = int(s), int(cx), int(cy)
                dest, step = self.dest[s, cy, cx], self.step[s, cy, cx]
                self._moves[(s, cx, cy)] = [((int(dest[k]), cx + dx, cy + dy), int(step[k]))
                                            for k, (dx, dy, _cost) in enumerate(MOVES) if dest[k] >= 0]
        return self._moves

    def climbs_to(self, place, to):
        """True if the move from `place` to the place `to` beside it (each (floor, x, y)) is one climbed up a wall."""
        self.refresh()
        if not self.is_place(place):
            return False
        s, cx, cy = place
        for k, (dx, dy, _cost) in enumerate(MOVES):
            if (cx + dx, cy + dy) == (to[1], to[2]):
                return bool(self.climb[s, cy, cx, k]) and int(self.dest[s, cy, cx, k]) == to[0]
        return False

    def is_place(self, place):
        """True if `place` (floor, x, y) is one a body can be in."""
        s, cx, cy = place
        f, h, w = self.open_at.shape
        return 0 <= s < f and 0 <= cy < h and 0 <= cx < w and bool(self.open_at[s, cy, cx])

    # ------------------------------------------------------------------ fields

    def place_of(self, body):
        """The place (floor, x, y) a body is in."""
        return (body.span, math.floor(body.x), math.floor(body.y))

    def field(self, target):
        """The FlowField to the place `target` (floor, x, y), worked out the first time it is asked for since the
        world last changed."""
        self.refresh()
        found = self.fields.get(target)
        if found is None:
            found = self.fields[target] = FlowField(target, self.search(target))
        return found

    def search(self, target):
        """The cost from every place to `target`: Dijkstra's search outwards from it along the moves backwards."""
        w = self.world
        if not self.is_place(target):
            return np.full((w.floors, w.height, w.width), UNREACHABLE, np.int32)
        s, cx, cy = target
        return _search(self.open_at, self.dest, self.step, s, cx, cy, MOVE_ARRAY)

    def next_place(self, field, place):
        """The place to head for from `place` along `field`: the one around it nearest the target, or None if the
        target cannot be reached from there (or `place` is the target)."""
        self.refresh()
        if not self.is_place(place):
            return None
        s, cx, cy = place
        here = field.cost[s, cy, cx]
        best, best_cost = None, here
        dest = self.dest[s, cy, cx]
        for k, (dx, dy, _cost) in enumerate(MOVES):
            to_s = dest[k]
            if to_s < 0:
                continue
            c = field.cost[to_s, cy + dy, cx + dx]
            if c < best_cost:
                best, best_cost = (int(to_s), cx + dx, cy + dy), c
        return best

    def steer(self, body, goal):
        """The point (x, y) a body should walk toward to reach `goal` (a body too): straight at it when they share a
        place, or it is close by, in sight and the straight walk there keeps to the way (straight_walk); else the
        middle of the next place on the way. None when there is no way there."""
        here, there = self.place_of(body), self.place_of(goal)
        if here == there:
            return goal.x, goal.y
        if (math.hypot(goal.x - body.x, goal.y - body.y) < DIRECT_RANGE and self.straight_walk(body, goal)
                and self.world.line_clear((body.x, body.y, body.z + STEP_HEIGHT + 0.05),
                                          (goal.x, goal.y, goal.z + STEP_HEIGHT + 0.05))):
            return goal.x, goal.y
        to = self.next_place(self.field(there), here)
        return None if to is None else (to[1] + 0.5, to[2] + 0.5)

    def straight_walk(self, body, goal):
        """True if walking straight from `body` to `goal` (a body) keeps to the graph's moves and ends on its floor:
        not off the side of stairs onto the floor below it (the air above it is clear, so line_clear lets that
        through), and not through a barricade's boards (nothing to break on the way)."""
        self.refresh()
        here, there = self.place_of(body), self.place_of(goal)
        if not self.is_place(here):
            return False
        return _straight(self.dest, self.step, MOVE_ARRAY, here[0], body.x, body.y, goal.x, goal.y, there[0])


@njit(cache=True)
def _open(span_on, wall_on, blocked, pane_block, mover_block, cost, barrier, team, has_barriers, floor_plane,
          ceil_plane, height, s, cx, cy):
    """True if a body `height` tall can be on floor s of cell (cx, cy) (see Pathing)."""
    floors, h, w = span_on.shape
    if not (0 <= cx < w and 0 <= cy < h) or span_on[s, cy, cx] == 0:
        return False
    if blocked[cy, cx] != 0 or wall_on[s, cy, cx] != 0 or (s == 0 and pane_block[cy, cx] != 0):
        return False
    if mover_block[s, cy, cx] != 0 and cost[s, cy, cx] == 0:
        return False                        # (stopped there, and it is nothing they can break)
    if s == 0 and has_barriers and barrier[cy, cx] != 0 and barrier[cy, cx] != team:
        return False
    return plane_z(ceil_plane, s, cx, cy, 0.5, 0.5) - plane_z(floor_plane, s, cx, cy, 0.5, 0.5) >= height - EPS


@njit(cache=True)
def _edge(d):
    """edge_point, compiled."""
    if d == 0:
        return 0.5, 0.5
    return (1.0, 0.0) if d > 0 else (0.0, 1.0)


@njit(cache=True)
def _land(span_on, wall_on, floor_plane, ceil_plane, height, open_at, s, cx, cy, dx, dy):
    """The floor a body `height` tall on floor s of (cx, cy) lands on moving (dx, dy) one cell, or -1 if it cannot (see
    Pathing: the floor it keeps or steps up or down onto at the edge between the cells, as World.span_at picks it). A
    floor whose ceiling there is too low for the body coming in at its height is no way in (physics.can_stand): a roof
    over a room below is only a hole when that room's ceiling is open above it."""
    floors, h, w = span_on.shape
    nx, ny = cx + dx, cy + dy
    if not (0 <= nx < w and 0 <= ny < h):
        return -1
    fx, tx = _edge(dx)
    fy, ty = _edge(dy)
    z = plane_z(floor_plane, s, cx, cy, fx, fy)             # the floor's height where the body leaves the cell
    first = keep = continuing = -1
    for t in range(floors - 1, -1, -1):                     # (from the top floor down)
        if span_on[t, ny, nx] == 0:
            continue
        there = plane_z(floor_plane, t, nx, ny, tx, ty)
        if there > z + STEP_HEIGHT + EPS:
            continue                                        # (too high a step up)
        if plane_z(ceil_plane, t, nx, ny, tx, ty) - max(z, there) < height - EPS:
            continue                                        # (no room for the body there: a ceiling in the way)
        if first < 0:
            first = t
        if there >= z - STEP_HEIGHT - EPS:
            if t == s:
                keep = t
            if continuing < 0:
                continuing = t
    if first < 0:
        return -1
    to = keep if keep >= 0 else (continuing if continuing >= 0 else first)
    if wall_on[s, ny, nx] != 0:                             # a wall fills this floor there: only onto its top
        to = continuing                                     # (a higher floor about at this height; World.span_at)
        if to <= s or plane_z(floor_plane, to, nx, ny, tx, ty) < z - STEP_HEIGHT - EPS:
            return -1
    return to if open_at[to, ny, nx] else -1


@njit(cache=True)
def _climb(span_on, floor_plane, ceil_plane, height, open_at, s, cx, cy, dx, dy):
    """The floor a body `height` tall on floor s of (cx, cy) climbs up onto moving (dx, dy) one (straight) cell, or -1
    if none: the lowest floor of the cell beside it more than a step above where it leaves, with room to stand on it
    and room above its own floor there to climb that high."""
    floors, h, w = span_on.shape
    nx, ny = cx + dx, cy + dy
    if not (0 <= nx < w and 0 <= ny < h):
        return -1
    fx, tx = _edge(dx)
    fy, ty = _edge(dy)
    z = plane_z(floor_plane, s, cx, cy, fx, fy)
    room = plane_z(ceil_plane, s, cx, cy, fx, fy)           # (the top of the climb, on its own side)
    best, best_z = -1, 0.0
    for t in range(floors):
        if span_on[t, ny, nx] == 0 or not open_at[t, ny, nx]:
            continue
        there = plane_z(floor_plane, t, nx, ny, tx, ty)
        if there <= z + STEP_HEIGHT + EPS or room - there < height - EPS:
            continue
        if plane_z(ceil_plane, t, nx, ny, tx, ty) - there < height - EPS:
            continue
        if best < 0 or there < best_z:
            best, best_z = t, there
    return best


@njit(cache=True)
def _drops(floor_plane, s, cx, cy, dx, dy, to):
    """True if moving (dx, dy) one cell from floor s of (cx, cy) onto floor `to` falls: it lands more than a step below
    where it leaves."""
    fx, tx = _edge(dx)
    fy, ty = _edge(dy)
    return (plane_z(floor_plane, to, cx + dx, cy + dy, tx, ty)
            < plane_z(floor_plane, s, cx, cy, fx, fy) - STEP_HEIGHT - EPS)


@njit(cache=True)
def _build(span_on, wall_on, blocked, pane_block, mover_block, cost, barrier, team, has_barriers, floor_plane,
           ceil_plane, height, moves, climb_on):
    """The graph (see Pathing): (open_at, dest, step, climb)."""
    floors, h, w = span_on.shape
    open_at = np.zeros((floors, h, w), np.bool_)
    for s in range(floors):
        for cy in range(h):
            for cx in range(w):
                open_at[s, cy, cx] = _open(span_on, wall_on, blocked, pane_block, mover_block, cost, barrier, team,
                                           has_barriers, floor_plane, ceil_plane, height, s, cx, cy)
    dest = np.full((floors, h, w, 8), -1, np.int32)
    step = np.zeros((floors, h, w, 8), np.int32)
    climb = np.zeros((floors, h, w, 8), np.bool_)
    for s in range(floors):
        for cy in range(h):
            for cx in range(w):
                if not open_at[s, cy, cx]:
                    continue
                for k in range(8):
                    dx, dy = moves[k, 0], moves[k, 1]
                    if dx != 0 and dy != 0:
                        # (both sides of a diagonal must be passable, and not a drop: no cutting corners, nor across
                        # the corner of a ledge or of the side of stairs; the straight moves are 0-3)
                        side_x = 0 if dx > 0 else 1
                        side_y = 2 if dy > 0 else 3
                        if dest[s, cy, cx, side_x] < 0 or dest[s, cy, cx, side_y] < 0:
                            continue
                        if climb[s, cy, cx, side_x] or climb[s, cy, cx, side_y]:
                            continue                        # (nor round the corner of a wall climbed)
                        if (_drops(floor_plane, s, cx, cy, dx, 0, dest[s, cy, cx, side_x])
                                or _drops(floor_plane, s, cx, cy, 0, dy, dest[s, cy, cx, side_y])):
                            continue
                    to = _land(span_on, wall_on, floor_plane, ceil_plane, height, open_at, s, cx, cy, dx, dy)
                    if to >= 0:
                        dest[s, cy, cx, k] = to
                        step[s, cy, cx, k] = moves[k, 2] + cost[to, cy + dy, cx + dx]   # (more through a barricade)
                    elif k < 4 and climb_on[s, cy, cx] != 0:
                        to = _climb(span_on, floor_plane, ceil_plane, height, open_at, s, cx, cy, dx, dy)
                        if to >= 0:
                            fx, tx = _edge(dx)
                            fy, ty = _edge(dy)
                            rise = (plane_z(floor_plane, to, cx + dx, cy + dy, tx, ty)
                                    - plane_z(floor_plane, s, cx, cy, fx, fy))
                            dest[s, cy, cx, k] = to
                            climb[s, cy, cx, k] = True
                            step[s, cy, cx, k] = (moves[k, 2] + int(math.ceil(rise * STRAIGHT))
                                                  + cost[to, cy + dy, cx + dx])
    return open_at, dest, step, climb


STRAIGHT_STEP = 0.05                            # cells between the points along a straight walk looked at


@njit(cache=True)
def _straight(dest, step, moves, s, ax, ay, bx, by, to_s):
    """Pathing.straight_walk, compiled: from floor s at (ax, ay), each cell the line to (bx, by) enters is a move out
    of the last (a diagonal where it crosses a corner) at no more than the move's own cost, and it ends on floor
    to_s of the cell of (bx, by)."""
    cx, cy = int(math.floor(ax)), int(math.floor(ay))
    n = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / STRAIGHT_STEP)))
    for i in range(1, n + 1):
        nx = int(math.floor(ax + (bx - ax) * i / n))
        ny = int(math.floor(ay + (by - ay) * i / n))
        if nx == cx and ny == cy:
            continue
        k = -1
        for m in range(8):
            if moves[m, 0] == nx - cx and moves[m, 1] == ny - cy:
                k = m
        if k < 0 or dest[s, cy, cx, k] < 0 or step[s, cy, cx, k] > moves[k, 2]:
            return False
        s, cx, cy = dest[s, cy, cx, k], nx, ny
    return s == to_s


@njit(cache=True)
def _search(open_at, dest, step, s, cx, cy, moves):
    """Pathing.search, compiled: from the target outwards, each place reached along a move into the place it came to."""
    floors, h, w = open_at.shape
    cost = np.full((floors, h, w), UNREACHABLE, np.int32)
    cost[s, cy, cx] = 0
    queue = [(0, s, cx, cy)]
    while queue:
        here_cost, qs, qx, qy = heapq.heappop(queue)
        if here_cost > cost[qs, qy, qx]:
            continue
        for k in range(8):
            fx, fy = qx - moves[k, 0], qy - moves[k, 1]     # the cell a move k would come from
            if not (0 <= fx < w and 0 <= fy < h):
                continue
            for fs in range(floors):
                if dest[fs, fy, fx, k] != qs:
                    continue
                total = here_cost + step[fs, fy, fx, k]
                if total < cost[fs, fy, fx]:
                    cost[fs, fy, fx] = total
                    heapq.heappush(queue, (total, fs, fx, fy))
    return cost
