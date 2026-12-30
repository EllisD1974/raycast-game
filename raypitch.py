"""Renderer for a camera that is tilted up or down: one real 3D ray per pixel.

The game draws tilted views with raytilt.py, which is faster and gives the same picture to within half a pixel;
this one is the exact picture it is checked against.

raykernel.py draws a column at a time and fakes looking up and down by sliding the picture (a
shear). That is right when the camera is level and increasingly wrong as it tilts: wall edges stay
vertical instead of leaning, and floors and ceilings stretch. This file draws the same world with the
camera really rotated, so it looks right all the way to straight up and straight down.

Each pixel has a ray (dx, dy, dz) from the eye. It walks the map one cell at a time exactly like the
column renderer, but because it is a single ray it is always inside one span (open space) of the
current cell, with one question to answer per cell:
  - does it hit this span's floor or ceiling before it leaves the cell? (both are planes, flat or
    sloped, so the height of the ray above them changes linearly: a single division finds the hit)
  - if not, which span of the next cell does it enter at the boundary? If it is inside one, carry on
    there; if it is in solid material (a wall, a riser, the slab between floors, a drop under a
    lower ceiling) it hits a wall face and the pixel is that face's texture.
See-through walls are remembered along the way and blended over the result, farthest first.

Rays are scaled so that their distance t is the depth along the camera's viewing axis. That is the
same meaning of "distance" the column renderer uses, so fog, shading and the depth picture that
sprites hide behind agree between the two.

Most of a big open map is empty air, and a ray climbing gently or looking out over a high place would otherwise
walk it one cell at a time. skip_blocks() sums the map up in SKIP_BLOCK x SKIP_BLOCK blocks of cells: for each span,
the highest floor and lowest ceiling anywhere in a block whose cells are all plain open space on that span (no
walls, no panes). A ray that is between those two heights where it enters a block and where it would leave it
cannot hit anything inside, so it jumps straight to the block's edge.
"""
import math

import numpy as np
from numba import njit, prange

from raykernel import MAX_PANES, SIDE_SHADE, _clamp01, _shade, _walled, plane_z, side_of

SKIP_BLOCK = 4          # cells along each side of a block that rays can jump across (see skip_blocks)


