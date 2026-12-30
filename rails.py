"""Thin walls while the game runs: railings, fences, glass screens (mapfile.RailKind and Rail). No pygame.

A World keeps its level's railing pieces in RailMap: where each stands (from what height to what height), which of
them bullets pass, and the pictures to draw. A piece is drawn as two flat pictures back to back on its edge (each
seen from its own side only), a cell wide and as tall as its type says. Pieces of a type that touch end to end on a
floor are one railing: seen from either side, its left end shows the type's left tile, its right end the right one,
and every piece between them one of its middle tiles.

What a railing stops: a body (a player or an enemy, an upright box) cannot move to where it would overlap a piece
taller than a step above its feet (RailMap.stops); enemies' pathing does not cross one (RailMap.block_moves); and a
bullet or a swing that crosses a piece that is not shoot-through stops there (RailMap.crossing).
"""
import math

import numpy as np

from constants import PLAYER_RADIUS, STEP_HEIGHT

EPS = 1e-6
H, V = 0, 1                                     # the arrays' second index: a piece along x ("h") or along y ("v")
DIAGONALS = {(1, 1): 4, (-1, 1): 5, (1, -1): 6, (-1, -1): 7}     # pathing.MOVES' index of each diagonal move


def piece_tiles(level, floor_rails):
    """{(x, y, side): (tile seen from the side the piece's "+" facing looks at, tile seen from the other side)} of
    the pieces of one floor (`floor_rails`, a list of Rail). See the module's description: the left and right ends of
    a railing are those of its pieces with an end no other piece of its type touches."""
    count = {}
    for rail in floor_rails:
        for end in rail.ends():
            count[(rail.kind, end)] = count.get((rail.kind, end), 0) + 1
    out = {}
    for rail in floor_rails:
        kind = level.rail_kind_named(rail.kind)
        if kind is None:
            continue
        a, b = rail.ends()
        free_a, free_b = count[(rail.kind, a)] == 1, count[(rail.kind, b)] == 1
        middle = kind.tile_at(rail.x, rail.y, rail.side)

        def seen(left_free, right_free):
            return kind.left if left_free else kind.right if right_free else middle
        # Facing +y (south) or +x (east): its left end is end a for "h" (west), end b for "v" (south).
        if rail.side == "h":
            out[(rail.x, rail.y, rail.side)] = (seen(free_a, free_b), seen(free_b, free_a))
        else:
            out[(rail.x, rail.y, rail.side)] = (seen(free_b, free_a), seen(free_a, free_b))
    return out


