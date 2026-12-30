"""A Level turned into numpy arrays: what the renderer and the physics read."""
import copy
import math

import numpy as np
from numba import njit

from constants import STEP_HEIGHT
from mapfile import BARRIER_SITES, CLIMB_SITE, SIDE_LAYERS, SIDES, SKY, grid_name, side_band
from raykernel import plane_z
from rails import RailMap

EPS = 1e-6
NO_TEAM = -1                        # (the team of a world that lets no barrier's team through, for point_open)
BARRIER_TILES = {1: 29, 2: 30}      # the see-through pane a barrier of team 1 / 2 is drawn with (atlas tile ids 30, 31)


class World:
    """Arrays for every floor of a level; the first axis of the per-floor arrays is the floor.

    A barrier (the site layer's BARRIER_SITES on the ground floor; spawn protection) lets only one team through: its
    players walk through it and its bullets fly through it, while it stops everyone and everything else like glass.
    for_team(team) is the world as that team's players and bullets meet it; the World itself (team None) is how
    everything else meets it (blasts, the bomb, particles), which no barrier lets through.

    Some cells change during a game (see close_cells, open_cells and set_blocks): a door closes a cell (on its floor,
    or on every floor) for everyone as a wall, and player_block / enemy_block stop only players or only enemies on
    one floor of a cell (a boarded-up window stops enemies until they break it, and never lets players through). for_enemies() is the
    world as enemies meet it. Every view shares the arrays, so a change shows in all of them, and `revision` counts
    the changes (for whatever caches what it worked out from the cells, such as pathing)."""

    def __init__(self, level, tile_count, transparent_tiles=None):
        """`transparent_tiles` is a boolean per atlas tile (see atlas.transparent_tiles): walls
        made from those tiles are see-through panes. None means no tile is transparent."""
        w, h, floors = level.width, level.height, level.floor_count
        self.width, self.height, self.floors = w, h, floors
        self.floor_plane = np.zeros((floors, h, w, 3), np.float32)
        self.ceil_plane = np.zeros((floors, h, w, 3), np.float32)
        self.span_on = np.zeros((floors, h, w), np.uint8)
        self.floor_tex = np.zeros((floors, h, w), np.int32)
        self.ceil_tex = np.zeros((floors, h, w), np.int32)

        def tile_index(grid):           # 1-based map ids -> 0-based atlas indices, clamped
            return np.clip(np.array(grid, np.int64) - 1, 0, tile_count - 1).astype(np.int32)

        for s in range(floors):
            planes, _problems = level.floor_planes(s)
            self.floor_plane[s] = np.array(planes, np.float32).reshape(h, w, 3)
            self.ceil_plane[s, :, :, 0] = np.array(level.grids[grid_name("ceil_h", s)], np.float32)
            self.span_on[s] = [[level.span_present(s, x, y) for x in range(w)] for y in range(h)]
            self.floor_tex[s] = tile_index(level.grids[grid_name("floor_tex", s)])
            ceiling = np.array(level.grids[grid_name("ceil_tex", s)])
            self.ceil_tex[s] = np.where(ceiling == SKY, -1, tile_index(ceiling))      # (-1: open sky)
        self.solid = (np.array(level.grids["walls"]) != 0).astype(np.uint8)   # what the renderer stops at
        self.wall_tex = tile_index(level.grids["walls"])
        # What each wall shows on its north, east, south and west side.
        sides = np.array([level.grids[name] for name in SIDE_LAYERS], np.int64).transpose(1, 2, 0)
        # (tile, from, to) per side: the atlas index of the side's own tile (-1: none), and the world heights
        # it covers (all of it unless a band was set). One array, so the renderers take one more argument, not two.
        self.wall_sides = np.empty((h, w, 4, 3), np.float32)
        self.wall_sides[..., 0] = np.where((sides > 0) & (self.solid[:, :, None] != 0), tile_index(sides), -1)
        self.wall_sides[..., 1], self.wall_sides[..., 2] = -1e9, 1e9
        for y, x, i in zip(*np.nonzero(self.wall_sides[..., 0] >= 0)):
            self.wall_sides[y, x, i, 1:] = side_band(level, x, y, SIDES[i])
        self.pane_tex = np.full((h, w), -1, np.int32)           # see-through wall tile per cell, or -1
        self.pane_top = np.full((h, w), 1e9, np.float32)        # how high that pane reaches (a short wall)
        self.pane_floor = np.zeros((h, w), np.int32)            # the floor that pane stands on (set_pane)
        self.pane_open = np.zeros((h, w), np.uint8)             # 1: that pane lets bullets through (set_pane)
        # Which floors of each cell a wall fills: a wall painted on one floor leaves the others open. The renderer,
        # span_at and pathing read this.
        masks = np.array(level.grids["wall_floors"], np.int64)
        lowest = np.array(level.grids["wall_floor"], np.int64)
        each = np.arange(floors)[:, None, None]
        # (an older map's wall, with no floors of its own, fills its lowest floor and every one above it)
        self.wall_on = ((self.solid[None] != 0) & np.where(masks == 0, each >= lowest, (masks >> each) & 1 != 0)
                        ).astype(np.uint8)
        self.blocked = self.wall_on.all(axis=0)                 # what the player cannot enter on any floor
        self.pane_block = np.zeros((h, w), np.uint8)            # 1: a see-through wall the player cannot walk through
        self.transparent_tiles = transparent_tiles
        transparent = np.zeros(tile_count, bool) if transparent_tiles is None else np.asarray(transparent_tiles, bool)
        self._add_transparent_walls(level, transparent)
        self._add_short_walls(level, transparent)
        self.blocked = self.blocked.astype(np.uint8)
        self._hang_upper_walls(level)
        self.team = None                                        # the team this world lets through barriers
        self._teams = {None: self}                              # team -> its for_team view (shared by all views)
        self.barrier = np.zeros((h, w), np.int32)               # the team a ground floor barrier lets through, or 0
        self._add_barriers(level, tile_count)
        self.has_barriers = bool(self.barrier.any())
        self.climb_on = np.zeros((floors, h, w), np.uint8)      # 1: enemies may climb up from that floor of the cell
        for s in range(floors):
            grid = level.grids.get(grid_name("site", s))
            if grid:
                self.climb_on[s] = np.array(grid, np.int64) == CLIMB_SITE
        self.enemies = False                                    # True in the for_enemies view
        self.player_block = np.zeros((floors, h, w), np.uint8)  # floors of cells players cannot enter (set_blocks)
        self.enemy_block = np.zeros((floors, h, w), np.uint8)   # the same for enemies
        self.light_occluder = self.wall_on[0].copy()            # walls on the ground floor stop light
        self.enemy_cost = np.zeros((floors, h, w), np.int32)    # extra cost of pathing through (set_cost)
        self.tile_count = tile_count
        self.extras = {}                                        # what a game mode keeps with the world (shared)
        self.revision = np.zeros(1, np.int64)                   # (an array so every view shares it)
        self.rails = RailMap(level, self)                       # thin walls: railings, fences (see rails.py)
        self._opened = {}                                       # (x, y) -> (what close_cells covered up there,
                                                                #   {floor (None: every floor): tile} closed there)

    def _add_barriers(self, level, tile_count):
        """Barriers on the ground floor: open cells that only their team gets through, drawn as a see-through pane
        of the team's color (when the atlas has that tile)."""
        for y, row in enumerate(level.grids.get(grid_name("site", 0), [])):
            for x, value in enumerate(row):
                team = BARRIER_SITES.get(value)
                if not team or not self.span_on[0, y, x] or self.wall_on[0, y, x]:
                    continue
                self.barrier[y, x] = team
                if self.pane_tex[y, x] < 0 and BARRIER_TILES[team] < tile_count:
                    self.pane_tex[y, x] = BARRIER_TILES[team]

    def for_team(self, team):
        """This world as the players and bullets of `team` meet it: its barriers let them through, the others' stop
        them. It shares every array with this one (nothing is copied but the team)."""
        view = self._teams.get(team)
        if view is None:
            view = copy.copy(self)
            view.team = team
            self._teams[team] = view
        return view

    def for_enemies(self):
        """This world as enemies meet it: enemy_block stops them instead of player_block. Barriers stop them as they
        stop everything that is not of the barrier's team."""
        view = self._teams.get("enemies")
        if view is None:
            view = copy.copy(self)
            view.team, view.enemies = None, True
            self._teams["enemies"] = view
        return view

    def close_cells(self, cells, tile, floor=None):
        """Close each (x, y) of `cells` with a wall of atlas tile `tile` on `floor` (None: filling every floor), as a
        door: nothing walks, shoots or sees through it there until open_cells opens it again. The floors above and
        below stay open; one closed above the ground hangs into the rooms below it, as a wall painted there does. A
        higher floor with no room in a cell has nothing there to close."""
        for x, y in cells:
            if not (0 <= x < self.width and 0 <= y < self.height):
                continue
            if floor is not None and not (0 <= floor < self.floors and (floor == 0 or self.span_on[floor, y, x])):
                continue
            entry = self._opened.get((x, y))
            if entry is None:
                entry = self._opened[(x, y)] = (
                    (self.solid[y, x], self.wall_tex[y, x], self.blocked[y, x], self.wall_on[:, y, x].copy(),
                     self.wall_sides[y, x].copy(), self.pane_tex[y, x], self.light_occluder[y, x],
                     self.ceil_plane[:, y, x].copy()), {})
            if floor in entry[1]:
                continue                    # (already closed there: keeps the tile it was closed with)
            entry[1][floor] = tile
            self._close_cell(x, y)
        self.revision[0] += 1

    def _close_cell(self, x, y):
        """Make cell (x, y) what the level made it, closed on each floor close_cells closed it on. Where the level has
        a wall of its own on another floor of the cell, that wall keeps its look: the door's tile shows on the sides
        of the cell only across the heights of the floors it closes."""
        saved, closed = self._opened[(x, y)]
        (self.solid[y, x], self.wall_tex[y, x], self.blocked[y, x], self.wall_on[:, y, x], self.wall_sides[y, x],
         self.pane_tex[y, x], self.light_occluder[y, x], self.ceil_plane[:, y, x]) = saved
        own = self.wall_on[:, y, x].copy()              # (the level's walls in the cell, on the floors no door closes)
        low, high, tile = math.inf, -math.inf, -1
        for floor, tile in closed.items():
            if floor is None:
                own[:] = 0
                low, high = -1e9, 1e9
            else:
                own[floor] = 0
                low = min(low, self.floor_plane[floor, y, x, 0])
                high = max(high, self.ceil_plane[floor, y, x, 0])
        for floor in closed:
            self.solid[y, x] = 1
            if floor is None:
                self.wall_on[:, y, x] = 1
            else:
                self.wall_on[floor, y, x] = 1
            if not floor:                   # (every floor, or the ground floor: its glass and light go too)
                self.pane_tex[y, x] = -1
                self.light_occluder[y, x] = 1
            if floor:                       # (on a higher floor: it hangs into the rooms below, down to its base)
                base = self.floor_plane[floor, y, x, 0]
                for s in range(floor):
                    if self.span_on[s, y, x] and not self.wall_on[s, y, x]:
                        bottom = self.floor_plane[s, y, x, 0] + 0.1
                        self.ceil_plane[s, y, x, 0] = min(self.ceil_plane[s, y, x, 0], max(base, bottom))
        if closed and own.any():            # a wall of the level's own above or below: the door's tile on its band
            self.wall_sides[y, x, :, 0] = tile
            self.wall_sides[y, x, :, 1], self.wall_sides[y, x, :, 2] = low, high
        elif closed:                        # the door is all the wall there is: the whole cell looks like it
            self.wall_tex[y, x] = tile
            self.wall_sides[y, x, :, 0] = -1
        self.blocked[y, x] = self.blocked[y, x] or self.wall_on[:, y, x].all()

    def open_cells(self, cells, floor=None):
        """Open cells close_cells closed on `floor` (None: those it closed on every floor): each is again what the
        level made it, but for any other floor of it still closed."""
        for x, y in cells:
            entry = self._opened.get((x, y))
            if entry is None or floor not in entry[1]:
                continue
            del entry[1][floor]
            self._close_cell(x, y)
            if not entry[1]:
                del self._opened[(x, y)]
        self.revision[0] += 1

    def rebuild_cells(self, level, cells):
        """Make each (x, y) of `cells` what `level` makes it (this world's level, changed: say with walls erased,
        Level.without_targets), as a World built from it would have it. A door closed over one of them stays closed
        over what the cell now is; a pane a game mode put there (set_pane: boards, a short door) stays."""
        fresh = World(level, self.tile_count, self.transparent_tiles)
        for x, y in cells:
            if not (0 <= x < self.width and 0 <= y < self.height):
                continue
            for name in ("floor_plane", "ceil_plane", "span_on", "floor_tex", "ceil_tex", "wall_on", "climb_on"):
                getattr(self, name)[:, y, x] = getattr(fresh, name)[:, y, x]
            for name in ("solid", "wall_tex", "wall_sides", "blocked", "pane_block", "barrier", "light_occluder"):
                getattr(self, name)[y, x] = getattr(fresh, name)[y, x]
            if self.pane_block[y, x] or fresh.pane_tex[y, x] >= 0 or self.pane_tex[y, x] < 0:
                self.pane_tex[y, x], self.pane_top[y, x] = fresh.pane_tex[y, x], fresh.pane_top[y, x]
            entry = self._opened.get((x, y))
            if entry is not None:                       # (closed by a door: closed over the new cell)
                self._opened[(x, y)] = (
                    (self.solid[y, x], self.wall_tex[y, x], self.blocked[y, x], self.wall_on[:, y, x].copy(),
                     self.wall_sides[y, x].copy(), self.pane_tex[y, x], self.light_occluder[y, x],
                     self.ceil_plane[:, y, x].copy()), entry[1])
                self._close_cell(x, y)
        self.has_barriers = bool(self.barrier.any())
        self.revision[0] += 1

    def is_closed(self, x, y, floor=None):
        """True if close_cells closed cell (x, y) (on `floor`, when given: on it alone or on every floor)."""
        entry = self._opened.get((x, y))
        return entry is not None and (floor is None or floor in entry[1] or None in entry[1])

    def set_blocks(self, cells, players=None, enemies=None, floor=0):
        """Stop (True) or let through (False) players and/or enemies on `floor` of each (x, y) of `cells`; None
        leaves that one as it is. Bullets, blasts and sight are not stopped."""
        for x, y in cells:
            if players is not None:
                self.player_block[floor, y, x] = players
            if enemies is not None:
                self.enemy_block[floor, y, x] = enemies
        self.revision[0] += 1

    def set_cost(self, cells, cost, floor=0):
        """Make finding the way for enemies through each (x, y) of `cells` on `floor` cost `cost` more (in
        pathing.STRAIGHT steps), and let it through even while enemy_block stops them there: something they can
        break (a boarded-up window), worth the detour only when the way round is longer."""
        for x, y in cells:
            self.enemy_cost[floor, y, x] = cost
        self.revision[0] += 1

    def path_cost(self, s, cx, cy):
        """The extra cost of pathing through floor s of (cx, cy) for this world's movers (only enemies have any)."""
        return int(self.enemy_cost[s, cy, cx]) if self.enemies else 0

    def set_pane(self, x, y, tile, top, shoot_through=False, floor=0):
        """Show a see-through pane of atlas tile `tile` in open cell (x, y) of `floor` (its room there), from that
        floor up to height `top`, or none (tile -1). It stops bullets (and sight, and blasts) on that floor below its
        top, like glass, unless shoot_through; walking is up to set_blocks."""
        self.pane_tex[y, x] = tile if 0 <= tile < self.tile_count else -1
        self.pane_top[y, x] = top
        self.pane_open[y, x] = shoot_through
        self.pane_floor[y, x] = floor

    def mover_blocked(self, s, cx, cy):
        """True if set_blocks stops this world's movers (players, or enemies in the for_enemies view) on floor `s`
        of cell (cx, cy)."""
        return bool((self.enemy_block if self.enemies else self.player_block)[s, cy, cx])

    def barred(self, cx, cy):
        """True if a barrier in cell (cx, cy) stops this world's team."""
        team = self.barrier[cy, cx]
        return bool(team) and team != self.team

    def _hang_upper_walls(self, level):
        """A wall on a higher floor has its base at that floor's floor height. The rooms below it
        stay open but their ceiling stops at that base, so the wall is seen hanging from the
        ceiling instead of vanishing above it.

        The wall's top is the ceiling height stored for it on its own floor (0, or not above the
        base, means full height). A wall shorter than the rooms beside it on that floor becomes a
        raised block there: its floor is the wall's top, so you can see over it and see its top."""
        for y, x in zip(*np.nonzero(self.wall_on[1:].any(axis=0))):
            f = level.wall_floor(x, y)
            below = [s for s in range(f) if self.span_on[s, y, x]]
            open_to = self.ceil_plane[below[-1], y, x, 0] if below else 0.0    # the room's ceiling, before the wall hangs in it
            for g in range(1, self.floors):         # each run of walled floors that starts above the ground
                if not self.wall_on[g, y, x] or self.wall_on[g - 1, y, x]:
                    continue
                base = level.grids[grid_name("floor_h", g)][y][x]
                for s in range(g):
                    if self.span_on[s, y, x]:
                        low = self.floor_plane[s, y, x, 0] + 0.1
                        self.ceil_plane[s, y, x, 0] = min(self.ceil_plane[s, y, x, 0], max(base, low))
            top = level.upper_wall_top(x, y) if f else None
            if top is not None:
                self.wall_on[f, y, x] = 0
                self.solid[y, x] = self.wall_on[:, y, x].any()
                self.blocked[y, x] = 0
                self.span_on[f, y, x] = 1
                self.floor_plane[f, y, x] = (top, 0.0, 0.0)
                above = level.upper_wall_ceiling(x, y)
                self.ceil_plane[f, y, x] = (max(open_to if above is None else above, top + 0.1), 0.0, 0.0)
                self.floor_tex[f, y, x] = self.wall_tex[y, x]

    def _add_transparent_walls(self, level, transparent):
        """A wall made from a tile with transparent pixels is a see-through pane: the renderer
        looks straight through the cell (it has the floor and ceiling of an open cell, with the
        wall drawn across its face and blended using the texture's alpha), while the player is
        still blocked, as by a fence or a window. It is as tall as the wall's height says (a short
        glass wall can be seen over) but always blocks the player completely: you can neither
        walk through nor hop over a pane."""
        for y in range(level.height):
            for x in range(level.width):
                if not level.walls[y][x] or level.wall_floor(x, y) or not transparent[self.wall_tex[y, x]]:
                    continue
                floor = level.wall_base(x, y)               # the pane stands on the floor beside it
                ceiling = max(level.wall_ceiling(x, y), floor + 0.1)
                top = level.short_wall_top(x, y)       # (a transparent wall is never an upper-floor one)
                self.wall_on[:, y, x] = 0                    # (a ground wall: every floor of the cell is open)
                self.solid[y, x] = self.wall_on[:, y, x].any()
                self.pane_block[y, x] = 1
                self.span_on[0, y, x] = 1
                self.floor_plane[0, y, x] = (floor, 0.0, 0.0)
                self.ceil_plane[0, y, x] = (ceiling, 0.0, 0.0)
                self.pane_tex[y, x] = self.wall_tex[y, x]
                if top is not None:
                    self.pane_top[y, x] = top

    def _add_short_walls(self, level, transparent):
        """A wall shorter than its room is not solid: it becomes a raised block on the ground
        floor, with the wall's own texture on its sides and top. Nothing else needs to know about
        short walls: you can see over one and see its top, you cannot walk through it (it is taller
        than a step), you can climb or hop onto a low one, and it has no room above it.
        (See-through walls are handled by _add_transparent_walls, not here.)"""
        for y in range(level.height):
            for x in range(level.width):
                top = level.short_wall_top(x, y)
                if top is None or level.wall_floor(x, y) or transparent[self.wall_tex[y, x]]:
                    continue
                self.wall_on[:, y, x] = 0                    # (a ground wall: every floor of the cell is open)
                self.solid[y, x] = self.wall_on[:, y, x].any()
                self.blocked[y, x] = 0
                self.span_on[0, y, x] = 1
                self.floor_plane[0, y, x] = (top, 0.0, 0.0)
                self.ceil_plane[0, y, x] = (level.wall_ceiling(x, y), 0.0, 0.0)
                self.floor_tex[0, y, x] = self.wall_tex[y, x]       # the top and the sides look like the wall

    def point_open(self, x, y, z):
        """True if the point is in open space: inside the height range of some floor's room at that spot,
        and not inside see-through glass (which stops bullets as it stops the player)."""
        cx, cy = math.floor(x), math.floor(y)
        if not (0 <= cx < self.width and 0 <= cy < self.height):
            return False
        if self.barrier[cy, cx]:
            if self.barred(cx, cy) and z < plane_z(self.ceil_plane, 0, cx, cy, x - cx, y - cy):
                return False                    # (a barrier fills the ground floor's room, not the floors above)
        elif self.pane_tex[cy, cx] >= 0 and z < self.pane_top[cy, cx] and not self.pane_open[cy, cx] and (
                not self.pane_floor[cy, cx] or z >= self.floor_of(int(self.pane_floor[cy, cx]), x, y)):
            return False                        # (a pane above the ground floor fills its own floor's room only)
        fx, fy = x - cx, y - cy
        for s in range(self.floors):
            if self.span_on[s, cy, cx] and not self.wall_on[s, cy, cx] and plane_z(self.floor_plane, s, cx, cy, fx, fy) <= z \
                    < plane_z(self.ceil_plane, s, cx, cy, fx, fy):
                return True
        return False

    def open_arrays(self):
        """What the compiled point_open (this module's) takes after the point, for this world, or None when this one's
        point_open has been replaced by something else (then only it says what is open)."""
        if "point_open" in vars(self):
            return None
        return (self.floor_plane, self.ceil_plane, self.span_on, self.wall_on, self.barrier, self.pane_tex,
                self.pane_top, self.pane_floor, self.pane_open, NO_TEAM if self.team is None else int(self.team))

    def line_clear(self, a, b, step=0.1):
        """True if nothing solid is between points a and b (x, y, z): every sample along the line, `step`
        apart, is open space. Walls, glass, floors and ceilings all block it, as they block bullets."""
        arrays = self.open_arrays()
        if arrays is not None:
            return line_clear(float(a[0]), float(a[1]), float(a[2]), float(b[0]), float(b[1]), float(b[2]),
                              float(step), *arrays)
        dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        steps = max(1, math.ceil(math.sqrt(dx * dx + dy * dy + dz * dz) / step))
        return all(self.point_open(a[0] + dx * i / steps, a[1] + dy * i / steps, a[2] + dz * i / steps)
                   for i in range(1, steps))

    def is_blocked(self, cx, cy):
        return not (0 <= cx < self.width and 0 <= cy < self.height) or bool(self.blocked[cy, cx])

    def floor_of(self, s, x, y):
        cx, cy = math.floor(x), math.floor(y)
        return float(plane_z(self.floor_plane, s, cx, cy, x - cx, y - cy))

    def ceil_of(self, s, x, y):
        cx, cy = math.floor(x), math.floor(y)
        return float(plane_z(self.ceil_plane, s, cx, cy, x - cx, y - cy))

    def eye_span(self, x, y, eye_z, span):
        """The floor to draw the view from for an eye at (x, y, eye_z) on floor `span`. That is `span` itself when
        the cell has a room on it, but a camera drawn between two steps of the game is moved back toward where it
        was while its floor is not, and just past an edge between two floors at the same height (a roof walked
        onto from a room) the cell it is drawn in can lack it: then it is the floor whose room holds the eye, or
        failing that the one nearest it. The renderers draw nothing at all from a floor the cell has no room on."""
        cx, cy = math.floor(x), math.floor(y)
        if not (0 <= cx < self.width and 0 <= cy < self.height):
            return span
        if 0 <= span < self.floors and self.span_on[span, cy, cx]:
            return span
        best, gap = span, math.inf
        for s in range(self.floors):
            if not self.span_on[s, cy, cx]:
                continue
            floor, ceiling = self.floor_of(s, x, y), self.ceil_of(s, x, y)
            off = 0.0 if floor <= eye_z < ceiling else min(abs(eye_z - floor), abs(eye_z - ceiling))
            if off < gap:
                best, gap = s, off
        return best

    def span_at(self, x, y, z, current=None, grounded=True):
        """The floor (span index) a player with feet at height z stands on at (x, y), or -1 if
        the cell is blocked or every floor there is too high to step onto.

        A floor is reachable if it is no more than a step above z. Among the reachable floors
        the player keeps `current` (the floor they were on) as long as it is still there and
        does not fall away by more than a step; otherwise they take the highest floor that
        continues at about their height, and only if there is none do they drop to the highest
        reachable floor below. Staying on your own floor is what lets you walk down a ramp
        that has another floor's room overhead, and step off a ledge onto the floor below.
        While airborne (grounded False) a point belongs to the floor whose room contains the
        player's feet, preferring `current` if it does. Sticking to the floor under the player's
        center would be wrong over a hole in one floor: the far side of the hole would then be
        judged against the floor below, whose ceiling there is inside the slab the player is
        jumping onto, and the jump would be stopped dead.

        A barrier that does not let this world's team through blocks the ground floor of its cell (only)."""
        return span_at(float(x), float(y), float(z), -1 if current is None else int(current), bool(grounded),
                       *self.move_arrays())

    def move_arrays(self):
        """What the compiled span_at and can_stand take after the point, for this world (its movers: players, or
        enemies in the for_enemies view)."""
        return (self.blocked, self.wall_on, self.span_on, self.floor_plane, self.ceil_plane, self.barrier,
                NO_TEAM if self.team is None else int(self.team), bool(self.has_barriers), self.pane_block,
                self.enemy_block if self.enemies else self.player_block)

    def span_at_slowly(self, x, y, z, current=None, grounded=True):
        """span_at as it was worked out before it was compiled (what the compiled one is checked against)."""
        s = self._span_at(x, y, z, current, grounded)
        if s == 0 and self.has_barriers and self.barred(math.floor(x), math.floor(y)):
            return -1
        if s == 0 and self.pane_block[math.floor(y), math.floor(x)]:
            return -1                   # (glass on the ground floor only: the floors above it are open)
        if s >= 0 and self.mover_blocked(s, math.floor(x), math.floor(y)):
            return -1
        return s

    def onto_wall_top(self, s, current, x, y, z):
        """A wall fills floor `current` of the cell at (x, y): the mover (feet at z) may only go onto a higher
        floor there at about their height, which stands on the wall's top (the top of stairs beside a higher
        floor's room over a wall), never under it into the wall."""
        return s > current and self.floor_of(s, x, y) >= z - STEP_HEIGHT - EPS

    def _span_at(self, x, y, z, current=None, grounded=True):
        cx, cy = math.floor(x), math.floor(y)
        if self.is_blocked(cx, cy):
            return -1
        if current is not None and 0 <= current < self.floors and self.wall_on[current, cy, cx]:
            s = self._span_at(x, y, z, None, grounded)
            return s if self.onto_wall_top(s, current, x, y, z) else -1
        reach = [s for s in range(self.span_on.shape[0] - 1, -1, -1)
                 if self.span_on[s, cy, cx] and self.floor_of(s, x, y) <= z + STEP_HEIGHT + EPS]
        if not reach:
            return -1
        if not grounded:
            inside = [s for s in reach
                      if self.floor_of(s, x, y) - EPS <= z < self.ceil_of(s, x, y)]
            if current in inside:
                return current
            if inside:
                return inside[0]
            return current if current in reach else reach[0]
        if current in reach and self.floor_of(current, x, y) >= z - STEP_HEIGHT - EPS:
            return current
        continuing = [s for s in reach if self.floor_of(s, x, y) >= z - STEP_HEIGHT - EPS]
        return continuing[0] if continuing else reach[0]

    def floor_z(self, x, y, z=0.0, current=None, grounded=True):
        """Floor height under a player at height z; +inf where there is nowhere to stand."""
        s = self.span_at(x, y, z, current, grounded)
        return math.inf if s < 0 else self.floor_of(s, x, y)

    def ceil_z(self, x, y, z=0.0, current=None, grounded=True):
        """Ceiling height above a player at height z; -inf where blocked."""
        s = self.span_at(x, y, z, current, grounded)
        return -math.inf if s < 0 else self.ceil_of(s, x, y)


