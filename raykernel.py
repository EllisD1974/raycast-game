"""Raycasting core, compiled with numba. Pure numbers in, pixels out.

Every open cell has up to S vertical spans (open spaces, e.g. a lower and an upper floor).
For each screen column (in parallel) the ray walks cell by cell, carrying a small set of
*branches*: each branch is a span of the current cell plus the screen rows (window) still
visible through it. In every cell, for each branch:
  1. draw that span's floor and ceiling between where the ray enters and leaves the cell,
  2. compare the span's height range at the cell boundary with the spans of the next cell.
     Where ranges overlap the branch continues into that next span with a narrower window;
     where they don't, draw wall: a riser below a higher floor, the slab between two
     spans, the drop below a lower ceiling, or a full wall for a solid cell.
Spans of one cell never overlap in height, so the branches of a column occupy separate screen
rows and never fight over pixels. A column ends when it has no branches left or the ray is
too long. Floors/ceilings are planes (flat or sloped); 1/distance is linear in screen y
across a plane, which gives perspective-correct texturing without per-pixel ray casting.

This is the renderer for a level view, and for one tilted only a little (renderer.SHEAR_PITCH), where moving
the horizon up or down the screen looks the same as tilting. A camera tilted further is drawn by raytilt.py
instead (this method along lines through the vanishing point), because shifting a column only fakes tilting.

Transparent walls (fences, windows, glass) are cells the ray passes straight through. Each face the
ray passes is remembered, and after the column is drawn the faces are blended over it, farthest
first, using the texture's alpha channel. Floor and ceiling textures ignore alpha.

Span 0 of a cell is always below span 1. Array shapes: planes (S, H, W, 3), span_on and the
texture grids (S, H, W), wall_on (S, H, W: 1 where a wall fills that floor of the cell) and
wall_tex (H, W). wall_sides (H, W, 4, 3) is, for each side of a wall (north, east, south, west: see side_of),
the tile it shows of its own (-1: none, it shows what it otherwise would) and the world heights (from, to) that
tile covers; above and below, the side shows what it otherwise would. The tile is laid over what the side
would otherwise show, so where it is transparent that shows through (and partly transparent pixels mix).
"""
import math

import numpy as np
from numba import njit, prange

import kernel_cache

kernel_cache.check()                    # (before any kernel runs: a cache made from other source is emptied)

MIN_SHADE = 0.2
SIDE_SHADE = 0.7        # walls facing along y are darker than those facing along x
EPS = 1e-6
MAX_PANES = 24          # see-through wall faces remembered per screen column (the nearest ones)
MAX_BRANCHES = 32       # spans a column can see into at once (two slabs, one behind the other, already make 4)
MIN_ALPHA = 0.5 / 255.0  # a sprite pixel fainter than this would not change the picture, so it is skipped
SOFT_FADE = 0.6         # a soft sprite (a particle) taller than this share of the picture starts to fade out ...
SOFT_GONE = 1.2         # ... and is not drawn at all once it is this tall (see draw_sprites)
SOFT_HALF = 40.0        # a soft sprite more pixels tall than this is drawn at half size (draw_sprites, _soft_pass)


@njit(cache=True)
def plane_z(planes, s, cx, cy, fx, fy):
    """Height of span s's plane in cell (cx, cy) at local coordinates fx, fy in [0, 1]."""
    return planes[s, cy, cx, 0] + planes[s, cy, cx, 1] * fx + planes[s, cy, cx, 2] * fy


@njit(cache=True)
def _room_beyond(span_on, wall_on, floor_plane, ceil_plane, nx, ny, fx, fy, z_low, z_high):
    """True if cell (nx, ny) has an open room (on a floor no wall fills) between heights z_low and z_high, at
    (fx, fy) in it: a ray from a floor that a wall fills there can still see into it, over the wall's top (the top
    of stairs beside a higher floor's room over a wall)."""
    for k in range(span_on.shape[0]):
        if (span_on[k, ny, nx] != 0 and wall_on[k, ny, nx] == 0 and plane_z(floor_plane, k, nx, ny, fx, fy) < z_high
                and plane_z(ceil_plane, k, nx, ny, fx, fy) > z_low):
            return True
    return False


@njit(cache=True)
def _walled(wall_on, cx, cy):
    """True if a wall fills any floor of cell (cx, cy)."""
    for k in range(wall_on.shape[0]):
        if wall_on[k, cy, cx] != 0:
            return True
    return False


@njit(cache=True)
def _proj(z, t, eye_z, horizon, focal):
    """Screen row (float) of world height z at perpendicular distance t."""
    return horizon + (eye_z - z) / t * focal


@njit(cache=True)
def side_of(side, step_x, step_y):
    """Which side of the next cell (0 north, 1 east, 2 south, 3 west) a ray crossing into it meets: `side` is 0
    when it crossed a vertical grid line (moving `step_x` along x) and 1 for a horizontal one (`step_y`)."""
    if side == 0:
        return 3 if step_x > 0 else 1
    return 0 if step_y > 0 else 2


@njit(cache=True)
def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


@njit(cache=True)
def _shade(t, fog):
    s = 1.0 - t / fog
    return MIN_SHADE if s < MIN_SHADE else s


@njit(cache=True)
def _put(fb, x, r, textures, tex, tx, ty, shade):
    fb[x, r, 0] = np.uint8(textures[tex, ty, tx, 0] * shade)
    fb[x, r, 1] = np.uint8(textures[tex, ty, tx, 1] * shade)
    fb[x, r, 2] = np.uint8(textures[tex, ty, tx, 2] * shade)


