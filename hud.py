"""What is drawn over the game picture: health, score and money, the inventory, the equipped gun, the red flash of
being hurt, and in bomb defusal and King of the Hill the round: the score, the timers, the bomb or the capture point,
and what the player can do."""
import math
from dataclasses import astuple

import numpy as np
import pygame

from bomb import can_defuse, can_plant, clock_text, site_under
from constants import HEIGHT, WIDTH
from gungame import GunGameView
from koth import HillView, on_hill
from lobby import LobbyView
from respawn import RespawnView
from throwables import blind_strength
from zombies import (REVIVE_REACH, REVIVE_UP, ZombieView, door_price, interact_needs, nearest_door, nearest_group,
                     nearest_interact)
from mopowa import TINT, held_glow, picture_color, powa_tint, then, tint_pixels
from mapfile import (CT_TEAM, DEFUSE_KIT, EFFECT_LABELS, HEALTH_DISPLAYS, KOTH_NAMES, POWER_UP_LABELS, SITE_NAMES,
                     T_TEAM, TEAM_NAMES)

TEXT = (255, 255, 255)
SHADOW = (0, 0, 0)
HIGHLIGHT = (255, 240, 120)
DIM = (170, 170, 180)
PERK = (120, 220, 140)
UNIT = HEIGHT / 8                      # a gun's size of 1.0 draws its 32 pixel tile this many pixels tall
KICK_DECAY = 6.0                       # kick runs from 1 (a shot) to 0 (settled) in 1 / KICK_DECAY seconds
KICK_DROP, KICK_SIDE = 0.16, 0.06      # how far a shot throws the gun down and to the right, of its height
KICK_TILT = 7.0                        # how far a shot tips the gun's muzzle up and out, in degrees
KICK_GROW = 0.07                       # how much bigger the gun is drawn kicked back toward the eye
NAME_TEAMMATE, NAME_OPPONENT = (235, 235, 240), (255, 70, 70)   # a name over a teammate's head, and anyone else's
NAME_DISTANCE = 24.0                   # names further away than this are not shown
NAME_LIFT = 0.12                       # how far above the head a name floats, in cells
THROWABLE_ICON = 22                     # pixels a throwable's icon is fitted in, on the HUD
HURT_COLOR = (220, 20, 20)
HURT_ALPHA = 64                        # how strong the red over the picture is just after a hit (of 255)
HURT_FADE = 3.0                        # the flash fades out in 1 / HURT_FADE seconds
HIT_MARKER_TIME = 0.25                 # seconds the hit marker (an X on the crosshair) shows after a hit
HIT_MARKER_COLORS = {"hit": (255, 255, 255), "head": (255, 210, 60), "kill": (240, 40, 30)}
HIT_MARKER_GAP, HIT_MARKER_ARM = 3, 5  # pixels from the middle each arm of the X starts, and how long it is
TEAM_COLORS = {T_TEAM: (240, 175, 70), CT_TEAM: (120, 165, 255)}
KOTH_COLORS = {T_TEAM: (200, 60, 50), CT_TEAM: (70, 115, 205)}         # RED and BLU
KOTH_TEXT = {T_TEAM: (255, 120, 105), CT_TEAM: (140, 180, 255)}
NEUTRAL = (150, 150, 158)
DANGER = (255, 80, 60)
BAR_BACK, BAR_FILL = (20, 20, 24), (250, 210, 90)
HEALTH_BAR = (90, 6)                   # the health bar's width and height (health_display "bar")
LOW_HEALTH = 0.25                      # below this share of the most health the red edge beats ("vignette")
VIGNETTE_CLEAR = 0.45                  # how far from the middle to a corner the red edge starts
VIGNETTE_MOST = 0.8                    # how strong the red edge is at the edges with no health left (of opaque)
BADGE = 16                             # a placeholder perk or power-up badge, pixels a side
PERK_ICON = 18                         # a perk's icon, pixels across (its longer side)
PERK_BADGES = {"juggernaut": ((215, 60, 55), "J"), "quick_revive": ((70, 150, 235), "QR"),
               "double_tap": ((235, 170, 50), "DT"), "fast_hands": ((90, 205, 110), "FH")}
POWER_BADGES = {"max_ammo": ((230, 230, 235), "A"), "insta_kill": ((235, 70, 70), "IK"),
                "double_points": ((250, 210, 70), "x2"), "nuke": ((255, 140, 40), "N"),
                "carpenter": ((175, 120, 70), "C")}     # (a power-up whose atlas tile is missing)
POWER_ICON = 18                        # a running power-up's icon, pixels across (its longer side)
POWERS_TOP = 80                        # the running power-ups' column starts this far down the left edge
POWER_BLINK = 5.0                      # a power-up with less than this many seconds left blinks
STRIP_SLOT = (72, 30)                 # the weapon list's gun in hand: the box its picture fits in, pixels
STRIP_SHRINK = 0.62                    # each slot further from it is drawn this much smaller ...
STRIP_SMALLEST = 0.32                  # ... down to this share of it
STRIP_REACH = 110                      # guns further than this above or below it (pixels) are not drawn
SCOPE_RADIUS = 0.47                    # the scope's clear circle, of the picture's height across from the middle
SCOPE_RING = (12, 12, 14)              # the black round the scope's circle, and its cross
SCOPE_GAP = 0.08                       # the scope's cross leaves this much of its circle clear in the middle
STRIP_EASE = 14.0                      # how fast the list scrolls to the gun taken out (higher: faster)
CHAT_WIDTH = 260                       # the chat's rows are at most this wide, pixels
CHAT_ROWS = 7                          # rows of chat shown
CHAT_BOTTOM = HEIGHT - 120             # the chat's newest row ends here (the line being typed goes under it)
CHAT_SUGGESTIONS = 5                   # a command's suggestions shown under the line being typed at once


MAX_KEPT = 512                         # pictures of text (and of the weapon list's guns) kept, before starting again
_texts = {}                            # (font, text, color) -> its picture
_strip_looks = {}                      # (a gun's picture, alpha) -> (that picture faded, its shadow)


def rendered(font, words, color):
    """The picture of `words` in `font` and `color` (antialiased), made once and kept: the HUD draws the same few
    words every frame."""
    key = (font, words, color)
    shown = _texts.get(key)
    if shown is None:
        if len(_texts) >= MAX_KEPT:
            _texts.clear()
        shown = _texts[key] = font.render(words, True, color)
    return shown


