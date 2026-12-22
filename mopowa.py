"""The look of a gun punched by the mo-powa-baby o punch (an item with the "punch" effect): turned purple, unless the
gun has a mo-powa picture of its own, and glowing with its glow effect (mapfile.Glow; see Level.glow_for). The stats
are mapfile.Gun.powered(). No pygame: the sprites go to renderer.Renderer.draw and hud.py turns the first person
picture purple with tint_pixels and draws its glow.

The colors are 12 numbers, three rows of (r, g, b, add): each channel of a picture's color is that row's r, g and b
times the color's own plus `add` (so even a black picture comes out purple), as renderer.Renderer.draw takes them.
A gun's or item's own colors (its Color setting: picture_color) go through the same kind of matrix, and a glow's
halo is what glow_sprites draws round any gun or item."""
import math
from functools import lru_cache

import numpy as np

from particles import IDENTITY, effect_color

POWA_COLOR = (150, 60, 230)          # the purple a punched gun is turned toward
TINT_MIX = 0.75                      # how far toward it (0: its own colors, 1: all purple, light and dark kept)
TINT_DARK = 0.45                     # how purple the black of a picture becomes, as a fraction of POWA_COLOR
HALO_ALPHA = 0.6                     # the glow behind a held gun is this solid at a glow's full strength (thinner
                                     # than the first person one, which is soft at its edge)
HALO_BEHIND = 0.01                   # ... and this many cells further from the viewer, so it is drawn first
LUMA = (0.299, 0.587, 0.114)


def tint_matrix(color, mix):
    """The sprite color (12 numbers) that turns a picture `mix` (0..1) of the way toward `color` (r, g, b), its light
    and dark kept (its black becomes a dark shade of the color)."""
    rows = []
    for c, value in enumerate(color):
        rows += [(1.0 - mix) * (c == j) + mix * 1.6 * value / 255.0 * LUMA[j] for j in range(3)]
        rows.append(mix * TINT_DARK * value)
    return tuple(rows)


TINT = tint_matrix(POWA_COLOR, TINT_MIX)


@lru_cache(maxsize=64)
def powa_tint(color=None):
    """The sprite color a punched gun's pictures are turned by: toward `color` (r, g, b: its mo-powa level's tint,
    mapfile.PunchLevel), or the purple (TINT) for None."""
    return TINT if color is None else tint_matrix(tuple(color), TINT_MIX)


def held_glow(level, state):
    """The Glow the gun of GunState `state` shows (None for none or no gun): its mo-powa level's, else the map's
    (Level.glow_of)."""
    if state is None:
        return None
    if state.powered and state.powa_glow:
        return level.own_glow(state.powa_glow)
    return level.glow_of(state.gun, state.powered)


def rows(color):
    """A sprite color as 12 numbers (three rows of r, g, b, add) from those or from a 3 x 3 matrix (9 numbers)."""
    if len(color) == 12:
        return tuple(color)
    return tuple(color[0:3]) + (0.0,) + tuple(color[3:6]) + (0.0,) + tuple(color[6:9]) + (0.0,)


def then(first, second):
    """The sprite color that puts a picture through `first` and then `second` (either None for neither)."""
    if first is None or second is None:
        return second if first is None else first
    a, b = np.array(rows(first)).reshape(3, 4), np.array(rows(second)).reshape(3, 4)
    out = np.hstack([b[:, :3] @ a[:, :3], b[:, :3] @ a[:, 3:] + b[:, 3:]])
    return tuple(float(v) for v in out.ravel())


def picture_color(thing):
    """The sprite color of a gun's or item's own Color setting (a hue shift or an RGB tint, as a particle effect's),
    or None for its original colors."""
    if thing is None:
        return None
    matrix = effect_color(thing)
    return None if matrix == IDENTITY else matrix


def halo_color(glow):
    """The sprite color (12 numbers) that draws a picture all in `glow`'s color: its halo."""
    return (0.0, 0.0, 0.0, float(glow.r), 0.0, 0.0, 0.0, float(glow.g), 0.0, 0.0, 0.0, float(glow.b))


def tint_pixels(rgb, tint=TINT):
    """`rgb` (an array [..., 3] of 0..255) turned by the sprite color `tint` (purple: TINT), as uint8."""
    matrix = np.array(rows(tint), np.float64).reshape(3, 4)
    out = rgb.astype(np.float64) @ matrix[:, :3].T + matrix[:, 3]
    return np.clip(out, 0.0, 255.0).astype(np.uint8)


def powa_sprites(sprite, gun, viewer_angle=None, glow=None, clock=0.0, color=None):
    """[sprite] of a gun held by a player (game.held_sprite's), drawn as the punched `gun` (a Gun.powered()): in its
    own colors (picture_color), then purple (or toward `color`, its mo-powa level's tint) unless it is one of its
    own mo-powa pictures, and with `glow` (a mapfile.Glow, or None for none) lighting it and a halo of its color
    behind it: a copy of its picture, bigger by the glow's size on each side, as solid as its strength (fading as
    it pulses at game time `clock`)."""
    return glow_sprites(sprite, glow, viewer_angle, clock,
                        then(picture_color(gun), None if gun.powa_picture(sprite[4]) else powa_tint(color)))


def glow_sprites(sprite, glow, viewer_angle=None, clock=0.0, tint=None):
    """[sprite] of any picture in the map (a held gun, an item) with `glow` (a mapfile.Glow, or None) lighting it, its
    colors turned by `tint` (a sprite color, or None to keep them) and a halo of the glow's color behind
    it: a copy of its picture, bigger by the glow's size on each side, as solid as its strength (fading as it pulses
    at game time `clock`). What the sprite carries after its color (a wall item's facing, its tiles) is kept."""
    x, y, z, size, tile, spin = sprite[:6]
    alpha, lit = (sprite[6], sprite[7]) if len(sprite) > 7 else (1.0, 0.0)
    rest = tuple(sprite[9:])
    out = [(x, y, z, size, tile, spin, alpha, max(lit, glow.self_light if glow is not None else 0.0), tint) + rest]
    halo = HALO_ALPHA * glow.strength * glow.fade(clock) * alpha if glow is not None else 0.0
    if halo > 0.0 and glow.size > 0.0:
        look_x, look_y = math.cos(viewer_angle or 0.0), math.sin(viewer_angle or 0.0)
        grow = size * 2.0 * glow.size
        out.insert(0, (x + look_x * HALO_BEHIND, y + look_y * HALO_BEHIND, z - grow / 2, size + grow, tile, spin,
                       halo, 1.0, halo_color(glow)) + rest)
    return out
