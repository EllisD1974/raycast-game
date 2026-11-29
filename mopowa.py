"""The look of a gun punched by the mo-powa-baby o punch (an item with the "punch" effect): turned purple, unless the
gun has a mo-powa picture of its own, and glowing with its glow effect (mapfile.Glow; see Level.glow_for). The stats
are mapfile.Gun.powered(). No pygame: the sprites go to renderer.Renderer.draw and hud.py turns the first person
picture purple with tint_pixels and draws its glow.

The colors are 12 numbers, three rows of (r, g, b, add): each channel of a picture's color is that row's r, g and b
times the color's own plus `add` (so even a black picture comes out purple), as renderer.Renderer.draw takes them."""
import math

import numpy as np

POWA_COLOR = (150, 60, 230)          # the purple a punched gun is turned toward
TINT_MIX = 0.75                      # how far toward it (0: its own colors, 1: all purple, light and dark kept)
TINT_DARK = 0.45                     # how purple the black of a picture becomes, as a fraction of POWA_COLOR
HALO_ALPHA = 0.6                     # the glow behind a held gun is this solid at a glow's full strength (thinner
                                     # than the first person one, which is soft at its edge)
HALO_BEHIND = 0.01                   # ... and this many cells further from the viewer, so it is drawn first
LUMA = (0.299, 0.587, 0.114)


def _tint():
    rows = []
    for c, purple in enumerate(POWA_COLOR):
        rows += [(1.0 - TINT_MIX) * (c == j) + TINT_MIX * 1.6 * purple / 255.0 * LUMA[j] for j in range(3)]
        rows.append(TINT_MIX * TINT_DARK * purple)
    return tuple(rows)


TINT = _tint()


def halo_color(glow):
    """The sprite color (12 numbers) that draws a picture all in `glow`'s color: its halo."""
    return (0.0, 0.0, 0.0, float(glow.r), 0.0, 0.0, 0.0, float(glow.g), 0.0, 0.0, 0.0, float(glow.b))


def tint_pixels(rgb):
    """`rgb` (an array [..., 3] of 0..255) turned purple as TINT does it, as uint8."""
    matrix = np.array(TINT, np.float64).reshape(3, 4)
    out = rgb.astype(np.float64) @ matrix[:, :3].T + matrix[:, 3]
    return np.clip(out, 0.0, 255.0).astype(np.uint8)


def powa_sprites(sprite, gun, viewer_angle=None, glow=None, clock=0.0):
    """[sprite] of a gun held by a player (game.held_sprite's), drawn as the punched `gun` (a Gun.powered()): purple
    unless it is one of its own mo-powa pictures, and with `glow` (a mapfile.Glow, or None for none) lighting it and
    a halo of its color behind it: a copy of its picture, bigger by the glow's size on each side, as solid as its
    strength (fading as it pulses at game time `clock`)."""
    x, y, z, size, tile, spin = sprite[:6]
    tint = None if gun.powa_picture(tile) else TINT
    out = [(x, y, z, size, tile, spin, 1.0, glow.self_light if glow is not None else 0.0, tint)]
    alpha = HALO_ALPHA * glow.strength * glow.fade(clock) if glow is not None else 0.0
    if alpha > 0.0 and glow.size > 0.0:
        look_x, look_y = math.cos(viewer_angle or 0.0), math.sin(viewer_angle or 0.0)
        grow = size * 2.0 * glow.size
        out.insert(0, (x + look_x * HALO_BEHIND, y + look_y * HALO_BEHIND, z - grow / 2, size + grow, tile, spin,
                       alpha, 1.0, halo_color(glow)))
    return out