@njit(cache=True)
def _wall(fb, zb, x, z_low, z_high, ytop, ybot, t, tx, tex, shade, eye_z, horizon, focal, textures):
    """Draw a vertical wall strip between two world heights, clipped to the window."""
    if z_high <= z_low:
        return
    tsize = textures.shape[1]
    r0 = max(int(math.ceil(_proj(z_high, t, eye_z, horizon, focal))), ytop)
    r1 = min(int(math.ceil(_proj(z_low, t, eye_z, horizon, focal))), ybot)
    for r in range(r0, r1):
        z = eye_z + (horizon - (r + 0.5)) * t / focal     # world height of this row
        ty = int(math.floor(-z * tsize)) & (tsize - 1)    # world-aligned, one repeat per unit
        _put(fb, x, r, textures, tex, tx, ty, shade)
        zb[x, r] = t


@njit(cache=True)
def _sky(fb, x, r0, r1, bg):
    """Rows r0..r1 of open sky (a ceiling of tile -1): the background, with nothing in the depth picture there."""
    for r in range(max(r0, 0), min(r1, fb.shape[1])):
        for c in range(3):
            fb[x, r, c] = bg[c]


@njit(cache=True)
def _wall_over(fb, zb, x, z_low, z_high, ytop, ybot, t, tx, tex, own, shade, eye_z, horizon, focal, textures):
    """A wall strip (see _wall) of tile `own` laid over tile `tex`: where `own` is transparent the wall shows
    through, and where it is partly transparent the two mix."""
    if z_high <= z_low:
        return
    tsize = textures.shape[1]
    r0 = max(int(math.ceil(_proj(z_high, t, eye_z, horizon, focal))), ytop)
    r1 = min(int(math.ceil(_proj(z_low, t, eye_z, horizon, focal))), ybot)
    for r in range(r0, r1):
        z = eye_z + (horizon - (r + 0.5)) * t / focal     # world height of this row
        ty = int(math.floor(-z * tsize)) & (tsize - 1)
        alpha = textures[own, ty, tx, 3]
        if alpha == 255:
            _put(fb, x, r, textures, own, tx, ty, shade)
        elif alpha == 0:
            _put(fb, x, r, textures, tex, tx, ty, shade)
        else:
            a = alpha / 255.0
            for c in range(3):
                fb[x, r, c] = np.uint8((textures[own, ty, tx, c] * a + textures[tex, ty, tx, c] * (1.0 - a)) * shade)
        zb[x, r] = t


@njit(cache=True)
def _wall_side(fb, zb, x, z_low, z_high, ytop, ybot, t, tx, tex, own, band_low, band_high, shade, eye_z, horizon,
               focal, textures):
    """A wall strip (see _wall) of texture `tex`, except between heights band_low and band_high, where the side's
    own tile `own` (-1: none) is laid over it (its transparent pixels show `tex`)."""
    if own < 0:
        _wall(fb, zb, x, z_low, z_high, ytop, ybot, t, tx, tex, shade, eye_z, horizon, focal, textures)
        return
    _wall(fb, zb, x, z_low, min(z_high, band_low), ytop, ybot, t, tx, tex, shade, eye_z, horizon, focal, textures)
    _wall_over(fb, zb, x, max(z_low, band_low), min(z_high, band_high), ytop, ybot, t, tx, tex, own, shade, eye_z,
               horizon, focal, textures)
    _wall(fb, zb, x, max(z_low, band_high), z_high, ytop, ybot, t, tx, tex, shade, eye_z, horizon, focal, textures)


@njit(cache=True)
def _surface(fb, zb, x, r0, r1, y_near, y_far, t0, t1, px, py, rdx, rdy, tex, textures, fog_dist):
    """Texture rows r0..r1 of a floor or ceiling that spans screen rows y_near..y_far."""
    tsize = textures.shape[1]
    tmask = tsize - 1
    inv0 = 1.0 / t0
    inv1 = 1.0 / t1
    span = y_far - y_near
    for r in range(r0, r1):
        u = (r + 0.5 - y_near) / span
        t = 1.0 / max(inv0 + (inv1 - inv0) * u, 1e-9)
        wx = px + rdx * t
        wy = py + rdy * t
        tx = int((wx - math.floor(wx)) * tsize) & tmask
        ty = int((wy - math.floor(wy)) * tsize) & tmask
        _put(fb, x, r, textures, tex, tx, ty, _shade(t, fog_dist))
        zb[x, r] = t


@njit(cache=True)
def _composite_panes(fb, zb, x, n, pane_t, pane_tx, pane_id, pane_zlo, pane_zhi, pane_shade,
                     pane_ytop, pane_ybot, textures, eye_z, horizon, focal):
    """Blend the see-through wall faces recorded for a column over what is already drawn.

    The ray walked past each pane (it could see through it), so by now the column holds
    everything behind the panes. They are laid on top from the farthest to the nearest, each
    only in the rows that were still visible when the ray reached it, so a pane never shows
    through a nearer opaque wall. Alpha 0 leaves the picture alone, 255 replaces it, and
    anything between mixes the texture with what is behind it (glass). Where it replaces it, the
    pane is what is seen there, so its distance goes in the depth buffer: a sprite behind solid
    boards is hidden by them."""
    tsize = textures.shape[1]
    for p in range(n - 1, -1, -1):
        t = pane_t[p]
        r0 = max(int(math.ceil(_proj(pane_zhi[p], t, eye_z, horizon, focal))), pane_ytop[p])
        r1 = min(int(math.ceil(_proj(pane_zlo[p], t, eye_z, horizon, focal))), pane_ybot[p])
        tex = pane_id[p]
        shade = pane_shade[p]
        for r in range(r0, r1):
            z = eye_z + (horizon - (r + 0.5)) * t / focal      # world height of this row
            ty = int(math.floor(-z * tsize)) & (tsize - 1)
            alpha = textures[tex, ty, pane_tx[p], 3]
            if alpha == 0:
                continue
            if alpha == 255:
                for c in range(3):
                    fb[x, r, c] = np.uint8(textures[tex, ty, pane_tx[p], c] * shade)
                zb[x, r] = min(zb[x, r], t)
            else:
                a = alpha / 255.0
                for c in range(3):
                    fb[x, r, c] = np.uint8(textures[tex, ty, pane_tx[p], c] * shade * a
                                           + fb[x, r, c] * (1.0 - a))