@njit(cache=True)
def point_open(x, y, z, floor_plane, ceil_plane, span_on, wall_on, barrier, pane_tex, pane_top, pane_floor, pane_open,
               team):
    """World.point_open, compiled: True if (x, y, z) is in open space. The rest are the world's arrays and its team
    (NO_TEAM for none: every barrier stops it), as World.open_arrays gives them."""
    floors, h, w = span_on.shape
    cx, cy = int(math.floor(x)), int(math.floor(y))
    if not (0 <= cx < w and 0 <= cy < h):
        return False
    fx, fy = x - cx, y - cy
    if barrier[cy, cx] != 0:
        if barrier[cy, cx] != team and z < plane_z(ceil_plane, 0, cx, cy, fx, fy):
            return False                    # (a barrier fills the ground floor's room, not the floors above)
    elif pane_tex[cy, cx] >= 0 and z < pane_top[cy, cx] and pane_open[cy, cx] == 0 and (
            pane_floor[cy, cx] == 0 or z >= plane_z(floor_plane, pane_floor[cy, cx], cx, cy, fx, fy)):
        return False
    for s in range(floors):
        if span_on[s, cy, cx] != 0 and wall_on[s, cy, cx] == 0 and plane_z(floor_plane, s, cx, cy, fx, fy) <= z \
                < plane_z(ceil_plane, s, cx, cy, fx, fy):
            return True
    return False