class RailMap:
    """The railing pieces of one World (see the module's description)."""

    def __init__(self, level, world):
        floors, h, w = world.floors, world.height, world.width
        # [floor, y, x, H or V] -> the heights a piece stands between, nan for none; and whether bullets pass it
        self.bottom = np.full((floors, h + 1, w + 1, 2), np.nan)
        self.top = np.full((floors, h + 1, w + 1, 2), np.nan)
        self.shoot_through = np.zeros((floors, h + 1, w + 1, 2), np.bool_)
        self.near = np.zeros((h, w), np.bool_)          # cells with a piece on one of their edges
        self.sprites = []                               # the pictures (renderer.Renderer.draw's sprite tuples)
        self.count = 0
        by_floor = {}
        for rail in level.rails:
            if rail.floor < floors and level.rail_kind_named(rail.kind) is not None:
                by_floor.setdefault(rail.floor, []).append(rail)
        for s, rails in by_floor.items():
            tiles = piece_tiles(level, rails)
            for rail in rails:
                self._add(level, world, s, rail, tiles[(rail.x, rail.y, rail.side)])

    def _add(self, level, world, s, rail, tiles):
        kind = level.rail_kind_named(rail.kind)
        x, y, along = rail.x, rail.y, H if rail.side == "h" else V
        # the cells on either side, and the point in the middle of the edge
        cells = ((x, y - 1), (x, y)) if along == H else ((x - 1, y), (x, y))
        mx, my = (x + 0.5, float(y)) if along == H else (float(x), y + 0.5)
        floors = [world.floor_of(s, min(max(mx, cx + EPS), cx + 1 - EPS), min(max(my, cy + EPS), cy + 1 - EPS))
                  for cx, cy in cells
                  if 0 <= cx < world.width and 0 <= cy < world.height and world.span_on[s, cy, cx]
                  and not world.wall_on[s, cy, cx]]
        if not floors:
            return                                      # (no floor beside it to stand on)
        bottom = max(floors)
        self.bottom[s, y, x, along], self.top[s, y, x, along] = bottom, bottom + kind.height
        self.shoot_through[s, y, x, along] = kind.shoot_through
        for cx, cy in cells:
            if 0 <= cx < world.width and 0 <= cy < world.height:
                self.near[cy, cx] = True
        self.count += 1
        ahead, behind = tiles
        facing = math.pi / 2 if along == H else 0.0     # (south, or east: the "+" side)
        for tile, angle in ((ahead, facing), (behind, facing + math.pi)):
            self.sprites.append((mx, my, bottom, kind.height, tile, 0.0, 1.0, 0.0, None, angle, (1, 1), 1.0))

    # ------------------------------------------------------------------ bodies

    def overlaps(self, x, y, z, height, radius=PLAYER_RADIUS):
        """True if an upright box `radius` either side of (x, y), from z up `height`, overlaps a piece standing more
        than a step above z (one no taller than that is stepped over)."""
        h, w = self.near.shape
        x0, x1, y0, y1 = x - radius, x + radius, y - radius, y + radius
        if not any(self.near[cy, cx] for cy in range(max(0, math.floor(y0)), min(h, math.floor(y1) + 1))
                   for cx in range(max(0, math.floor(x0)), min(w, math.floor(x1) + 1))):
            return False
        floors = self.bottom.shape[0]
        for line in range(math.floor(y0) + 1, math.ceil(y1)):       # pieces along x on the lines across the box
            for cx in range(max(0, math.floor(x0)), min(w, math.floor(x1) + 1)):
                if 0 <= line <= h and cx + 1 > x0 and cx < x1 and self._stands(floors, line, cx, H, z, height):
                    return True
        for line in range(math.floor(x0) + 1, math.ceil(x1)):       # ... and along y on the lines down it
            for cy in range(max(0, math.floor(y0)), min(h, math.floor(y1) + 1)):
                if 0 <= line <= w and cy + 1 > y0 and cy < y1 and self._stands(floors, cy, line, V, z, height):
                    return True
        return False

    def _stands(self, floors, y, x, along, z, height):
        for s in range(floors):
            top = self.top[s, y, x, along]
            if top == top and top > z + STEP_HEIGHT + EPS and self.bottom[s, y, x, along] < z + height:
                return True
        return False

    def stops(self, body, x, y, height):
        """True if a railing stops `body` (a physics.Player or an enemy's body) moving to (x, y): it would overlap a
        piece there it does not overlap where it is (so a body a railing was put over can still get out)."""
        radius = getattr(body, "radius", PLAYER_RADIUS)
        return self.overlaps(x, y, body.z, height, radius) and not self.overlaps(body.x, body.y, body.z, height, radius)

    # ------------------------------------------------------------------ shots

    def crossing(self, a, b):
        """The share (0 to 1) of the way along the straight line from point a to point b (x, y, z each) at which it
        first crosses a piece bullets do not pass, or None if it crosses none."""
        (x0, y0, z0), (x1, y1, z1) = a, b
        floors = self.bottom.shape[0]
        h, w = self.near.shape
        best = None
        for along, start, end, other0, other1 in ((V, x0, x1, y0, y1), (H, y0, y1, x0, x1)):
            if abs(end - start) < EPS:
                continue
            low, high = sorted((start, end))
            for line in range(math.floor(low + EPS) + 1, math.ceil(high - EPS)):
                t = (line - start) / (end - start)
                if best is not None and t >= best:
                    continue
                other = other0 + (other1 - other0) * t
                cell = math.floor(other)
                z = z0 + (z1 - z0) * t
                y, x = (cell, line) if along == V else (line, cell)
                if not (0 <= x <= w and 0 <= y <= h):
                    continue
                for s in range(floors):
                    top = self.top[s, y, x, along]
                    if (top == top and not self.shoot_through[s, y, x, along]
                            and self.bottom[s, y, x, along] - EPS <= z <= top + EPS):
                        best = t
                        break
        return best

    # ------------------------------------------------------------------ pathing

    def block_moves(self, dest, height):
        """Take the moves that cross a piece out of a pathing graph (pathing.Pathing's dest, [floor, y, x, move]: -1
        for no move) for bodies `height` tall: the straight move across it either way, and every diagonal through
        either of its ends (a body cannot squeeze round the end of a railing on a diagonal)."""
        floors, h, w = dest.shape[0], dest.shape[1], dest.shape[2]

        def drop(s, cx, cy, k):
            if 0 <= cx < w and 0 <= cy < h:
                dest[s, cy, cx, k] = -1

        def corner(s, px, py):
            for (dx, dy), k in DIAGONALS.items():
                drop(s, px - (1 if dx > 0 else 0), py - (1 if dy > 0 else 0), k)

        for s, y, x, along in zip(*np.nonzero(self.top == self.top)):
            if s >= floors or self.top[s, y, x, along] - self.bottom[s, y, x, along] <= STEP_HEIGHT + EPS:
                continue                                # (stepped over)
            s, y, x = int(s), int(y), int(x)
            if along == H:
                drop(s, x, y - 1, 2)                    # (south, from the cell above it)
                drop(s, x, y, 3)                        # (north, from the cell below it)
                corner(s, x, y)
                corner(s, x + 1, y)
            else:
                drop(s, x - 1, y, 0)                    # (east, from the cell left of it)
                drop(s, x, y, 1)
                corner(s, x, y)
                corner(s, x, y + 1)
        return dest