def skip_blocks(floor_plane, ceil_plane, span_on, wall_on, pane_tex):
    """float64 [2, span, block row, block column]: [0] the highest floor and [1] the lowest ceiling of span s anywhere
    in each SKIP_BLOCK x SKIP_BLOCK block of cells, sloped planes included. A block where any cell is not open on
    span s (the span missing, a wall, a pane, or off the map) has floor +inf and ceiling -inf: never skipped."""
    spans, h, w = span_on.shape
    b = SKIP_BLOCK
    bh, bw = -(-h // b), -(-w // b)
    a, sx, sy = (floor_plane[..., i].astype(np.float64) for i in range(3))
    top = a + np.maximum(sx, 0.0) + np.maximum(sy, 0.0)                 # a plane's highest corner in its cell
    a, sx, sy = (ceil_plane[..., i].astype(np.float64) for i in range(3))
    low = a + np.minimum(sx, 0.0) + np.minimum(sy, 0.0)                 # and lowest
    closed = (span_on == 0) | (wall_on != 0) | (pane_tex[None] >= 0)
    floor = np.full((spans, bh * b, bw * b), np.inf)
    ceil = np.full((spans, bh * b, bw * b), -np.inf)
    floor[:, :h, :w] = np.where(closed, np.inf, top)
    ceil[:, :h, :w] = np.where(closed, -np.inf, low)
    return np.stack((floor.reshape(spans, bh, b, bw, b).max(axis=(2, 4)),
                     ceil.reshape(spans, bh, b, bw, b).min(axis=(2, 4))))


@njit(cache=True)
def _fetch(textures, tex, tx, ty, shade):
    """Color of a texel with fog shading applied."""
    return (textures[tex, ty, tx, 0] * shade, textures[tex, ty, tx, 1] * shade, textures[tex, ty, tx, 2] * shade)


@njit(cache=True)
def _wall_ty(z, tsize):
    """Texture row for a wall at world height z: world-aligned, one repeat per unit (as in the column renderer)."""
    return int(math.floor(-z * tsize)) & (tsize - 1)


@njit(cache=True)
def _fetch_over(textures, tex, own, tx, ty, shade):
    """Color of a texel of tile `tex`, with tile `own` laid over it (-1: none) by its alpha, fog shading applied."""
    if own < 0:
        return _fetch(textures, tex, tx, ty, shade)
    a = textures[own, ty, tx, 3] / 255.0
    return ((textures[own, ty, tx, 0] * a + textures[tex, ty, tx, 0] * (1.0 - a)) * shade,
            (textures[own, ty, tx, 1] * a + textures[tex, ty, tx, 1] * (1.0 - a)) * shade,
            (textures[own, ty, tx, 2] * a + textures[tex, ty, tx, 2] * (1.0 - a)) * shade)


@njit(cache=True)
def _own_tile(wall_sides, x, y, face, z):
    """The tile side `face` of the wall at (x, y) shows of its own at height z, or -1 for none there."""
    if wall_sides[y, x, face, 0] >= 0 and wall_sides[y, x, face, 1] <= z < wall_sides[y, x, face, 2]:
        return int(wall_sides[y, x, face, 0])
    return -1


@njit(cache=True, inline="always")
def _trace_pixel(fb, zb, x, y, px, py, eye_z, eye_span, dx, dy, dz,
                 floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex, wall_sides,
                 floor_tex, ceil_tex,
                 textures, max_dist, fog_dist, bg, blocks, pane_f, pane_i):
    nspans = span_on.shape[0]
    mh, mw = wall_on.shape[1], wall_on.shape[2]
    tsize = textures.shape[1]
    tmask = tsize - 1
    cx = int(math.floor(px))
    cy = int(math.floor(py))
    ddx = abs(1.0 / dx) if abs(dx) > 1e-12 else 1e30
    ddy = abs(1.0 / dy) if abs(dy) > 1e-12 else 1e30
    if dx < 0.0:
        step_x, side_x = -1, (px - cx) * ddx
    else:
        step_x, side_x = 1, (cx + 1.0 - px) * ddx
    if dy < 0.0:
        step_y, side_y = -1, (py - cy) * ddy
    else:
        step_y, side_y = 1, (cy + 1.0 - py) * ddy

    red, green, blue = float(bg[0]), float(bg[1]), float(bg[2])
    depth = 1e9
    n_panes = 0
    if not (0 <= cx < mw and 0 <= cy < mh) or span_on[eye_span, cy, cx] == 0:
        fb[x, y, 0], fb[x, y, 1], fb[x, y, 2] = np.uint8(red), np.uint8(green), np.uint8(blue)
        zb[x, y] = depth
        return
    s = eye_span
    t0 = 1e-3
    last_bx = last_by = -1                                          # the block the ray last tried to jump across
    while True:
        bx, by = cx // SKIP_BLOCK, cy // SKIP_BLOCK
        if bx != last_bx or by != last_by:
            # Just into a new block: jump across it if the ray stays clear of its floors and ceilings all the way.
            last_bx, last_by = bx, by
            lo, hi = blocks[0, s, by, bx], blocks[1, s, by, bx]
            z0 = eye_z + dz * t0
            if lo < z0 and z0 < hi:
                tbx = ((bx + 1) * SKIP_BLOCK - px) * ddx if step_x > 0 else (px - bx * SKIP_BLOCK) * ddx
                tby = ((by + 1) * SKIP_BLOCK - py) * ddy if step_y > 0 else (py - by * SKIP_BLOCK) * ddy
                te = min(tbx, tby)
                ze = eye_z + dz * min(te, max_dist)
                if te > t0 and lo < ze and ze < hi:
                    if te >= max_dist:
                        break                                       # nothing in the rest of the view distance
                    # Carry on from the block's last cell along the ray, about to leave it.
                    if tbx <= tby:
                        cx = (bx + 1) * SKIP_BLOCK - 1 if step_x > 0 else bx * SKIP_BLOCK
                        cy = min(max(int(math.floor(py + dy * te)), by * SKIP_BLOCK), (by + 1) * SKIP_BLOCK - 1)
                    else:
                        cy = (by + 1) * SKIP_BLOCK - 1 if step_y > 0 else by * SKIP_BLOCK
                        cx = min(max(int(math.floor(px + dx * te)), bx * SKIP_BLOCK), (bx + 1) * SKIP_BLOCK - 1)
                    side_x = (cx + 1.0 - px) * ddx if step_x > 0 else (px - cx) * ddx
                    side_y = (cy + 1.0 - py) * ddy if step_y > 0 else (py - cy) * ddy
                    t0 = te
        if side_x < side_y:
            t1 = side_x
            side_x += ddx
            nx, ny, side = cx + step_x, cy, 0
        else:
            t1 = side_y
            side_y += ddy
            nx, ny, side = cx, cy + step_y, 1
        if t1 < t0 + 1e-9:
            t1 = t0 + 1e-9
        t1c = min(t1, max_dist)

        e0x = _clamp01(px + dx * t0 - cx)
        e0y = _clamp01(py + dy * t0 - cy)
        e1x = _clamp01(px + dx * t1c - cx)
        e1y = _clamp01(py + dy * t1c - cy)
        z0 = eye_z + dz * t0
        z1 = eye_z + dz * t1c
        g1 = z1 - plane_z(floor_plane, s, cx, cy, e1x, e1y)          # height above the floor where it leaves
        h1 = plane_z(ceil_plane, s, cx, cy, e1x, e1y) - z1           # height below the ceiling

        hit_floor = g1 < 0.0
        hit_ceil = h1 < 0.0
        t_floor = t_ceil = 1e30
        if hit_floor:
            g0 = z0 - plane_z(floor_plane, s, cx, cy, e0x, e0y)      # (worked out only when it is needed)
            t_floor = t0 if g0 <= 0.0 else t0 + (t1c - t0) * g0 / (g0 - g1)
        if hit_ceil:
            h0 = plane_z(ceil_plane, s, cx, cy, e0x, e0y) - z0
            t_ceil = t0 if h0 <= 0.0 else t0 + (t1c - t0) * h0 / (h0 - h1)
        if hit_floor or hit_ceil:
            on_floor = t_floor <= t_ceil
            t = t_floor if on_floor else t_ceil
            wx = px + dx * t
            wy = py + dy * t
            tx = int((wx - math.floor(wx)) * tsize) & tmask
            ty = int((wy - math.floor(wy)) * tsize) & tmask
            tex = floor_tex[s, cy, cx] if on_floor else ceil_tex[s, cy, cx]
            if tex < 0:                                             # open sky: no ceiling here
                break                                               # (the background, at no depth)
            shade = _shade(t, fog_dist)
            red, green, blue = _fetch(textures, tex, tx, ty, shade)
            depth = t
            break
        if t1 > max_dist:
            break                                                   # nothing hit within the view distance

        # The ray leaves the cell at t1 with height z1, inside this span. What is on the other side?
        if side == 0:
            wallx = py + dy * t1
        else:
            wallx = px + dx * t1
        wallx -= math.floor(wallx)
        if (side == 0 and dx > 0.0) or (side == 1 and dy < 0.0):
            wallx = 1.0 - wallx
        wtx = int(wallx * tsize) & tmask
        shade = _shade(t1, fog_dist) * (1.0 if side == 0 else SIDE_SHADE)
        inside = 0 <= nx < mw and 0 <= ny < mh
        own = _own_tile(wall_sides, nx, ny, side_of(side, step_x, step_y), z1) if inside else -1
        nfx = _clamp01(px + dx * t1 - nx)
        nfy = _clamp01(py + dy * t1 - ny)
        found = -1
        for k in range(nspans if inside else 0):
            if span_on[k, ny, nx] == 0 or wall_on[k, ny, nx] != 0:
                continue
            zfn = plane_z(floor_plane, k, nx, ny, nfx, nfy)
            zcn = plane_z(ceil_plane, k, nx, ny, nfx, nfy)
            if zfn - 1e-7 <= z1 < zcn:
                found = k
                break
        # A wall fills this floor of the next cell: it is what the ray meets, unless it goes over the wall's top
        # into a higher floor's room there.
        if (not inside) or (wall_on[s, ny, nx] != 0 and found < 0):
            tex = wall_tex[ny, nx] if inside else 0
            red, green, blue = _fetch_over(textures, tex, own, wtx, _wall_ty(z1, tsize), shade)
            depth = t1
            break
        if found < 0:
            # Solid material between the spans: a riser under a higher floor (drawn with that floor's
            # texture), the slab between floors, or the drop under a lower ceiling.
            tex = 0
            below_a_floor = False
            for k in range(nspans):
                if span_on[k, ny, nx] == 0:
                    continue
                tex = ceil_tex[k, ny, nx]
                if plane_z(floor_plane, k, nx, ny, nfx, nfy) > z1:
                    tex = floor_tex[k, ny, nx]
                    below_a_floor = True
                    break
            if (not below_a_floor) and _walled(wall_on, nx, ny):
                tex = wall_tex[ny, nx]                              # a wall hanging above the room below
            if tex < 0:
                break                                               # above open sky there is only more sky
            red, green, blue = _fetch_over(textures, tex, own, wtx, _wall_ty(z1, tsize), shade)
            depth = t1
            break
        # (the face between two panes on one floor is inside them)
        inside_panes = s == pane_floor[cy, cx] and pane_tex[cy, cx] >= 0 and z1 < pane_top[cy, cx]
        if (found == pane_floor[ny, nx] and pane_tex[ny, nx] >= 0 and z1 < pane_top[ny, nx] and not inside_panes
                and n_panes < MAX_PANES):
            pane_f[0, n_panes], pane_f[1, n_panes] = t1, shade
            pane_i[0, n_panes], pane_i[1, n_panes], pane_i[2, n_panes] = wtx, _wall_ty(z1, tsize), pane_tex[ny, nx]
            n_panes += 1
        s = found
        cx, cy = nx, ny
        t0 = t1

    # Blend the see-through faces the ray went through over what it finally hit, farthest first.
    for p in range(n_panes - 1, -1, -1):
        alpha = textures[pane_i[2, p], pane_i[1, p], pane_i[0, p], 3]
        if alpha == 0:
            continue
        a = alpha / 255.0
        pr, pg, pb = _fetch(textures, pane_i[2, p], pane_i[0, p], pane_i[1, p], pane_f[1, p])
        red, green, blue = pr * a + red * (1.0 - a), pg * a + green * (1.0 - a), pb * a + blue * (1.0 - a)
    fb[x, y, 0], fb[x, y, 1], fb[x, y, 2] = np.uint8(red), np.uint8(green), np.uint8(blue)
    zb[x, y] = depth


@njit(cache=True, parallel=True)
def render_scene_pitch(fb, zb, px, py, eye_z, eye_span, dir_x, dir_y, pitch, focal,
                       floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex,
                       wall_sides, floor_tex,
                       ceil_tex, textures, max_dist, fog_dist, bg, blocks):
    """Fill `fb` (W, H, 3) and `zb` (W, H) for a camera looking along (dir_x, dir_y) tilted up by `pitch`
    radians (negative looks down), with `focal` the focal length in pixels. `blocks` is skip_blocks() of the same
    map."""
    width, height = fb.shape[0], fb.shape[1]
    cp, sp = math.cos(pitch), math.sin(pitch)
    fx, fy, fz = dir_x * cp, dir_y * cp, sp                  # where the camera looks
    rx, ry = -dir_y, dir_x                                   # to the right of the picture
    ux, uy, uz = -dir_x * sp, -dir_y * sp, cp                # up the picture
    for x in prange(width):
        pane_f = np.empty((2, MAX_PANES), np.float64)       # see-through faces met by a ray: distance, shading
        pane_i = np.empty((3, MAX_PANES), np.int64)         # and texture column, row and tile
        u = (x + 0.5 - width * 0.5) / focal
        for y in range(height):
            v = (height * 0.5 - (y + 0.5)) / focal
            _trace_pixel(fb, zb, x, y, px, py, eye_z, eye_span,
                         fx + u * rx + v * ux, fy + u * ry + v * uy, fz + v * uz,
                         floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex,
                         wall_sides, floor_tex,
                         ceil_tex, textures, max_dist, fog_dist, bg, blocks, pane_f, pane_i)