@njit(cache=True)
def line_clear(ax, ay, az, bx, by, bz, step, floor_plane, ceil_plane, span_on, wall_on, barrier, pane_tex, pane_top,
               pane_floor, pane_open, team):
    """World.line_clear, compiled (the same points looked at)."""
    dx, dy, dz = bx - ax, by - ay, bz - az
    steps = max(1, int(math.ceil(math.sqrt(dx * dx + dy * dy + dz * dz) / step)))
    for i in range(1, steps):
        if not point_open(ax + dx * i / steps, ay + dy * i / steps, az + dz * i / steps, floor_plane, ceil_plane,
                          span_on, wall_on, barrier, pane_tex, pane_top, pane_floor, pane_open, team):
            return False
    return True


@njit(cache=True)
def span_at(x, y, z, current, grounded, blocked, wall_on, span_on, floor_plane, ceil_plane, barrier, team, has_barriers,
            pane_block, mover_block):
    """World.span_at, compiled (`current` -1 for none; the rest as World.move_arrays gives them)."""
    floors, h, w = span_on.shape
    cx, cy = int(math.floor(x)), int(math.floor(y))
    if not (0 <= cx < w and 0 <= cy < h) or blocked[cy, cx] != 0:
        return -1
    walled = 0 <= current < floors and wall_on[current, cy, cx] != 0     # a wall fills the cell on this floor
    fx, fy = x - cx, y - cy
    first = -1                          # the highest floor in reach
    keep = False                        # `current` is in reach (and, grounded, does not fall away)
    continuing = -1                     # grounded: the highest in reach about at the feet' height
    inside = -1                         # airborne: the highest whose room holds the feet
    inside_current = False
    for s in range(floors - 1, -1, -1):
        if span_on[s, cy, cx] == 0:
            continue
        floor = plane_z(floor_plane, s, cx, cy, fx, fy)
        if floor > z + STEP_HEIGHT + EPS:
            continue
        if first < 0:
            first = s
        if grounded:
            if floor >= z - STEP_HEIGHT - EPS:
                if s == current:
                    keep = True
                if continuing < 0:
                    continuing = s
        else:
            if s == current:
                keep = True
            if floor - EPS <= z < plane_z(ceil_plane, s, cx, cy, fx, fy):
                if s == current:
                    inside_current = True
                if inside < 0:
                    inside = s
    if first < 0:
        return -1
    if walled:                          # only onto a higher floor about at the feet: the wall's top (onto_wall_top)
        s = continuing if grounded else (inside if inside >= 0 else first)
        if s <= current or plane_z(floor_plane, s, cx, cy, fx, fy) < z - STEP_HEIGHT - EPS:
            return -1
    elif grounded:
        s = current if keep else (continuing if continuing >= 0 else first)
    elif inside_current:
        s = current
    elif inside >= 0:
        s = inside
    else:
        s = current if keep else first
    if s == 0 and has_barriers and barrier[cy, cx] != 0 and barrier[cy, cx] != team:
        return -1
    if s == 0 and pane_block[cy, cx] != 0:
        return -1                       # (glass on the ground floor only: the floors above it are open)
    if s >= 0 and mover_block[s, cy, cx] != 0:
        return -1
    return s