@njit(cache=True)
def _render_column(fb, zb, x, px, py, eye_z, eye_span, rdx, rdy, horizon, focal,
                   floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex, wall_sides,
                   floor_tex, ceil_tex,
                   textures, max_dist, fog_dist, bg):
    height = fb.shape[1]
    nspans = span_on.shape[0]
    mh, mw = wall_on.shape[1], wall_on.shape[2]
    tmask = textures.shape[1] - 1
    tsize = textures.shape[1]

    cx = int(math.floor(px))
    cy = int(math.floor(py))
    ddx = abs(1.0 / rdx) if rdx != 0.0 else 1e30
    ddy = abs(1.0 / rdy) if rdy != 0.0 else 1e30
    if rdx < 0.0:
        step_x, side_x = -1, (px - cx) * ddx
    else:
        step_x, side_x = 1, (cx + 1.0 - px) * ddx
    if rdy < 0.0:
        step_y, side_y = -1, (py - cy) * ddy
    else:
        step_y, side_y = 1, (cy + 1.0 - py) * ddy

    # Branches active in the current cell (span index and visible window), and for the next cell.
    cur_s = np.empty(MAX_BRANCHES, np.int64)
    cur_top = np.empty(MAX_BRANCHES, np.int64)
    cur_bot = np.empty(MAX_BRANCHES, np.int64)
    nxt_s = np.empty(MAX_BRANCHES, np.int64)
    nxt_top = np.empty(MAX_BRANCHES, np.int64)
    nxt_bot = np.empty(MAX_BRANCHES, np.int64)
    # See-through wall faces met by this ray, nearest first (see _composite_panes).
    pane_t = np.empty(MAX_PANES, np.float64)
    pane_tx = np.empty(MAX_PANES, np.int64)
    pane_id = np.empty(MAX_PANES, np.int64)
    pane_zlo = np.empty(MAX_PANES, np.float64)
    pane_zhi = np.empty(MAX_PANES, np.float64)
    pane_shade = np.empty(MAX_PANES, np.float64)
    pane_ytop = np.empty(MAX_PANES, np.int64)
    pane_ybot = np.empty(MAX_PANES, np.int64)
    n_panes = 0
    n_cur = 0
    if span_on[eye_span, cy, cx] != 0:
        cur_s[0], cur_top[0], cur_bot[0] = eye_span, 0, height
        n_cur = 1
    t0 = 1e-3

    while n_cur > 0:
        if side_x < side_y:
            t1 = side_x
            side_x += ddx
            nx, ny, side = cx + step_x, cy, 0
        else:
            t1 = side_y
            side_y += ddy
            nx, ny, side = cx, cy + step_y, 1
        if t1 > max_dist:
            break
        if t1 < t0 + 1e-6:
            # The viewer is exactly on a grid line and the ray leaves their cell straight away
            # (distance 0). Keep every cell's exit a hair past its entry, so nothing divides by 0.
            t1 = t0 + 1e-6

        # Where the ray crosses the cell, in local coordinates (same for every branch).
        e0x = _clamp01(px + rdx * t0 - cx)
        e0y = _clamp01(py + rdy * t0 - cy)
        e1x = _clamp01(px + rdx * t1 - cx)
        e1y = _clamp01(py + rdy * t1 - cy)
        nfx = _clamp01(px + rdx * t1 - nx)
        nfy = _clamp01(py + rdy * t1 - ny)

        # The wall face at the boundary: texture column and shading.
        if side == 0:
            wallx = py + rdy * t1
        else:
            wallx = px + rdx * t1
        wallx -= math.floor(wallx)
        if (side == 0 and rdx > 0.0) or (side == 1 and rdy < 0.0):
            wallx = 1.0 - wallx                         # keep texture orientation consistent
        wtx = int(wallx * tsize) & tmask
        shade = _shade(t1, fog_dist) * (1.0 if side == 0 else SIDE_SHADE)

        inside = 0 <= nx < mw and 0 <= ny < mh
        face = side_of(side, step_x, step_y)
        own = int(wall_sides[ny, nx, face, 0]) if inside else -1    # this wall side's own tile, and the heights it covers
        band_low = wall_sides[ny, nx, face, 1] if inside else 0.0
        band_high = wall_sides[ny, nx, face, 2] if inside else 0.0
        n_next = 0

        for b in range(n_cur):
            s = cur_s[b]
            ytop = cur_top[b]
            ybot = cur_bot[b]
            zf0 = plane_z(floor_plane, s, cx, cy, e0x, e0y)
            zf1 = plane_z(floor_plane, s, cx, cy, e1x, e1y)
            zc0 = plane_z(ceil_plane, s, cx, cy, e0x, e0y)
            zc1 = plane_z(ceil_plane, s, cx, cy, e1x, e1y)
            # A wall fills the cell only on the floors it was painted on; over its top a higher floor's room shows.
            walled_here = inside and wall_on[s, ny, nx] != 0
            next_solid = (not inside) or (walled_here and not _room_beyond(
                span_on, wall_on, floor_plane, ceil_plane, nx, ny, nfx, nfy, zf1, zc1))
            yf0 = _proj(zf0, t0, eye_z, horizon, focal)
            yf1 = _proj(zf1, t1, eye_z, horizon, focal)
            yc0 = _proj(zc0, t0, eye_z, horizon, focal)
            yc1 = _proj(zc1, t1, eye_z, horizon, focal)

            # floor: rows between the far edge (yf1) and the near edge (yf0)
            r0 = max(int(math.ceil(yf1)), ytop)
            r1 = min(int(math.ceil(yf0)), ybot)
            if r1 > r0:
                _surface(fb, zb, x, r0, r1, yf0, yf1, t0, t1, px, py, rdx, rdy,
                         floor_tex[s, cy, cx], textures, fog_dist)
            # ceiling: rows between the near edge (yc0) and the far edge (yc1)
            r0 = max(int(math.ceil(yc0)), ytop)
            r1 = min(int(math.ceil(yc1)), ybot)
            if r1 > r0 and ceil_tex[s, cy, cx] < 0:
                _sky(fb, x, r0, r1, bg)                         # open sky: no ceiling here
            elif r1 > r0:
                _surface(fb, zb, x, r0, r1, yc0, yc1, t0, t1, px, py, rdx, rdy,
                         ceil_tex[s, cy, cx], textures, fog_dist)

            # Boundary: this span covers heights zf1..zc1 at distance t1.
            if next_solid:
                wtex = wall_tex[ny, nx] if inside else 0
                _wall_side(fb, zb, x, zf1, zc1, ytop, ybot, t1, wtx, wtex, own, band_low, band_high, shade,
                           eye_z, horizon, focal, textures)
                continue

            cur = zf1                    # everything below `cur` is already accounted for
            tex_above = 0
            for k in range(nspans):      # spans of the next cell, lowest first
                if span_on[k, ny, nx] == 0 or wall_on[k, ny, nx] != 0:
                    continue
                zfn = plane_z(floor_plane, k, nx, ny, nfx, nfy)
                zcn = plane_z(ceil_plane, k, nx, ny, nfx, nfy)
                tex_above = ceil_tex[k, ny, nx]
                if zcn <= cur:
                    continue             # this span lies entirely below what is left
                if zfn > cur:            # solid below it: riser or slab side (or the wall under it), up to its floor
                    top = min(zfn, zc1)
                    _wall_side(fb, zb, x, cur, top, ytop, ybot, t1, wtx,
                               wall_tex[ny, nx] if walled_here else floor_tex[k, ny, nx], own, band_low,
                               band_high, shade, eye_z, horizon, focal, textures)
                    cur = top
                    if cur >= zc1:
                        break
                hi = min(zcn, zc1)
                if hi - cur > EPS:       # overlap: the ray continues into span k
                    if k == pane_floor[ny, nx] and pane_tex[ny, nx] >= 0 and n_panes < MAX_PANES:
                        # The next cell is a see-through wall: remember its face, over the heights
                        # the ray can reach up to the wall's top (a short wall can be seen over),
                        # and keep going. It is blended in at the end. Coming from another see-through
                        # cell, the face between them is inside the wall and only shows above that
                        # cell's top (a short pane beside a taller one).
                        face_top = min(hi, pane_top[ny, nx])
                        face_low = cur
                        if s == pane_floor[cy, cx] and pane_tex[cy, cx] >= 0:
                            face_low = max(cur, pane_top[cy, cx])
                        if face_top - face_low > EPS:
                            pane_t[n_panes], pane_tx[n_panes] = t1, wtx
                            pane_id[n_panes], pane_shade[n_panes] = pane_tex[ny, nx], shade
                            pane_zlo[n_panes], pane_zhi[n_panes] = face_low, face_top
                            pane_ytop[n_panes], pane_ybot[n_panes] = ytop, ybot
                            n_panes += 1
                    ntop = max(ytop, int(math.ceil(_proj(hi, t1, eye_z, horizon, focal))))
                    nbot = min(ybot, int(math.ceil(_proj(cur, t1, eye_z, horizon, focal))))
                    if ntop < nbot and n_next < MAX_BRANCHES:
                        nxt_s[n_next], nxt_top[n_next], nxt_bot[n_next] = k, ntop, nbot
                        n_next += 1
                    cur = hi
                if cur >= zc1:
                    break
            if cur < zc1:                # solid above the last span: the drop under a ceiling
                if inside and _walled(wall_on, nx, ny):      # a wall above this floor: its side shows
                    tex_above = wall_tex[ny, nx]
                if tex_above < 0:                           # above open sky there is only more sky
                    _sky(fb, x, max(int(math.ceil(_proj(zc1, t1, eye_z, horizon, focal))), ytop),
                         min(int(math.ceil(_proj(cur, t1, eye_z, horizon, focal))), ybot), bg)
                    continue
                _wall_side(fb, zb, x, cur, zc1, ytop, ybot, t1, wtx, tex_above, own, band_low, band_high, shade,
                           eye_z, horizon, focal, textures)

        for b in range(n_next):
            cur_s[b], cur_top[b], cur_bot[b] = nxt_s[b], nxt_top[b], nxt_bot[b]
        n_cur = n_next
        cx, cy = nx, ny
        t0 = t1

    for b in range(n_cur):               # rays that left the view distance with rows still open
        for r in range(cur_top[b], cur_bot[b]):
            for c in range(3):
                fb[x, r, c] = bg[c]

    _composite_panes(fb, zb, x, n_panes, pane_t, pane_tx, pane_id, pane_zlo, pane_zhi, pane_shade,
                     pane_ytop, pane_ybot, textures, eye_z, horizon, focal)