def wash(picture, color, alpha):
    """Lay `color` over the whole picture, `alpha` (0 to 255) strong: two fills, the picture dimmed by what of it shows
    through and the color added (much quicker than blending a see-through surface over it)."""
    alpha = max(0, min(255, round(alpha)))
    if alpha <= 0:
        return
    keep = 255 - alpha
    picture.fill((keep, keep, keep), special_flags=pygame.BLEND_RGB_MULT)
    picture.fill(tuple(c * alpha // 255 for c in color), special_flags=pygame.BLEND_RGB_ADD)


def draw_names(picture, font, renderer, viewer, labels, team):
    """Each other player's name floating over their head: white for a teammate of `team`, red for anyone else.
    A name is hidden when a wall or floor stands between the viewer and that player's head, and far away."""
    from game import same_team                  # (hud draws; game knows the teams)
    width, height = picture.get_size()
    depths = renderer.depth
    for x, y, z, name, their_team in labels:
        spot = renderer.project(viewer, x, y, z + NAME_LIFT)
        if spot is None or spot[2] > NAME_DISTANCE:
            continue
        column, row, depth = spot
        head = renderer.project(viewer, x, y, z - 0.05)                     # just under the top of the head
        if head is None:
            continue
        cx, cy = int(head[0]), int(head[1])
        if 0 <= cx < width and 0 <= cy < height and depths[cx, cy] < head[2] - 0.15:
            continue                                                       # something is in front of them
        color = NAME_TEAMMATE if same_team(team, their_team) else NAME_OPPONENT
        label = rendered(font, name, color)
        left, top = int(column - label.get_width() / 2), int(row - label.get_height())
        if top + label.get_height() < 0 or top > height or left + label.get_width() < 0 or left > width:
            continue
        picture.blit(rendered(font, name, SHADOW), (left + 1, top + 1))
        picture.blit(label, (left, top))


def hurt_flash(flash, damage, dt):
    """How strong the red flash is now (0 to 1): a hit (`damage` taken this frame) brings it up - more for a bigger
    hit - and it fades over a third of a second."""
    if damage > 0:
        flash = max(flash, min(1.0, 0.5 + damage / 50.0))
    return max(0.0, flash - dt * HURT_FADE)


def draw_hurt(picture, flash):
    """Lay a see-through red over the picture, `flash` (0 to 1) of HURT_ALPHA strong."""
    if flash <= 0.0:
        return
    wash(picture, HURT_COLOR, HURT_ALPHA * flash)


def hit_marker(marker, hits, dt):
    """The hit marker now, (seconds left, kind), from the one before (None for none) and this frame's `hits` ([zone,
    killed] of each the player's shots struck): a kill shows "kill", a shot to the head "head", else "hit"; it
    lasts HIT_MARKER_TIME from the last hit."""
    if hits:
        kind = "kill" if any(killed for _, killed in hits) else "head" if any(z == "head" for z, _ in hits) else "hit"
        if marker is not None and marker[1] == "kill" and kind != "kill":
            kind = "kill"                       # (a kill stays shown as one when another hit follows at once)
        return HIT_MARKER_TIME, kind
    if marker is None or marker[0] <= dt:
        return None
    return marker[0] - dt, marker[1]


def draw_hit_marker(picture, marker):
    """An X round the middle of the picture (the crosshair) while `marker` (see hit_marker) lasts: white for a hit,
    gold for a headshot, red and bigger for a kill, fading out."""
    if marker is None:
        return
    left, kind = marker
    big = 2 if kind == "kill" else 0
    gap, arm = HIT_MARKER_GAP + big, HIT_MARKER_ARM + big
    size = 2 * (gap + arm) + 3
    mark = pygame.Surface((size, size), pygame.SRCALPHA)
    c = size // 2
    for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        start, end = (c + sx * gap, c + sy * gap), (c + sx * (gap + arm), c + sy * (gap + arm))
        pygame.draw.line(mark, SHADOW, start, end, 3)
        pygame.draw.line(mark, HIT_MARKER_COLORS[kind], start, end, 1)
    mark.set_alpha(int(255 * min(1.0, 2.0 * left / HIT_MARKER_TIME)))
    width, height = picture.get_size()
    picture.blit(mark, (width // 2 - c, height // 2 - c))


def draw_smoke(picture, smoke):
    """Fill the picture with smoke the eye is inside: `smoke` is (r, g, b, strength 0 to 1) (see throwables.veil),
    or None for none."""
    if smoke is None or smoke[3] <= 0.0:
        return
    wash(picture, smoke[:3], 255 * min(1.0, smoke[3]))


def draw_blind(picture, left):
    """White out the picture of a player blinded by a flash for `left` more seconds (see throwables.blind_strength)."""
    strength = blind_strength(left)
    if strength <= 0.0:
        return
    wash(picture, (255, 255, 255), 255 * strength)


def shadowed(picture, font, words, pos, color=TEXT, center=False):
    label, shade = rendered(font, words, color), rendered(font, words, SHADOW)
    if center:
        pos = (pos[0] - label.get_width() // 2, pos[1])
    picture.blit(shade, (pos[0] + 1, pos[1] + 1))
    picture.blit(label, pos)
    return label.get_width()


def weapon_picture(tile, size):
    """The gun's picture: the tile cropped to what is drawn in it and scaled up (crisp pixels) by `size`."""
    box = tile.get_bounding_rect()
    if box.w == 0 or box.h == 0:
        return None
    scale = size * UNIT / tile.get_width()
    return pygame.transform.scale(tile.subsurface(box), (max(1, round(box.w * scale)), max(1, round(box.h * scale))))


_powa_art = {}                         # (picture's id, tile, size, tint, glow's settings) -> powa_art's answer


def powa_art(art, tint, glow):
    """(picture, halo, margin) of a gun's first person picture `art` glowing (or punched, mo-powa): its colors turned
    by `tint` (a sprite color: the gun's own colors, then mopowa.TINT for the purple; None keeps them), and the soft
    halo of
    `glow` (a mapfile.Glow; None: no halo) to draw behind it, `margin` pixels bigger on each side than the picture
    (the glow's size of its height). Without a halo it is None and the margin 0."""
    out = art.copy()
    if tint is not None:
        pixels = pygame.surfarray.pixels3d(out)
        pixels[...] = tint_pixels(pixels, tint)
        del pixels
    if glow is None or glow.size <= 0.0 or glow.strength <= 0.0:
        return out, None, 0
    margin = max(2, round(art.get_height() * glow.size))
    halo = pygame.Surface((art.get_width() + 2 * margin, art.get_height() + 2 * margin), pygame.SRCALPHA)
    shape = pygame.mask.from_surface(art).to_surface(setcolor=(glow.r, glow.g, glow.b, round(255 * glow.strength)),
                                                     unsetcolor=(0, 0, 0, 0))
    for dx in (-1, 0, 1):                                   # (spread the outline out before blurring it)
        for dy in (-1, 0, 1):
            halo.blit(shape, (margin + dx * margin // 2, margin + dy * margin // 2),
                      special_flags=pygame.BLEND_RGBA_MAX)
    return out, pygame.transform.gaussian_blur(halo, max(1, margin // 2)), margin


def glowing(art, halo, margin, fade=1.0):
    """`art` over `halo` (see powa_art), the halo at `fade` of its strength: one picture, `margin` bigger a side."""
    if halo is None:
        return art
    out = pygame.Surface(halo.get_size(), pygame.SRCALPHA)
    halo.set_alpha(round(255 * max(0.0, min(1.0, fade))))
    out.blit(halo, (0, 0))
    out.blit(art, (margin, margin))
    return out


def weapon_art(tiles, state, clock=0.0, glow=None):
    """(picture, margin) of the gun in the hands at the bottom of the picture (see weapon_picture), or (None, 0): in
    its own colors (Gun.color), with its glow round it (GunState.glow, else `glow`: the map's Level.glow_of) pulsing
    by `clock` (seconds), and purple once punched."""
    gun = state.gun
    tile = tiles[max(0, min(gun.tile, len(tiles) - 1))]
    art = weapon_picture(tile, gun.size)
    glow = state.glow or glow
    tint = then(picture_color(gun), powa_tint(state.powa_tint) if state.powered and not gun.powa_picture(gun.tile)
                else None)
    if art is None or (tint is None and glow is None):
        return art, 0
    key = (id(tile), gun.tile, gun.size, tint, astuple(glow) if glow is not None else None)
    if key not in _powa_art:
        if len(_powa_art) > 64:
            _powa_art.clear()
        _powa_art[key] = powa_art(art, key[3], glow)
    picture, halo, margin = _powa_art[key]
    return glowing(picture, halo, margin, glow.fade(clock) if glow is not None else 1.0), margin


def ammo_text(state):
    """What the HUD says of a gun's ammunition: rounds ready / spare, or that it is reloading ("" for a melee weapon)."""
    if state.gun.melee:
        return ""
    return "reloading" if state.reloading else f"{state.mag}/{state.reserve}"


def draw_weapon(picture, tiles, state, kick=0.0, glow=None):
    """The equipped gun at the bottom of the picture (with its glow, `glow` unless its GunState has one, and purple
    once punched: see powa_art), kicked back by
    `kick` (0..1) after a shot (thrown down and to the right, tipped up and drawn bigger, as if toward the eye, then
    easing home) and dipped while it reloads. A melee weapon swings across to the left and up instead
    of kicking back."""
    if state is None:
        return
    gun = state.gun
    art, margin = weapon_art(tiles, state, pygame.time.get_ticks() / 1000.0, glow)
    if art is None:
        return
    if gun.melee and kick > 0.0:
        art = pygame.transform.rotate(art, kick * 50.0)
        x = WIDTH // 2 + int(WIDTH * (0.1 - 0.25 * kick)) - art.get_width() // 2
        picture.blit(art, (x, HEIGHT - art.get_height() + 4 + margin - int(kick * art.get_height() * 0.2)))
        return
    height = art.get_height() - 2 * margin                  # (the gun's own, without its glow around it)
    dip = height * (0.6 if state.reloading else 0.0)
    x = WIDTH // 2 + int(WIDTH * 0.1) - art.get_width() // 2
    y = HEIGHT - height + 4 + int(dip) - margin
    recoil = kick * kick * (3.0 - 2.0 * kick)               # thrown back at once, easing home as kick runs out
    if recoil <= 0.0:
        picture.blit(art, (x, y))
        return
    center_x = x + art.get_width() / 2 + recoil * height * KICK_SIDE
    center_y = y + art.get_height() / 2 + recoil * height * KICK_DROP
    grow = 1.0 + recoil * KICK_GROW
    kicked = pygame.transform.scale(art, (round(art.get_width() * grow), round(art.get_height() * grow)))
    kicked = pygame.transform.rotate(kicked, -recoil * KICK_TILT)      # (crisp pixels, as weapon_picture)
    picture.blit(kicked, kicked.get_rect(center=(round(center_x), round(center_y))))


def scope_zoom(state, aiming):
    """How many times the view is magnified: the scope's zoom of the gun in hand (a GunState, or None) while `aiming`
    (the right mouse button held) down a gun that has one and is not reloading, else 1."""
    if not aiming or state is None or not state.gun.scoped or state.reloading:
        return 1.0
    return state.gun.scope_zoom


_scopes = {}                           # picture size -> the scope's ring and cross (see scope_picture)


def scope_picture(size):
    """The look down a scope over a picture of `size`: black all round a clear circle, with a thin cross over it
    that leaves the middle clear."""
    if size not in _scopes:
        width, height = size
        ring = pygame.Surface(size, pygame.SRCALPHA)
        ring.fill((*SCOPE_RING, 255))
        center, radius = (width // 2, height // 2), round(height * SCOPE_RADIUS)
        pygame.draw.circle(ring, (0, 0, 0, 0), center, radius)
        gap = round(radius * SCOPE_GAP)
        for start, end in (((center[0] - radius, center[1]), (center[0] - gap, center[1])),
                           ((center[0] + gap, center[1]), (center[0] + radius, center[1])),
                           ((center[0], center[1] - radius), (center[0], center[1] - gap)),
                           ((center[0], center[1] + gap), (center[0], center[1] + radius))):
            pygame.draw.line(ring, (*SCOPE_RING, 255), start, end)
        _scopes[size] = ring
    return _scopes[size]


def draw_scope(picture):
    """Black out all but the scope's circle of `picture`, with its cross (looking down a gun's scope)."""
    picture.blit(scope_picture(picture.get_size()), (0, 0))


_fonts = {}                            # size -> the HUD's own font of that size


def hud_font(size):
    """The default font at `size` (made once, and again after pygame's font module was restarted)."""
    try:
        _fonts[size].get_height()
    except (KeyError, pygame.error):
        _fonts[size] = pygame.font.Font(None, size)
    return _fonts[size]


def health_color(share):
    """Green when healthy through yellow to red near death, for `share` (0 to 1) of the most health."""
    share = max(0.0, min(1.0, share))
    if share > 0.5:
        return round(255 * (1.0 - share) * 2), 220, 90
    return 255, round(220 * share * 2), 70


_vignettes = {}                        # picture size -> the red edge (see vignette)


def vignette(size):
    """A red, see-through edge round a picture of `size`: clear in the middle, strongest in the corners."""
    if size not in _vignettes:
        width, height = size
        edge = pygame.Surface(size, pygame.SRCALPHA)
        edge.fill((*HURT_COLOR, 0))
        xs = (np.arange(width) + 0.5) / width * 2.0 - 1.0
        ys = (np.arange(height) + 0.5) / height * 2.0 - 1.0
        reach = np.sqrt(xs[:, None] ** 2 + ys[None, :] ** 2) / math.sqrt(2.0)       # 0 in the middle, 1 in a corner
        alpha = np.clip((reach - VIGNETTE_CLEAR) / (1.0 - VIGNETTE_CLEAR), 0.0, 1.0) ** 1.6
        pixels = pygame.surfarray.pixels_alpha(edge)
        pixels[...] = (alpha * 255).astype(np.uint8)
        del pixels
        _vignettes[size] = edge
    return _vignettes[size]


def draw_health(picture, stats, style):
    """The player's health, as the map's health_display says: a number or a bar at the bottom left (returns the
    top of what it drew), or ("vignette") a red edge round the picture that grows as health runs out."""
    width, height = picture.get_size()
    share = stats.health / max(1.0, stats.max_health)
    if style == "vignette":
        strength = max(0.0, min(1.0, 1.0 - share))
        if strength > 0.0 and stats.health > 0:
            if share < LOW_HEALTH:                  # (close to death it beats)
                strength *= 0.85 + 0.15 * math.sin(pygame.time.get_ticks() / 1000.0 * 6.0)
            edge = vignette((width, height))
            edge.set_alpha(round(255 * VIGNETTE_MOST * strength))
            picture.blit(edge, (0, 0))
        return height - 6
    if style == "bar":
        x, y = 8, height - 8 - HEALTH_BAR[1]
        pygame.draw.rect(picture, BAR_BACK, (x - 1, y - 1, HEALTH_BAR[0] + 2, HEALTH_BAR[1] + 2))
        pygame.draw.rect(picture, health_color(share), (x, y, round(HEALTH_BAR[0] * max(0.0, min(1.0, share))),
                                                        HEALTH_BAR[1]))
        return y - 3
    number = hud_font(26)
    text = str(max(0, math.ceil(stats.health)))
    y = height - 6 - number.get_height()
    shown = shadowed(picture, number, text, (8, y), health_color(share) if share < 0.5 else TEXT)
    shadowed(picture, hud_font(14), "HP", (8 + shown + 3, y + number.get_height() - 14), DIM)
    return y


def perk_icon(perk, level, tiles):
    """A perk's small icon: its picture in the atlas (the map's <perk>_tile), or a placeholder badge in its color
    with its initials."""
    tile = getattr(level.settings, f"{perk}_tile", -1) if level is not None else -1
    key = ("perk", perk, tile, id(tiles[tile]) if tiles and 0 <= tile < len(tiles) else None)
    if key not in _badges:
        art = tile_icon(tiles[tile], PERK_ICON) if key[3] is not None else None
        if art is None:
            color, letters = PERK_BADGES.get(perk, (NEUTRAL, (EFFECT_LABELS.get(perk, perk) or "?")[:1].upper()))
            art = badge(color, letters, BADGE)
        _badges[key] = art
    return _badges[key]


def tile_icon(tile, size):
    """An atlas tile cropped to what is drawn in it and scaled (crisp pixels) so its longer side is `size`; None
    when the tile is empty."""
    box = tile.get_bounding_rect()
    if box.w == 0 or box.h == 0:
        return None
    scale = size / max(box.w, box.h)
    return pygame.transform.scale(tile.subsurface(box), (max(1, round(box.w * scale)), max(1, round(box.h * scale))))


_badges = {}                           # (what, which) -> its icon


def badge(color, letters, size):
    """A rounded square of `color`, `size` pixels a side, with `letters` in the middle."""
    out = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.rect(out, SHADOW, (0, 0, size, size), border_radius=3)
    pygame.draw.rect(out, color, (1, 1, size - 2, size - 2), border_radius=3)
    font = hud_font(size + 1 if len(letters) == 1 else size - 2)
    label = font.render(letters, True, SHADOW)
    out.blit(label, label.get_rect(center=(size / 2, size / 2 + 1)))
    return out


def draw_perks(picture, perks, bottom, level=None, tiles=None):
    """The player's perks as a row of small icons at the bottom left, their bottom at `bottom`; returns the top."""
    if not perks:
        return bottom
    top = bottom - PERK_ICON
    x = 8
    for perk in perks:
        art = perk_icon(perk, level, tiles)
        picture.blit(art, art.get_rect(midleft=(x, top + PERK_ICON // 2)))
        x += art.get_width() + 3
    return top - 4


def gun_icon(tiles, state, width, height):
    """The gun's icon (Gun.icon) for the weapon list: cropped to what is drawn in its tile, in its own colors (purple once
    punched), scaled (crisp pixels) to fit `width` x `height`; None for a gun with no picture."""
    gun = state.gun
    if not tiles:
        return None
    tile = tiles[max(0, min(gun.icon, len(tiles) - 1))]
    tint = then(picture_color(gun), powa_tint(state.powa_tint) if state.powered and not gun.powa_picture(gun.icon)
                else None)
    key = (id(tile), gun.icon, tint, width, height)
    if key not in _icons:
        if len(_icons) > 128:
            _icons.clear()
        box = tile.get_bounding_rect()
        if box.w == 0 or box.h == 0:
            _icons[key] = None
        else:
            scale = min(width / box.w, height / box.h)
            art = pygame.transform.scale(tile.subsurface(box), (max(1, round(box.w * scale)),
                                                                max(1, round(box.h * scale))))
            if tint is not None:
                pixels = pygame.surfarray.pixels3d(art)
                pixels[...] = tint_pixels(pixels, tint)
                del pixels
            _icons[key] = art
    return _icons[key]


_icons = {}                            # (tile, gun tile, tint, width, height) -> gun_icon's answer
_strip = {"inventory": None, "focus": 0.0, "ticks": 0}   # where the weapon list is scrolled to (it eases along)


def strip_scale(distance):
    """How big a gun `distance` slots from the one in hand is drawn in the weapon list, of the one in hand."""
    return max(STRIP_SMALLEST, STRIP_SHRINK ** abs(distance))


def strip_offset(distance):
    """How far (in slot heights of the one in hand) a gun `distance` slots away sits from the one in hand: each
    slot as far from the next as half their two sizes, so the shrinking ones close up."""
    steps, part = int(abs(distance)), abs(distance) % 1.0
    offset = sum((strip_scale(k) + strip_scale(k + 1)) / 2 for k in range(steps))
    offset += part * (strip_scale(steps) + strip_scale(steps + 1)) / 2
    return math.copysign(offset, distance)


def strip_look(art, alpha):
    """`art` (a gun's picture in the weapon list) faded to `alpha`, and its shadow: made once for each and kept."""
    key = (art, alpha)
    found = _strip_looks.get(key)
    if found is None:
        if len(_strip_looks) >= MAX_KEPT:
            _strip_looks.clear()
        faded = art.copy()
        faded.set_alpha(alpha)
        shade = pygame.mask.from_surface(faded).to_surface(setcolor=(0, 0, 0, round(160 * alpha / 255)),
                                                           unsetcolor=(0, 0, 0, 0))
        found = _strip_looks[key] = (faded, shade)
    return found


def draw_weapon_list(picture, tiles, inventory, middle):
    """The guns carried, as a column of their pictures at the right edge centered at `middle`: the one in hand
    biggest, the others shrinking and fading the further they are from it in the list, which scrolls smoothly as
    the player switches."""
    if not inventory.guns:
        return
    now = pygame.time.get_ticks()
    target = inventory.equipped if inventory.equipped is not None else _strip["focus"]
    if _strip["inventory"] is not inventory:                # (another player's, or a new game: no scrolling over)
        _strip.update(inventory=inventory, focus=float(target or 0))
    else:
        step = 1.0 - math.exp(-STRIP_EASE * max(0, now - _strip["ticks"]) / 1000.0)
        _strip["focus"] += (target - _strip["focus"]) * step
    _strip["ticks"] = now
    focus = min(max(_strip["focus"], 0.0), len(inventory.guns) - 1.0)
    small = hud_font(14)
    right = picture.get_width() - 8
    for slot, state in enumerate(inventory.guns):
        distance = slot - focus
        scale = strip_scale(distance)
        y = middle + strip_offset(distance) * STRIP_SLOT[1]
        if abs(y - middle) > STRIP_REACH:
            continue
        held = slot == inventory.equipped
        fade = 1.0 if held else max(0.25, 0.75 * scale)
        art = gun_icon(tiles, state, round(STRIP_SLOT[0] * scale), round(STRIP_SLOT[1] * scale * 0.8))
        if art is None:                                     # (no picture: its name, small)
            art = rendered(small, state.gun.name, HIGHLIGHT if held else DIM)
        art, shade = strip_look(art, round(255 * fade))
        place = art.get_rect(midright=(right, round(y)))
        picture.blit(shade, place.move(1, 1))
        picture.blit(art, place)
        if held and state.powered and state.powa_level > 1:
            shadowed(picture, small, f"Lv {state.powa_level}", (place.left - 4 - small.size(f"Lv {state.powa_level}")[0],
                                                                place.centery - 6), PERK)


def draw_ammo(picture, state):
    """The gun in hand's rounds at the bottom right: those ready large, the spare ones small after them (or that it
    is reloading). Nothing for a melee weapon."""
    if state is None or state.gun.melee:
        return
    number, small = hud_font(26), hud_font(16)
    right, bottom = picture.get_width() - 8, picture.get_height() - 6
    spare = f"/{state.reserve}"
    x = right - small.size(spare)[0]
    shadowed(picture, small, spare, (x, bottom - small.get_height()), DIM)
    if state.reloading:
        text, color, font = "reloading", DIM, small
    else:
        text = str(state.mag)
        color = DANGER if state.mag == 0 else HIGHLIGHT if state.mag <= state.gun.capacity // 4 else TEXT
        font = number
    shadowed(picture, font, text, (x - 2 - font.size(text)[0], bottom - font.get_height() + (2 if font is number else 0)),
             color)


def draw_hud(picture, font, stats, message, inventory=None, tiles=None, kick=0.0, money=False, team=None, buy_key=False,
             score=True, level=None, scoped=False):
    """`score` and `money` show the player's score and money (on maps where they mean something), `team` their team
    (None: not on one), and `buy_key` a reminder that B opens the buy menu. Health is at the bottom left (shown as
    the map's health_display says), the perks above it; the guns carried at the right with the rounds of the one in
    hand under them. `level` gives the gun in their hands its glow (Level.glow_of). `scoped`: looking down the gun's
    scope, so the gun in their hands is not drawn."""
    width, height = picture.get_size()
    style = level.settings.health_display if level is not None else HEALTH_DISPLAYS[0]
    top = draw_health(picture, stats, style)
    top = draw_perks(picture, stats.perks, top, level, tiles)
    small = hud_font(16)
    y = 6
    if money:
        shadowed(picture, hud_font(22), f"${stats.money:g}", (8, y), HIGHLIGHT)
        y += 17
    if score:
        shadowed(picture, small, f"{stats.score:g} pts", (8, y), TEXT if not money else DIM)
        y += 13
    if team is not None:
        shadowed(picture, small, team if isinstance(team, str) else f"Team {team}", (8, y), DIM)
        y += 13
    if buy_key:
        shadowed(picture, small, "B  buy", (8, y), DIM)
    if message:
        shadowed(picture, font, message, (width // 2, height // 2 + 40), HIGHLIGHT, center=True)
    if inventory is None:
        return
    for name, count in sorted(inventory.items.items(), reverse=True):          # carried items, over the perks
        top -= 13
        shadowed(picture, small, f"{name} x{count}" if count != 1 else name, (8, top), DIM)
    current = inventory.current()
    if tiles is not None and not scoped:
        glow = held_glow(level, current) if level is not None else None
        draw_weapon(picture, tiles, current, kick, glow)
    draw_weapon_list(picture, tiles, inventory, height - 70)
    draw_ammo(picture, current)
    draw_throwables(picture, tiles, inventory, level)


def draw_throwables(picture, tiles, inventory, level):
    """The throwables carried, in a row at the bottom middle: each one's icon (or name) and how many, the one the throw
    key throws bright and marked Q, the others dim."""
    if not inventory.throwables:
        return
    small = hud_font(14)
    chosen = inventory.selected_throwable()
    parts = []
    for name, count in inventory.throwables.items():
        thrown = level.throwable(name) if level is not None else None
        art = None
        if tiles and thrown is not None:
            tile = tiles[max(0, min(thrown.icon, len(tiles) - 1))]
            box = tile.get_bounding_rect()
            if box.w and box.h:
                scale = min(THROWABLE_ICON / box.w, THROWABLE_ICON / box.h)
                art = pygame.transform.scale(tile.subsurface(box), (max(1, round(box.w * scale)),
                                                                    max(1, round(box.h * scale))))
        if art is None:
            art = rendered(small, name, HIGHLIGHT)
        if name != chosen:
            art = art.copy()
            art.set_alpha(110)
        parts.append((art, f"x{count}", name == chosen))
    width = sum(art.get_width() + small.size(text)[0] + 14 for art, text, _ in parts)
    x, bottom = (picture.get_width() - width) // 2, picture.get_height() - 8
    for art, text, picked in parts:
        picture.blit(art, art.get_rect(bottomleft=(x, bottom)))
        x += art.get_width() + 2
        shadowed(picture, small, text, (x, bottom - 12), HIGHLIGHT if picked else DIM)
        if picked:
            shadowed(picture, small, "Q", (x, bottom - 24), DIM)
        x += small.size(text)[0] + 12


def draw_bar(picture, font, text, share):
    """A progress bar under the crosshair (planting, defusing), `share` (0 to 1) full."""
    width, height = 160, 10
    x, y = WIDTH // 2 - width // 2, HEIGHT // 2 + 62
    pygame.draw.rect(picture, BAR_BACK, (x - 1, y - 1, width + 2, height + 2))
    pygame.draw.rect(picture, BAR_FILL, (x, y, round(width * max(0.0, min(1.0, share))), height))
    shadowed(picture, font, text, (WIDTH // 2, y - 18), center=True)


def draw_round(picture, font, big, view, me_id, me, level, watching=None, tiles=None):
    """Bomb defusal: the score and the timer at the top, the round's result in the middle, and what this player can
    do (or who they are watching while out of the round). `view` is the bomb.RoundView, `me` their PlayerState.
    King of the Hill (a koth.HillView) is drawn by draw_hill instead. `tiles` (the atlas's) draw zombies'
    power-ups."""
    if view is None:
        return
    if isinstance(view, HillView):
        draw_hill(picture, font, big, view, me_id, me, level, watching)
        return
    if isinstance(view, RespawnView):
        draw_respawn(picture, font, view, me_id, watching)
        return
    if isinstance(view, ZombieView):
        draw_zombies(picture, font, big, view, me_id, watching, level, tiles)
        return
    if isinstance(view, GunGameView):
        draw_gungame(picture, font, big, view, me_id, watching)
        return
    if isinstance(view, LobbyView):
        draw_lobby(picture, font, big, view, me_id)
        return
    settings = level.settings
    middle = WIDTH // 2
    # the score either side of the timer
    if view.phase == "planted":
        timer, color = f"BOMB {clock_text(view.bomb.left)}", DANGER
    elif view.phase == "over":
        timer, color = clock_text(view.clock), DIM
    else:
        timer = clock_text(view.clock)
        color = DANGER if view.phase == "live" and view.clock <= 10 else TEXT
    shadowed(picture, big, timer, (middle, 6), color, center=True)
    half = big.size(timer)[0] // 2 + 14
    t_score, ct_score = str(view.score[T_TEAM]), str(view.score[CT_TEAM])
    shadowed(picture, big, t_score, (middle - half - big.size(t_score)[0], 6), TEAM_COLORS[T_TEAM])
    shadowed(picture, big, ct_score, (middle + half, 6), TEAM_COLORS[CT_TEAM])
    shadowed(picture, font, TEAM_NAMES[T_TEAM], (middle - half - big.size(t_score)[0] - 26, 10), TEAM_COLORS[T_TEAM])
    shadowed(picture, font, TEAM_NAMES[CT_TEAM], (middle + half + big.size(ct_score)[0] + 8, 10), TEAM_COLORS[CT_TEAM])
    under = f"Round {view.number} of {view.max_rounds}"
    if view.phase == "freeze":
        under = "Freeze time - " + ("buy now (B)" if settings.buy_menu else "get ready")
    elif view.phase == "planted":
        under = f"The bomb is planted at {SITE_NAMES.get(view.bomb.site, '?')}"
    shadowed(picture, font, under, (middle, 32), DIM, center=True)
    if view.message and view.message_left > 0:
        shadowed(picture, big, view.message, (middle, HEIGHT // 2 - 70), HIGHLIGHT, center=True)
    # what this player is doing, or can do
    if me_id not in view.alive:
        text = "You are out until the next round"
        if watching:
            text += f" - watching {watching} (left / right click: next / previous)"
        shadowed(picture, font, text, (middle, HEIGHT - 70), DIM, center=True)
        return
    body = me.body
    if view.planting[0] == me_id:
        draw_bar(picture, font, "Planting the bomb...", view.planting[1] / max(0.01, settings.plant_time))
    elif view.defusing[0] == me_id:
        kit = " (with a kit)" if me.inventory.count(DEFUSE_KIT) > 0 else ""
        draw_bar(picture, font, f"Defusing the bomb{kit}...", view.defusing[1] / max(0.01, view.defuse_needed))
    elif can_plant(view, me_id, body, level):
        shadowed(picture, font, f"Hold E to plant the bomb at {SITE_NAMES.get(site_under(level, body), '?')}",
                 (middle, HEIGHT // 2 + 44), HIGHLIGHT, center=True)
    elif can_defuse(view, me_id, body):
        shadowed(picture, font, "Hold E to defuse the bomb", (middle, HEIGHT // 2 + 44), HIGHLIGHT, center=True)
    if view.bomb.state == "carried" and view.bomb.carrier == me_id:
        shadowed(picture, font, "You have the bomb: plant it in a site (G throws it)", (middle, HEIGHT - 70),
                 TEAM_COLORS[T_TEAM], center=True)


def power_icon(kind, level, tiles):
    """A power-up's small icon: its picture in the atlas (the map's <kind>_tile), or a placeholder badge."""
    tile = getattr(level.settings, f"{kind}_tile", -1) if level is not None else -1
    key = ("power", kind, tile, id(tiles[tile]) if tiles and 0 <= tile < len(tiles) else None)
    if key not in _badges:
        art = tile_icon(tiles[tile], POWER_ICON) if key[3] is not None else None
        if art is None:
            color, letters = POWER_BADGES.get(kind, (NEUTRAL, POWER_UP_LABELS.get(kind, kind)[:1]))
            art = badge(color, letters, BADGE)
        _badges[key] = art
    return _badges[key]


def draw_powers(picture, powers, level, tiles):
    """The power-ups running (insta-kill, double points) as a column of small icons down the left edge, between
    the money and score above and the health and perks below, each with its seconds left beside it; one about to
    run out blinks."""
    if not powers:
        return
    small = hud_font(14)
    gap = POWER_ICON + 6
    top = POWERS_TOP
    blink = (pygame.time.get_ticks() // 200) % 2 == 0
    for kind in sorted(powers):
        left = powers[kind]
        middle = top + POWER_ICON // 2
        if left > POWER_BLINK or blink:
            art = power_icon(kind, level, tiles)
            picture.blit(art, art.get_rect(center=(8 + POWER_ICON // 2, middle)))
        shadowed(picture, small, str(max(1, math.ceil(left))), (8 + POWER_ICON + 4, middle - 5), DIM)
        top += gap


def draw_zombies(picture, font, big, view, me_id, watching=None, level=None, tiles=None):
    """Zombies: the round at the top (in red) with, small under it, how many enemies are left or the countdown to
    the next round; the map's counters that show ("Fuses 2/4") at the bottom middle; icons of the power-ups running
    (with their seconds left) down the left edge; the round's news in the middle; and, for a player who is out,
    that they are back next round."""
    middle = WIDTH // 2
    small = hud_font(16)
    if view.number:
        shadowed(picture, big, f"Round {view.number}", (middle, 6), DANGER, center=True)
    if view.phase == "live":
        under = f"{view.left} zombie{'' if view.left == 1 else 's'} left"
    elif view.phase == "intermission":
        under = f"{'Next round' if view.number else 'First round'} in {max(1, math.ceil(view.clock))}"
    else:
        under = f"New game in {max(1, math.ceil(view.clock))}"
    shadowed(picture, small, under, (middle, 29 if view.number else 8), DIM, center=True)
    draw_powers(picture, view.powers, level, tiles)
    if view.message and view.message_left > 0:
        shadowed(picture, big, view.message, (middle, HEIGHT // 2 - 70), HIGHLIGHT, center=True)
    if me_id not in view.alive and view.phase != "over":
        text = "You are out until the next round"
        if watching:
            text += f" - watching {watching} (left / right click: next / previous)"
        shadowed(picture, font, text, (middle, HEIGHT - 70), DIM, center=True)


def draw_downed(picture, font, big, renderer, camera, view, me_id, me, level):
    """Zombies: a marker over each downed teammate (with their bleed-out time), at the edge of the picture toward them
    when they are not in view; and what this player can do about it: "Hold E to revive", the revive's progress, or,
    when they are down themselves, how long they have left and who is reviving them."""
    if not isinstance(view, ZombieView) or me_id not in view.alive:
        return
    width, height = picture.get_size()
    revive_time = max(0.01, level.settings.revive_time)
    for pid, (left, x, y, z, name) in view.downed.items():
        if pid == me_id or math.hypot(x - camera.x, y - camera.y) <= REVIVE_REACH * 2:
            continue                                    # (close by, the revive prompt says it)
        text = f"+ {name or 'Teammate'} {max(0, math.ceil(left))}s"
        spot = renderer.project(camera, x, y, z + 0.4)
        if spot is not None and 0 <= spot[0] < width:
            shadowed(picture, font, text, (int(spot[0]), max(48, min(height - 90, int(spot[1]) - 24))), DANGER,
                     center=True)
            continue
        turn = math.atan2(y - camera.y, x - camera.x) - camera.angle
        turn = (turn + math.pi) % math.tau - math.pi
        text = "< " + text if turn < 0 else text + " >"         # (to the left of the view, or to the right)
        x = 8 if turn < 0 else width - 8 - font.size(text)[0]
        shadowed(picture, font, text, (x, height // 2), DANGER)
    if me_id in view.downed:
        left = view.downed[me_id][0]
        shadowed(picture, big, f"DOWNED - {max(0, math.ceil(left))}s", (WIDTH // 2, HEIGHT // 2 + 30), DANGER,
                 center=True)
        helper = view.revives.get(me_id)
        if helper is not None and helper[0] == me_id:
            shadowed(picture, font, "Quick revive: getting back up", (WIDTH // 2, HEIGHT - 70), HIGHLIGHT, center=True)
        elif helper is not None:
            draw_bar(picture, font, "Being revived...", helper[1] / revive_time)
        else:
            shadowed(picture, font, "Wait for a teammate to revive you", (WIDTH // 2, HEIGHT - 70), DIM,
                     center=True)
        return
    mine = next((pid for pid, (reviver, _) in view.revives.items() if reviver == me_id), None)
    if mine is not None:
        name = view.downed.get(mine, (0, 0, 0, 0, ""))[4] or "teammate"
        draw_bar(picture, font, f"Reviving {name}...", view.revives[mine][1] / revive_time)
        return
    body = me.body
    near = [(pid, entry) for pid, entry in view.downed.items() if pid != me_id and pid not in view.revives
            and math.hypot(entry[1] - body.x, entry[2] - body.y) <= REVIVE_REACH and abs(entry[3] - body.z) <= REVIVE_UP]
    if near:
        shadowed(picture, font, f"Hold E to revive {near[0][1][4] or 'your teammate'}", (WIDTH // 2, HEIGHT // 2 + 44),
                 HIGHLIGHT, center=True)


def draw_rebuild(picture, font, view, me_id, me, level):
    """Zombies: "Hold E to rebuild" beside a barricade missing boards (with what a board earns), and the next board's
    progress while this player rebuilds it."""
    if not isinstance(view, ZombieView) or me_id not in view.alive or me_id in view.downed:
        return
    if any(reviver == me_id for reviver, _ in view.revives.values()):
        return                                          # (reviving says so itself)
    groups = level.barricade_groups()
    mine = view.repairs.get(me_id)
    if mine is not None and 0 <= mine[0] < min(len(groups), len(view.boards)):
        barricade = level.barricades[groups[mine[0]][0]]                    # (the group's settings)
        draw_bar(picture, font, f"Rebuilding... {view.boards[mine[0]]} of {barricade.boards} boards",
                 mine[1] / max(0.01, barricade.repair_time))
        return
    body = me.body
    if body.span < 0:
        return
    g = nearest_group(level, groups, view.boards, body.x, body.y, body.span)
    if g is not None:
        barricade = level.barricades[groups[g][0]]
        reward = (f" (+${barricade.reward:g})" if barricade.reward_kind == "money"
                  else f" (+{barricade.reward:g} score)") if barricade.reward > 0 else ""
        shadowed(picture, font, f"Hold E to rebuild{reward}", (WIDTH // 2, HEIGHT // 2 + 44), HIGHLIGHT, center=True)


def draw_offer(picture, font, items, view, me_id, me):
    """"E: buy ... for $..." beside an item for sale, "E: spin the mystery box..." or "E: take ..." beside a mystery
    box, "E: mo-powa-baby o punch ..." beside a punch (dim while this player cannot afford it)."""
    if items is None or (view is not None and me_id not in view.alive) or me_id in getattr(view, "downed", {}):
        return
    item = items.offer(me.body, me_id)
    if item is not None:
        text, price = items.offer_line(item, me.inventory, me.stats)
        shadowed(picture, font, text, (WIDTH // 2, HEIGHT // 2 + 64),
                 HIGHLIGHT if me.stats.money >= price else DIM, center=True)


def draw_counters(picture, logic, level):
    """The map's counters that show ("Fuses 2/4"), at the bottom middle, from the bottom up (every mode: see
    logic.LogicView)."""
    if logic is None or level is None:
        return
    small = hud_font(16)
    y = HEIGHT - 6 - small.get_height()
    for counter in reversed(level.counters):
        if counter.show and counter.name in logic.counters:
            value = logic.counters[counter.name]
            text = f"{counter.label or counter.name} {value:g}" + (f"/{counter.goal:g}" if counter.goal else "")
            shadowed(picture, small, text, (WIDTH // 2, y), HIGHLIGHT, center=True)
            y -= small.get_height() + 1


def may_use(view, me_id):
    """Whether the use key works for player `me_id` in the round `view` (None: no rounds): not while out of the
    round, nor (zombies) while down or rebuilding."""
    if view is not None and me_id not in getattr(view, "alive", {me_id}):
        return False
    return not (isinstance(view, ZombieView) and (me_id in view.downed or view.repairs.get(me_id)))


def draw_doors(picture, font, view, me_id, me, level, logic=None):
    """Beside a door players can open, "Press E to open the door ($750)", in red when they cannot pay. `logic` is the
    logic.LogicView saying which doors are open."""
    if logic is None or not may_use(view, me_id):
        return
    index = nearest_door(level, logic.doors, me.body.x, me.body.y, me.body.span)
    if index is None:
        return
    door = level.doors[level.door_leader(index)]                           # (the group's settings)
    price = door_price(door)
    have = me.stats.money if door.cost_kind == "money" else me.stats.score
    can_pay = door.cost_kind == "free" or have >= door.cost
    text = f"Press E to open {door.label()}" + (f" ({price})" if price else "")
    shadowed(picture, font, text, (WIDTH // 2, HEIGHT // 2 + 84), HIGHLIGHT if can_pay else DANGER, center=True)


def draw_interact(picture, font, view, me_id, me, level, logic=None):
    """Beside an interact point, "Press E to <what it does>" (and its price), or in red what is missing. `logic` is
    the logic.LogicView saying which are used up."""
    if logic is None or not may_use(view, me_id):
        return
    index = nearest_interact(level, logic.used, me.body)
    if index is None:
        return
    interact = level.interacts[index]
    missing = interact_needs(interact, me.stats, me.inventory) if me.inventory is not None else ""
    price = ""
    if interact.cost_kind != "free" and interact.cost > 0:
        price = f" (${interact.cost:g})" if interact.cost_kind == "money" else f" ({interact.cost:g} score)"
    text = f"Needs {missing} to {interact.label()}" if missing else f"Press E to {interact.label()}{price}"
    shadowed(picture, font, text, (WIDTH // 2, HEIGHT // 2 + 104), DANGER if missing else HIGHLIGHT, center=True)


def draw_respawn(picture, font, view, me_id, watching=None):
    """Free for all, two teams and co-op with a respawn delay: how long until this player comes back (and who they
    are watching meanwhile)."""
    if me_id in view.alive:
        return
    left = view.respawns.get(me_id)
    text = f"Respawning in {max(1, math.ceil(left))}" if left is not None else "Waiting to respawn"
    if watching:
        text += f" - watching {watching} (left / right click: next / previous)"
    shadowed(picture, font, text, (WIDTH // 2, HEIGHT - 70), DIM, center=True)


def chat_color(level, team):
    """The color of a chat line's sender's name: their team's, on a map with teams, else the highlight."""
    if level is None or not level.settings.has_teams() or team not in TEAM_COLORS:
        return HIGHLIGHT
    return (KOTH_TEXT if level.settings.mode == "koth" else TEAM_COLORS)[team]


def wrap_text(font, text, width):
    """`text` broken into rows no wider than `width` pixels, at spaces where it can be (a long word is cut)."""
    rows, row = [], ""
    for word in text.split(" "):
        tried = f"{row} {word}" if row else word
        if font.size(tried)[0] <= width:
            row = tried
            continue
        if row:
            rows.append(row)
        while font.size(word)[0] > width and len(word) > 1:      # (a word wider than a row on its own)
            cut = next(n for n in range(len(word), 0, -1) if font.size(word[:n])[0] <= width or n == 1)
            rows.append(word[:cut])
            word = word[cut:]
        row = word
    return rows + [row] if row else rows


def draw_chat(picture, lines, typing=None, level=None, suggestions=()):
    """The chat at the left, over the health: the newest lines (chat.ChatLine), the sender's name in their team's
    color, "(Team)" before a line only their team heard, and the game's answers to commands dimmer, with no name.
    `typing` (a chat.ChatInput) is the line being typed, shown under them on a dark band, with every line kept above
    it; under it, the `suggestions` for a command being typed ([(completion, label)], see commands.suggestions), the
    one Tab put in the line brighter (Tab steps through them)."""
    small = hud_font(16)
    width, row_h, left = CHAT_WIDTH, small.get_linesize(), 8
    y = CHAT_BOTTOM
    if typing is not None:
        if typing.text.lstrip().startswith("/"):
            prompt = "Command: "
        else:
            prompt = f"Say{' (team)' if typing.team_only else ''}: "
        rows = wrap_text(small, f"{prompt}{typing.text}_", width)
        band = pygame.Surface((width + 8, row_h * (len(rows) + CHAT_ROWS) + 6), pygame.SRCALPHA)
        band.fill((0, 0, 0, 120))
        picture.blit(band, (left - 4, y + row_h * len(rows) - band.get_height() + 2))
        for i, row in enumerate(rows):
            shadowed(picture, small, row, (left, y + i * row_h), TEXT)
        draw_suggestions(picture, small, suggestions, typing.picked, (left, y + len(rows) * row_h + 3))
    shown = []                                  # (row, its leading name or "", the name's color, the text's), newest last
    for line in lines:
        if line.system:
            shown += [(row, "", DIM, DIM) for row in wrap_text(small, line.text, width)]
            continue
        name = f"{'(Team) ' if line.team_only else ''}{line.name}:"
        rows = wrap_text(small, f"{name} {line.text}", width)
        named = rows[0].startswith(name)        # (else a name too long for a row was cut: no color then)
        shown += [(row, name if i == 0 and named else "", chat_color(level, line.team), TEXT)
                  for i, row in enumerate(rows)]
    for i, (row, name, color, text_color) in enumerate(reversed(shown[-CHAT_ROWS:])):
        top = y - (i + 1) * row_h
        x = left + shadowed(picture, small, name, (left, top), color) if name else left
        shadowed(picture, small, row[len(name):], (x, top), text_color)


def draw_suggestions(picture, font, suggestions, picked, pos):
    """What a command being typed may go on to be, one a row from `pos` down on a dark band: at most
    CHAT_SUGGESTIONS of them, scrolled to keep the one Tab picked (index `picked` of those with a completion) in
    view, and how many more there are."""
    if not suggestions:
        return
    completable = [i for i, (completion, _) in enumerate(suggestions) if completion is not None]
    chosen = completable[picked] if picked is not None and picked < len(completable) else None
    first = 0 if chosen is None else max(0, chosen - CHAT_SUGGESTIONS + 1)
    rows = [(label, i == chosen, completion is None)
            for i, (completion, label) in enumerate(suggestions[first:first + CHAT_SUGGESTIONS], first)]
    more = len(suggestions) - first - len(rows)
    if more > 0:
        rows.append((f"... {more} more", False, True))
    row_h = font.get_linesize()
    band = pygame.Surface((CHAT_WIDTH + 8, row_h * len(rows) + 4), pygame.SRCALPHA)
    band.fill((0, 0, 0, 160))
    picture.blit(band, (pos[0] - 4, pos[1] - 2))
    for i, (label, bright, hint) in enumerate(rows):
        color = HIGHLIGHT if bright else (DIM if hint else TEXT)
        indent = 0 if hint else 6
        shadowed(picture, font, fit_text(font, label, CHAT_WIDTH - indent), (pos[0] + indent, pos[1] + i * row_h), color)


def fit_text(font, text, width):
    """`text`, cut short with "..." if it is wider than `width` pixels."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text + "..."


def draw_lobby(picture, font, big, view, me_id):
    """The lobby: how many players are ready at the top, the countdown to the game under it once everyone is, and
    whether this player is ready (and how to change that) at the bottom."""
    middle = WIDTH // 2
    ready, total = len(view.ready & view.alive), len(view.alive)
    if view.countdown >= 0:
        shadowed(picture, big, f"Starting in {max(1, math.ceil(view.countdown))}", (middle, 6), HIGHLIGHT, center=True)
    else:
        shadowed(picture, big, "Lobby", (middle, 6), TEXT, center=True)
    shadowed(picture, font, f"{ready} of {total} ready", (middle, 32), DIM, center=True)
    if me_id in view.ready:
        text, color = "You are ready - press F to unready", HIGHLIGHT
    else:
        text, color = "Press F when you are ready", TEXT
    shadowed(picture, font, text, (middle, HEIGHT - 70), color, center=True)


def draw_gungame(picture, font, big, view, me_id, watching=None):
    """Gun Game: this player's place on the ladder and the gun after it at the top, who leads under them, the winner
    in the middle, and how long until they respawn."""
    middle = WIDTH // 2
    if view.guns:
        rung = min(view.rungs.get(me_id, 0), len(view.guns) - 1)
        last = rung == len(view.guns) - 1
        shadowed(picture, big, f"Gun {rung + 1} of {len(view.guns)}", (middle, 6), DANGER if last else TEXT,
                 center=True)
        under = "Last gun: a kill wins" if last else f"Next: {view.guns[rung + 1]}"
        if view.phase == "over":
            under = f"New game in {max(1, math.ceil(view.clock))}"
        elif view.leader:
            top = max(view.rungs.values(), default=0)
            under += f"   Leader: {view.leader} ({min(top, len(view.guns) - 1) + 1}/{len(view.guns)})"
        shadowed(picture, font, under, (middle, 32), DIM, center=True)
    else:
        shadowed(picture, font, "This map has no Gun Game guns", (middle, 10), DIM, center=True)
    if view.message and view.message_left > 0:
        shadowed(picture, big, view.message, (middle, HEIGHT // 2 - 70), HIGHLIGHT, center=True)
    draw_respawn(picture, font, view, me_id, watching)


def draw_hill(picture, font, big, view, me_id, me, level, watching=None):
    """King of the Hill: each team's clock either side of the point (in its owner's color, ringed by the capture
    progress) at the top, what is happening under them, the round's result in the middle, and what this player is
    doing on the point (or how long until they respawn)."""
    middle, radius = WIDTH // 2, 13
    height = big.get_height() + 6
    for team, side in ((T_TEAM, -1), (CT_TEAM, 1)):
        text = clock_text(view.clocks[team])
        box = pygame.Rect(0, 4, big.size(text)[0] + 16, height)
        box.centerx = middle + side * (radius + 10 + box.w // 2)
        running = view.owner == team and view.phase == "live"
        pygame.draw.rect(picture, KOTH_COLORS[team] if running else tuple(c // 2 for c in KOTH_COLORS[team]), box,
                         border_radius=4)
        if running:
            pygame.draw.rect(picture, TEXT, box, 2, border_radius=4)
        shadowed(picture, big, text, (box.centerx, box.y + 4), TEXT if running or not view.owner else DIM, center=True)
        label = f"{KOTH_NAMES[team]} {view.score[team]}"
        x = box.left - 8 - font.size(label)[0] if side < 0 else box.right + 8
        shadowed(picture, font, label, (x, box.y + 7), KOTH_TEXT[team])
    center = (middle, 4 + height // 2)
    pygame.draw.circle(picture, SHADOW, center, radius + 3)
    pygame.draw.circle(picture, KOTH_COLORS.get(view.owner, NEUTRAL), center, radius)
    if view.phase == "setup":                                   # locked: a bar across it
        pygame.draw.rect(picture, SHADOW, (center[0] - radius + 4, center[1] - 2, 2 * radius - 8, 4))
    if view.capper and view.progress > 0:
        ring = pygame.Rect(0, 0, 2 * radius + 6, 2 * radius + 6)
        ring.center = center
        start = math.pi / 2
        pygame.draw.arc(picture, KOTH_TEXT[view.capper], ring, start, start + view.progress * math.tau, 3)
    if view.phase == "setup":
        status, color = f"The point unlocks in {clock_text(view.clock)}", TEXT
    elif view.phase == "over":
        status, color = f"Next round in {clock_text(view.clock)}", DIM
    elif view.overtime:
        status, color = "OVERTIME", DANGER
    elif view.contested:
        status, color = "The point is contested", HIGHLIGHT
    elif view.capper and view.progress > 0:
        status, color = f"{KOTH_NAMES[view.capper]} is capturing the point", KOTH_TEXT[view.capper]
    elif view.owner:
        status, color = f"{KOTH_NAMES[view.owner]} holds the point", KOTH_TEXT[view.owner]
    else:
        status, color = "Capture the point", TEXT
    shadowed(picture, font, status, (middle, 8 + height), color, center=True)
    if view.message and view.message_left > 0:
        shadowed(picture, big, view.message, (middle, HEIGHT // 2 - 70), HIGHLIGHT, center=True)
    if me_id not in view.alive:
        left = view.respawns.get(me_id)
        text = f"Respawning in {max(1, math.ceil(left))}" if left is not None else "Waiting to respawn"
        if watching:
            text += f" - watching {watching} (left / right click: next / previous)"
        shadowed(picture, font, text, (middle, HEIGHT - 70), DIM, center=True)
        return
    if view.phase == "over" and view.winner and me.team != view.winner:
        shadowed(picture, font, "Your team lost the round: no shooting until the next one", (middle, HEIGHT - 70),
                 DIM, center=True)
    if not on_hill(level, me.body):
        return
    if view.phase == "setup":
        shadowed(picture, font, "The point is locked", (middle, HEIGHT // 2 + 44), DIM, center=True)
    elif view.phase == "live" and view.contested:
        draw_bar(picture, font, "Contested!", view.progress)
    elif view.phase == "live" and view.capper and view.capper != me.team:
        draw_bar(picture, font, "Pushing the capture back...", view.progress)
    elif view.phase == "live" and view.capper == me.team:
        draw_bar(picture, font, "Capturing the point...", view.progress)