@njit(cache=True, parallel=True)
def render_scene_depth(fb, zb, px, py, eye_z, eye_span, dir_x, dir_y, plane_x, plane_y, horizon, focal,
                       floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex,
                       wall_sides, floor_tex,
                       ceil_tex, textures, max_dist, fog_dist, bg):
    """Fill `fb` (shape (W, H, 3) uint8) with the view from the given camera, and `zb` (W, H) with the
    perpendicular distance of what was drawn in each pixel (for sprites to hide behind it).

    `textures` is uint8 [tile, y, x, rgba]. pane_tex (H, W) is the tile index of a see-through
    wall in a cell, or -1 for every other cell; pane_top (H, W) the height it reaches, and pane_floor (H, W) the
    floor (span) it stands in: it shows only across that floor's room."""
    width = fb.shape[0]
    for x in prange(width):
        zb[x, :] = 1e9
        camera_x = 2.0 * (x + 0.5) / width - 1.0
        _render_column(fb, zb, x, px, py, eye_z, eye_span,
                       dir_x + plane_x * camera_x, dir_y + plane_y * camera_x,
                       horizon, focal, floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor,
                       wall_tex, wall_sides, floor_tex, ceil_tex, textures, max_dist, fog_dist, bg)


@njit(cache=True)
def render_scene(fb, px, py, eye_z, eye_span, dir_x, dir_y, plane_x, plane_y, horizon, focal,
                 floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex, wall_sides,
                 floor_tex, ceil_tex,
                 textures, max_dist, fog_dist, bg):
    """render_scene_depth without the depth picture, for callers that only want the walls."""
    zb = np.empty((fb.shape[0], fb.shape[1]), np.float32)
    render_scene_depth(fb, zb, px, py, eye_z, eye_span, dir_x, dir_y, plane_x, plane_y, horizon, focal,
                       floor_plane, ceil_plane, span_on, wall_on, pane_tex, pane_top, pane_floor, wall_tex,
                       wall_sides, floor_tex,
                       ceil_tex, textures, max_dist, fog_dist, bg)


@njit(cache=True, inline="always")
def _sprite_column(fb, zb, cover, opaque, x, i, tex, tx, ytop, ybot, depth, height, tsize, textures, sp_rows,
                   atlas_cols, alpha_of, sp_color, plain, lit, zs, track):
    """Draw texture column tx of sprite i in screen column x, between rows ytop and ybot, where it is nearer
    than what is drawn there and no sprite after it (cover[x, y] > i) is solid: with `opaque` only its solid pixels,
    marking them as covered by sprite i, else only its see-through ones (see draw_sprites). `tex` is the tile of its
    top row that column is in; a sprite sp_rows[i] tiles high
    goes on down the atlas (atlas_cols tiles a row) into the tiles under it. alpha_of[i] is how solid it is drawn,
    and plain[i] says its color matrix (sp_color[i]) leaves its colors as they are, so that is skipped. With `track`,
    each pixel it covers at least half is marked in zs as being at its depth (what stands in front of the soft sprites
    drawn at half size, see _soft_pass)."""
    tall = sp_rows[i] * tsize
    last = textures.shape[0] - 1
    scale = tall / (ybot - ytop)                             # texture rows per screen row
    solid = alpha_of[i] / 255.0
    lr, lg, lb = lit[i, 0], lit[i, 1], lit[i, 2]
    is_plain = plain[i]
    for r in range(max(0, int(math.ceil(ytop))), min(height, int(math.ceil(ybot)))):
        if depth >= zb[x, r]:
            continue
        covered = cover[x, r] > i
        if covered and not track:
            continue
        gy = min(tall - 1, int((r + 0.5 - ytop) * scale))
        t, ty = min(last, tex + (gy // tsize) * atlas_cols), gy % tsize
        alpha = textures[t, ty, tx, 3]
        if alpha == 0:
            continue
        a = alpha * solid
        if a < MIN_ALPHA or (a >= 1.0) != opaque:
            continue                                         # (too faint to change the pixel, or the other pass's)
        if track and a >= 0.5 and depth < zs[x, r]:
            zs[x, r] = depth
        if covered:
            continue                                         # (only marked in zs, as it would be if it were drawn)
        tr, tg, tb = (np.float64(textures[t, ty, tx, 0]), np.float64(textures[t, ty, tx, 1]),
                      np.float64(textures[t, ty, tx, 2]))
        if is_plain:
            cr, cg, cb = tr, tg, tb
        else:
            cr = min(255.0, max(0.0, sp_color[i, 0, 0] * tr + sp_color[i, 0, 1] * tg + sp_color[i, 0, 2] * tb
                                  + sp_color[i, 0, 3]))
            cg = min(255.0, max(0.0, sp_color[i, 1, 0] * tr + sp_color[i, 1, 1] * tg + sp_color[i, 1, 2] * tb
                                  + sp_color[i, 1, 3]))
            cb = min(255.0, max(0.0, sp_color[i, 2, 0] * tr + sp_color[i, 2, 1] * tg + sp_color[i, 2, 2] * tb
                                  + sp_color[i, 2, 3]))
        cr, cg, cb = min(255.0, cr * lr), min(255.0, cg * lg), min(255.0, cb * lb)
        if opaque:
            fb[x, r, 0], fb[x, r, 1], fb[x, r, 2] = np.uint8(cr), np.uint8(cg), np.uint8(cb)
            cover[x, r] = i
        else:
            keep = 1.0 - a
            fb[x, r, 0] = np.uint8(cr * a + fb[x, r, 0] * keep)
            fb[x, r, 1] = np.uint8(cg * a + fb[x, r, 1] * keep)
            fb[x, r, 2] = np.uint8(cb * a + fb[x, r, 2] * keep)


@njit(cache=True, inline="always")
def _sprite_rows(ahead, dz_top, dz_bot, cp, sp, horizon, focal):
    """(top row, bottom row) on screen of a sprite `ahead` cells away on the map, its top and bottom dz_top and
    dz_bot above the eye."""
    ytop = horizon - (dz_top * cp - ahead * sp) / max(ahead * cp + dz_top * sp, 0.05) * focal
    ybot = horizon - (dz_bot * cp - ahead * sp) / max(ahead * cp + dz_bot * sp, 0.05) * focal
    return ytop, ybot


@njit(cache=True, parallel=True)
def draw_sprites(fb, zb, px, py, eye_z, dir_x, dir_y, pitch, horizon, focal,
                 sp_x, sp_y, sp_z, sp_size, sp_tex, sp_spin, sp_face, sp_alpha, sp_lit, sp_glow, sp_color, ambient,
                 textures, max_dist, fog_dist, sp_cols, sp_rows, atlas_cols, sp_soft, sp_wide):
    """Draw flat sprites that always face the camera, over a picture already drawn by
    render_scene_depth (or raytilt.render_scene_tilt). The camera looks along (dir_x, dir_y),
    tilted up by `pitch` radians, with the middle of its view at screen row `horizon` (see
    raylight.apply_lights). The sprites must be sorted farthest first. sp_z is the height of a sprite's bottom, sp_size its height and width in world units. A sprite pixel shows only where it
    is nearer than what is already there (zb), so walls, ledges and floors hide it; texture alpha
    blends it (0 is see-through, 255 opaque). sp_spin is an angle in radians: the sprite turns around
    its vertical axis, so it narrows to a sliver edge-on and shows mirrored once it has turned its back.
    sp_alpha (0..1) makes the whole sprite that solid, on top of the texture's own alpha (particles fade).
    sp_color[i] is a 3 x 4 matrix the picture's (r, g, b, 1) is put through before lighting (the identity with a last
    column of 0 leaves it; particles use it for hue and tint, a mo-powa gun's last column turns even black purple).
    Lighting (see raylight.py): sp_lit[i] is the light (r, g, b) falling on sprite i and `ambient` how bright
    the map is without lights, so a sprite is its picture * (fog shade * ambient + light); sp_glow[i] (0..1) is
    how much it lights itself: a glowing sprite is never darker than that fraction of its own colors.
    sp_face[i] is NaN for a sprite that faces the camera. Otherwise the sprite is a flat picture hung on a wall,
    facing the map angle sp_face[i] (radians, 0 is +x): it is drawn in perspective where it is, narrowing as it
    is seen from the side, and not at all from behind. sp_wide[i] above 0 makes such a picture that wide (a thin
    wall's piece, a cell wide whatever its height), its picture stretched across it.
    A sprite can be a picture several tiles big: sp_cols[i] tiles across and sp_rows[i] down, sp_tex[i] being its
    top left tile in an atlas atlas_cols tiles wide. It is then sp_size[i] high and sp_cols / sp_rows times that
    wide.
    sp_soft[i] marks a soft sprite (a particle): one so near that it would fill more than SOFT_FADE of the picture's
    height fades out, and is gone at SOFT_GONE, so smoke in front of the camera neither blots out the view nor costs
    a whole screen of pixels for each puff; one more than SOFT_HALF pixels tall is drawn at half size (_soft_pass)."""
    width, height = fb.shape[0], fb.shape[1]
    tsize = textures.shape[1]
    cp, sp = math.cos(pitch), math.sin(pitch)
    n = sp_x.shape[0]
    # Where each sprite lands on the screen, worked out once: the columns it covers (col0 up to col1), its
    # left edge and width, its top and bottom rows, and how brightly it is drawn.
    col0 = np.zeros(n, np.int64)
    col1 = np.zeros(n, np.int64)                             # col1 <= col0: not drawn
    left = np.empty(n, np.float64)
    across_width = np.empty(n, np.float64)
    behind = np.empty(n, np.bool_)
    tops = np.empty(n, np.float64)
    bottoms = np.empty(n, np.float64)
    depths = np.empty(n, np.float64)
    lit = np.empty((n, 3), np.float64)
    alpha_of = np.empty(n, np.float64)                       # how solid each is drawn (soft ones fade up close)
    halved = np.zeros(n, np.bool_)                           # a big soft sprite: drawn at half size (_soft_pass)
    plain = np.empty(n, np.bool_)                            # its color matrix changes nothing
    # A picture on a wall: its left and right ends on the map, and 1 / their distance along the camera's axis.
    flat = np.zeros(n, np.bool_)
    ends = np.empty((n, 4), np.float64)
    inv_depth = np.empty((n, 2), np.float64)
    for i in prange(n):
        dx, dy = sp_x[i] - px, sp_y[i] - py
        ahead = dx * dir_x + dy * dir_y                      # distance along the view direction on the map
        right = -dx * dir_y + dy * dir_x
        dz_mid = sp_z[i] + sp_size[i] * 0.5 - eye_z
        dz_top = sp_z[i] + sp_size[i] - eye_z
        dz_bot = sp_z[i] - eye_z
        depth = ahead * cp + dz_mid * sp                     # distance along the camera's axis
        if depth < 0.05 or depth > max_dist:
            continue
        fade = 1.0
        if not math.isnan(sp_face[i]):
            nx, ny = math.cos(sp_face[i]), math.sin(sp_face[i])
            if -dx * nx - dy * ny <= 0.0:
                continue                                     # seen from behind (from inside the wall)
            half_w = sp_wide[i] * 0.5 if sp_wide[i] > 0.0 else sp_size[i] * sp_cols[i] / sp_rows[i] * 0.5
            lx, ly = sp_x[i] - half_w * ny, sp_y[i] + half_w * nx      # its left end, seen from in front
            rx, ry = sp_x[i] + half_w * ny, sp_y[i] - half_w * nx
            ahead_l = (lx - px) * dir_x + (ly - py) * dir_y
            ahead_r = (rx - px) * dir_x + (ry - py) * dir_y
            depth_l, depth_r = ahead_l * cp + dz_mid * sp, ahead_r * cp + dz_mid * sp
            if depth_l < 0.05 or depth_r < 0.05:
                continue                                     # (too close to the camera to draw)
            screen_l = width * 0.5 + (-(lx - px) * dir_y + (ly - py) * dir_x) / depth_l * focal
            screen_r = width * 0.5 + (-(rx - px) * dir_y + (ry - py) * dir_x) / depth_r * focal
            if screen_r - screen_l < 1e-6:
                continue
            col0[i] = int(math.ceil(max(-1.0, min(width + 1.0, screen_l - 0.5))))
            col1[i] = int(math.ceil(max(-1.0, min(width + 1.0, screen_r - 0.5))))
            flat[i] = True
            ends[i, 0], ends[i, 1], ends[i, 2], ends[i, 3] = lx, ly, rx, ry
            inv_depth[i, 0], inv_depth[i, 1] = 1.0 / depth_l, 1.0 / depth_r
            left[i], across_width[i] = screen_l, screen_r - screen_l
        else:
            center = width * 0.5 + right / depth * focal
            turn = math.cos(sp_spin[i])
            half = sp_size[i] * sp_cols[i] / sp_rows[i] * focal / depth * 0.5 * max(abs(turn), 0.03)
            ytop, ybot = _sprite_rows(ahead, dz_top, dz_bot, cp, sp, horizon, focal)
            if ybot <= ytop:
                continue
            if sp_soft[i] and ybot - ytop > SOFT_FADE * height:
                fade = (SOFT_GONE * height - (ybot - ytop)) / ((SOFT_GONE - SOFT_FADE) * height)
                if fade <= 0.0:
                    continue
            halved[i] = sp_soft[i] and ybot - ytop > SOFT_HALF
            # columns x with center - half <= x + 0.5 < center + half
            col0[i] = int(math.ceil(max(-1.0, min(width + 1.0, center - half - 0.5))))
            col1[i] = int(math.ceil(max(-1.0, min(width + 1.0, center + half - 0.5))))
            left[i], across_width[i], behind[i] = center - half, 2.0 * half, turn < 0.0
            tops[i], bottoms[i] = ytop, ybot
        alpha_of[i] = sp_alpha[i] * fade
        if alpha_of[i] < MIN_ALPHA:
            col1[i] = col0[i]                                # (nothing of it would show)
            continue
        is_plain = True
        for r in range(3):
            for c in range(4):
                if sp_color[i, r, c] != (1.0 if r == c else 0.0):
                    is_plain = False
        plain[i] = is_plain
        depths[i] = depth
        shade = _shade(depth, fog_dist)
        for c in range(3):
            lit[i, c] = max(shade * ambient + sp_lit[i, c], sp_glow[i])
    track = False
    for i in range(n):
        if halved[i] and col1[i] > col0[i]:
            track = True
    zs = zb.copy() if track else np.empty((1, 1), zb.dtype)     # the depth of the sprites drawn at full size too
    # Drawn in two passes, to the same picture as drawing them one after another, farthest first: their solid pixels
    # last first, each marking which sprite covers it (cover), so the pixels of the ones before that it hides are not
    # drawn at all (in a crowd, most of them); then their see-through pixels first first, where no later one is solid.
    cover = np.full(zb.shape, -1, np.int32)
    for x in prange(width):
        for p in range(2 * n):
            solid = p < n
            i = n - 1 - p if solid else p - n
            if x < col0[i] or x >= col1[i] or halved[i]:
                continue
            across = (x + 0.5 - left[i]) / across_width[i]
            if flat[i]:
                # Where along the picture this column looks (perspective-correct), and how near that is.
                k = across * inv_depth[i, 1] / ((1.0 - across) * inv_depth[i, 0] + across * inv_depth[i, 1])
                qx = ends[i, 0] + (ends[i, 2] - ends[i, 0]) * k
                qy = ends[i, 1] + (ends[i, 3] - ends[i, 1]) * k
                ahead = (qx - px) * dir_x + (qy - py) * dir_y
                ytop, ybot = _sprite_rows(ahead, sp_z[i] + sp_size[i] - eye_z, sp_z[i] - eye_z, cp, sp, horizon, focal)
                depth = ahead * cp + (sp_z[i] + sp_size[i] * 0.5 - eye_z) * sp
                gx = min(sp_cols[i] * tsize - 1, max(0, int(k * sp_cols[i] * tsize)))
            else:
                if behind[i]:
                    across = 1.0 - across                        # seen from behind
                gx = min(sp_cols[i] * tsize - 1, max(0, int(across * sp_cols[i] * tsize)))
                ytop, ybot, depth = tops[i], bottoms[i], depths[i]
            if ybot > ytop:
                _sprite_column(fb, zb, cover, solid, x, i, sp_tex[i] + gx // tsize, gx % tsize, ytop, ybot, depth,
                               height, tsize, textures, sp_rows, atlas_cols, alpha_of, sp_color, plain, lit, zs, track)
    if track:
        _soft_pass(fb, zs, halved, col0, col1, left, across_width, behind, tops, bottoms, depths, sp_tex, sp_cols,
                   sp_rows, atlas_cols, textures, alpha_of, sp_color, plain, lit)


@njit(cache=True, parallel=True)
def _soft_pass(fb, zs, halved, col0, col1, left, across_width, behind, tops, bottoms, depths, sp_tex, sp_cols, sp_rows,
               atlas_cols, textures, alpha_of, sp_color, plain, lit):
    """Draw the big soft sprites (halved[i]: particles a good part of the picture tall, see draw_sprites) at half the
    picture's size, then lay that over the picture. Such a sprite is soft and blurry anyway, and it is where nearly
    all the cost of a smoke or a fire goes: at half size it costs a quarter.

    They are put together farthest first into a half-size layer of color, how much of what is behind still shows
    through, and the nearest depth any of them is at. A half-size pixel is drawn where the sprite is nearer than the
    farthest of its four pixels (zs: the walls and the sprites drawn at full size); laid over the picture, each pixel
    nearer than all the soft sprites in that spot is left as it is, so the edges of what stands in front stay sharp."""
    width, height = fb.shape[0], fb.shape[1]
    hw, hh = (width + 1) // 2, (height + 1) // 2
    tsize = textures.shape[1]
    last = textures.shape[0] - 1
    n = halved.shape[0]
    color = np.zeros((hw, hh, 3), np.float64)
    through = np.ones((hw, hh), np.float64)
    nearest = np.full((hw, hh), np.inf)
    for hx in prange(hw):
        far = np.empty(hh, np.float64)                       # the farthest of the four pixels under each
        for hy in range(hh):
            d = 0.0
            for x in range(2 * hx, min(width, 2 * hx + 2)):
                for y in range(2 * hy, min(height, 2 * hy + 2)):
                    d = max(d, zs[x, y])
            far[hy] = d
        cx = 2 * hx + 1.0                                    # the middle of the half-size pixel, in the picture
        x = min(width - 1, 2 * hx)
        for i in range(n):
            if not halved[i] or x < col0[i] - 1 or x >= col1[i] + 1:
                continue
            across = (cx - left[i]) / across_width[i]
            if across < 0.0 or across >= 1.0:
                continue
            if behind[i]:
                across = 1.0 - across
            gx = min(sp_cols[i] * tsize - 1, max(0, int(across * sp_cols[i] * tsize)))
            tex, tx = sp_tex[i] + gx // tsize, gx % tsize
            ytop, ybot, depth = tops[i], bottoms[i], depths[i]
            tall = sp_rows[i] * tsize
            scale = tall / (ybot - ytop)
            solid = alpha_of[i] / 255.0
            for hy in range(max(0, int(math.ceil((ytop - 1.0) / 2.0))), min(hh, int(math.ceil((ybot - 1.0) / 2.0)))):
                if depth >= far[hy]:
                    continue
                gy = min(tall - 1, max(0, int((2 * hy + 1.0 - ytop) * scale)))
                t, ty = min(last, tex + (gy // tsize) * atlas_cols), gy % tsize
                alpha = textures[t, ty, tx, 3]
                if alpha == 0:
                    continue
                a = alpha * solid
                if a < MIN_ALPHA:
                    continue
                tr, tg, tb = (np.float64(textures[t, ty, tx, 0]), np.float64(textures[t, ty, tx, 1]),
                              np.float64(textures[t, ty, tx, 2]))
                if plain[i]:
                    cr, cg, cb = tr, tg, tb
                else:
                    cr = min(255.0, max(0.0, sp_color[i, 0, 0] * tr + sp_color[i, 0, 1] * tg + sp_color[i, 0, 2] * tb
                                          + sp_color[i, 0, 3]))
                    cg = min(255.0, max(0.0, sp_color[i, 1, 0] * tr + sp_color[i, 1, 1] * tg + sp_color[i, 1, 2] * tb
                                          + sp_color[i, 1, 3]))
                    cb = min(255.0, max(0.0, sp_color[i, 2, 0] * tr + sp_color[i, 2, 1] * tg + sp_color[i, 2, 2] * tb
                                          + sp_color[i, 2, 3]))
                keep = 1.0 - a
                color[hx, hy, 0] = min(255.0, cr * lit[i, 0]) * a + color[hx, hy, 0] * keep
                color[hx, hy, 1] = min(255.0, cg * lit[i, 1]) * a + color[hx, hy, 1] * keep
                color[hx, hy, 2] = min(255.0, cb * lit[i, 2]) * a + color[hx, hy, 2] * keep
                through[hx, hy] *= keep
                nearest[hx, hy] = min(nearest[hx, hy], depth)
    for x in prange(width):
        hx = x // 2
        for y in range(height):
            hy = y // 2
            show = through[hx, hy]
            if show >= 1.0 or zs[x, y] <= nearest[hx, hy]:
                continue
            for c in range(3):
                fb[x, y, c] = np.uint8(min(255.0, color[hx, hy, c] + fb[x, y, c] * show))
