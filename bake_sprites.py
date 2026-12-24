"""Bakes sprite sheets from 3D models: each of MODELS to assets/baked/<name>.png and its layout,
assets/baked/<name>.json (see character.py): the zombie (zombie3d, an enemy kind's sheet) and the player (character3d, the players' "3d" sprites).

Run:  python bake_sprites.py              (bakes them all, replacing the sheets; nothing in them is meant to be
                                          edited by hand)
      python bake_sprites.py zombie3d     (just that one)

To look at the model itself in Blender (4.4 or later), posed and animated, see blender_model.py.

The model is a rig of boxes (a hierarchy of bones, each with its boxes, sized in the sheet's pixels: one unit is one
pixel of a SHEET_TILE picture), posed by each model's actions (below) and drawn the way the sheet's pictures look:
an orthographic camera at the sheet's own scale (feet on the tile's bottom edge, no perspective, no smoothing), each
pixel the box face its middle sees, lit flat with a few steps of brightness, and a pixel of outline around the figure
and between its parts. Its colors are taken from a hand-made sheet (the zombie's from assets/zombie.png, the
player's from assets/character.png), so the two look alike side by side. The player's shirt is baked in shades of
character.SHIRT_MARK, which the game recolors for each player.

All VIEWS are drawn (nothing mirrored): view v is the figure turned v eighths of a turn, from the front (0), facing
the viewer's left (2), the back (4), the viewer's right (6). Each action has as many pictures as its model's frames
say, in order; how long each shows is up to the game (character.frame_row), not the sheet. A model with looks (the
player) has all those rows again for each angle it looks up or down (looking), the game showing the nearest.
"""
import json
import math
import os
import sys

import numpy as np

TILE = 32                                           # the sheet's tiles (character.SHEET_TILE)
VIEWS = 8
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
BAKED = os.path.join(ASSETS, "baked")               # where the sheets go (character.BAKED)
LIGHT = np.array((-0.45, 0.6, 0.65))                # toward the light, as the camera sees it: up, left, in front
SHADES = ((0.55, 1.0), (0.15, 0.85), (-2.0, 0.7))   # (lit at least this much, brightness): a few steps, no gradients
GROUND = 1.0                                        # the feet's height: the outline goes under them, on the bottom row
NEAR = 0.75                                         # pixels nearer than this are the same depth (an outline between)


# ------------------------------------------------------------------ the model

def rot_x(degrees):
    """A turn about the across axis: positive swings a limb hanging down forward (toward +z, where the model faces)."""
    a = math.radians(-degrees)
    c, s = math.cos(a), math.sin(a)
    return np.array(((1, 0, 0, 0), (0, c, -s, 0), (0, s, c, 0), (0, 0, 0, 1)), np.float64)


def lean(degrees):
    """A turn about the across axis for a bone pointing up (the torso, the head): positive leans it forward."""
    return rot_x(-degrees)


def rot_y(degrees):
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return np.array(((c, 0, s, 0), (0, 1, 0, 0), (-s, 0, c, 0), (0, 0, 0, 1)), np.float64)


def rot_z(degrees):
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return np.array(((c, -s, 0, 0), (s, c, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)), np.float64)


def move(x, y, z):
    m = np.eye(4)
    m[:3, 3] = x, y, z
    return m


# bone: (parent, pivot in the parent's space, [(box middle, box half sizes, material, part)])
# Parts are drawn with an outline between them (the lower numbered side gets it when they are side by side).
TORSO, HEAD, ARM_L, ARM_R, LEG_L, LEG_R = range(1, 7)
BONES = {
    "hips": (None, (0, 9, 0), []),
    "torso": ("hips", (0, 0, 0), [((0, 6, 0), (6, 6, 3.5), "shirt", TORSO)]),
    "head": ("torso", (0, 12, 0), [((0, 4.5, 0.5), (4, 4.5, 4), "head", HEAD),
                                   ((0, 3.5, 5), (1, 1, 1), "skin", HEAD)]),           # the nose
    "arm_l": ("torso", (-8, 10, 0), [((0, -0.5, 0), (2, 2.5, 2), "shirt", ARM_L)]),
    "hand_l": ("arm_l", (0, -3, 0), [((0, -2, 0), (2, 2, 2), "skin", ARM_L)]),
    "arm_r": ("torso", (8, 10, 0), [((0, -0.5, 0), (2, 2.5, 2), "shirt", ARM_R)]),
    "hand_r": ("arm_r", (0, -3, 0), [((0, -2, 0), (2, 2, 2), "skin", ARM_R)]),
    "thigh_l": ("hips", (-2.5, 0, 0), [((0, -2, 0), (2, 2, 2), "trousers", LEG_L)]),
    "shin_l": ("thigh_l", (0, -4, 0), [((0, -2, 0), (2, 2, 2), "trousers", LEG_L)]),
    "thigh_r": ("hips", (2.5, 0, 0), [((0, -2, 0), (2, 2, 2), "trousers", LEG_R)]),
    "shin_r": ("thigh_r", (0, -4, 0), [((0, -2, 0), (2, 2, 2), "trousers", LEG_R)]),
}


# ------------------------------------------------------------------ the actions: a pose for how far through (0 to 1)

# The zombie: arms held out in front, a shambling walk, and attacks.

def zombie_arms(pose, forward, bend=10.0, sway=0.0):
    """Both arms out in front, `forward` degrees up from hanging, swaying `sway` degrees in turn."""
    pose["arm_l"] = rot_x(forward + sway)
    pose["arm_r"] = rot_x(forward - sway)
    pose["hand_l"] = pose["hand_r"] = rot_x(bend)


def standing(t):
    pose = {"torso": lean(6), "head": lean(-4)}
    zombie_arms(pose, 75)
    return pose


def crouching(t):
    pose = {"torso": lean(14), "head": lean(-12),
            "thigh_l": rot_x(70), "thigh_r": rot_x(70), "shin_l": rot_x(-95), "shin_r": rot_x(-95)}
    zombie_arms(pose, 55)
    return pose


def walking(t):
    """A shambling walk: the left leg forward at a quarter of the way, the right at three quarters."""
    s, c = math.sin(math.tau * t), math.cos(math.tau * t)
    pose = {"torso": lean(8) @ rot_z(3 * s), "head": lean(-16) @ rot_z(-4 * s),
            "thigh_l": rot_x(30 * s), "thigh_r": rot_x(-30 * s),
            "shin_l": rot_x(-45 * max(0.0, c)), "shin_r": rot_x(-45 * max(0.0, -c))}   # the knee bends swinging forward
    zombie_arms(pose, 75, sway=10 * s)
    return pose


def windup(t):
    """Rearing back, both arms going up over the head."""
    k = math.sin(t * math.pi / 2)                       # quick to start, slowing at the top
    pose = {"torso": lean(6 - 18 * k), "head": lean(-4 - 8 * k)}
    zombie_arms(pose, 75 + 90 * k, bend=10 + 25 * k)
    return pose


def strike(t):
    """Both arms brought down on whoever is in front, leaning into it."""
    k = 1 - (1 - min(1.0, t * 1.5)) ** 2               # most of the swing in the first pictures
    pose = {"torso": lean(-12 + 34 * k), "head": lean(-12 + 10 * k)}
    zombie_arms(pose, 165 - 125 * k, bend=35 - 30 * k)
    return pose


# The player: arms at the sides, swinging as they walk, and a proper squat (they do not attack with their arms).

def person_standing(t):
    return {"hand_l": rot_x(6), "hand_r": rot_x(6)}


def person_crouching(t):
    """Sitting back on the heels, the knees out to the sides (the legs are short: it is the knees that show it)."""
    return {"torso": lean(20), "head": lean(-14), "thigh_l": rot_z(-25) @ rot_x(90), "thigh_r": rot_z(25) @ rot_x(90),
            "shin_l": rot_x(-90), "shin_r": rot_x(-90), "arm_l": rot_x(40), "arm_r": rot_x(40),
            "hand_l": rot_x(10), "hand_r": rot_x(10)}


def person_walking(t):
    """A walk: the left leg forward at a quarter of the way, the right at three quarters, each arm swinging with the
    other leg."""
    s, c = math.sin(math.tau * t), math.cos(math.tau * t)
    return {"torso": lean(3) @ rot_z(2 * s), "head": lean(-2) @ rot_z(-2 * s),
            "thigh_l": rot_x(30 * s), "thigh_r": rot_x(-30 * s),
            "shin_l": rot_x(-45 * max(0.0, c)), "shin_r": rot_x(-45 * max(0.0, -c)),
            "arm_l": rot_x(-25 * s), "arm_r": rot_x(25 * s),
            "hand_l": rot_x(10 + 15 * max(0.0, -s)), "hand_r": rot_x(10 + 15 * max(0.0, s))}


HEAD_LOOK = 0.75                                    # of the angle looked up or down that the head tilts ...
TORSO_LOOK = 0.2                                    # ... and the body leans


def looking(pose, degrees):
    """`pose` looking `degrees` up (down below 0): the head tilted and the body leaning with it."""
    pose = dict(pose)
    pose["torso"] = pose.get("torso", np.eye(4)) @ lean(-degrees * TORSO_LOOK)
    pose["head"] = pose.get("head", np.eye(4)) @ lean(-degrees * HEAD_LOOK)
    return pose


# name: (the sheet its colors are taken from, {action: (pose for how far through it, pictures)}, the angles (degrees
# up) it looks at: all its rows again for each)
MODELS = {
    "zombie3d": ("zombie.png", {"standing": (standing, 1), "crouching": (crouching, 1), "walking": (walking, 8),
                                "windup": (windup, 3), "strike": (strike, 3)}, (0,)),
    "character3d": ("character.png", {"standing": (person_standing, 1), "crouching": (person_crouching, 1),
                                      "walking": (person_walking, 8)}, (-60, -30, 0, 30, 60)),
}


def bone_matrices(pose):
    """{bone: its matrix in the model's space} in `pose` ({bone: its turn about its pivot}), before ground_lift."""
    world = {}
    for name, (parent, pivot, _boxes) in BONES.items():          # (parents come first)
        base = world[parent] if parent else np.eye(4)
        world[name] = base @ move(*pivot) @ pose.get(name, np.eye(4))
    return world


def ground_lift(pose):
    """How far up the model in `pose` is moved to put its lowest point on GROUND."""
    world = bone_matrices(pose)
    corners = np.array([(x, y, z, 1) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], np.float64)
    return GROUND - min((world[name] @ move(*middle) @ (corners * np.append(half, 1)).T)[1].min()
                        for name, (_parent, _pivot, bones) in BONES.items() for middle, half, _, _ in bones)


def boxes(pose, turn):
    """[(model matrix, half sizes, material, part)] of the model in `pose` ({bone: its turn}), turned `turn` degrees
    about the up axis, its lowest point on GROUND."""
    world = bone_matrices(pose)
    lift = rot_y(turn) @ move(0, ground_lift(pose), 0)
    return [(lift @ world[name] @ move(*middle), np.array(half, np.float64), material, part)
            for name, (_parent, _pivot, bones) in BONES.items() for middle, half, material, part in bones]


# ------------------------------------------------------------------ drawing

class Palette:
    """The model's colors, taken from a sheet laid out like character.png (its front and back views). `at` is
    (view, x, y) -> (r, g, b) of the sheet's pixel (read with pygame when not given)."""

    def __init__(self, path, at=None):
        if at is None:
            import pygame
            sheet = pygame.image.load(path)
            sheet = sheet.convert(32, pygame.SRCALPHA) if not pygame.display.get_surface() else sheet.convert_alpha()
            at = lambda view, x, y: tuple(sheet.get_at((view * TILE + x, y)))[:3]
        self.outline = at(0, 10, 26)
        self.shirt = at(0, 16, 22)
        self.trousers = at(0, 12, 27)
        self.hair = at(4, 16, 5)
        face = [at(0, x, y) for x in range(13, 19) for y in range(2, 11)]
        darkest = min(face, key=sum)
        self.eyes = darkest
        self.skin = [c for c in face if c != darkest] or [at(0, 16, 8)]   # (mottled: every color the face has)


def hash_texel(*ints):
    h = 2166136261
    for i in ints:
        h = ((h ^ (int(i) & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
    return h


def surface_color(palette, material, axis, sign, point):
    """The color of a box's face (`axis` 0-2 and `sign`) at `point` (the box's own space) before shading."""
    if material == "shirt":
        return palette.shirt
    if material == "trousers":
        return palette.trousers
    u, v, w = point
    if material == "head":
        if (axis == 2 and sign < 0) or axis == 1 and sign > 0 or (axis == 0 and (v > 0.5 or w < -1.0)):
            return palette.hair
        if axis == 2 and sign > 0 and 0.5 <= v < 2.5 and (-3 <= u < -1 or 1 <= u < 3):
            return palette.eyes
    cell = hash_texel(axis, sign, math.floor(u), math.floor(v), math.floor(w), len(material))
    return palette.skin[cell % len(palette.skin)]


def render(model, palette):
    """One TILE square picture (an RGBA array [y, x]) of `model` (boxes), seen from the front (+z) without
    perspective, one unit a pixel, the figure's middle on the tile's middle."""
    xs = np.arange(TILE) + 0.5 - TILE / 2
    ys = TILE - (np.arange(TILE) + 0.5)
    px, py = np.meshgrid(xs, ys)
    origin = np.stack([px, py, np.full_like(px, 100.0), np.ones_like(px)], -1).reshape(-1, 4)
    direction = np.array((0.0, 0.0, -1.0, 0.0))
    n = origin.shape[0]
    depth = np.full(n, np.inf)
    part = np.zeros(n, np.int64)
    color = np.zeros((n, 3))
    for m, half, material, which in model:
        inv = np.linalg.inv(m)
        o = (inv @ origin.T).T[:, :3]
        d = (inv @ direction)[:3]
        with np.errstate(divide="ignore", invalid="ignore"):
            t1, t2 = (-half - o) / d, (half - o) / d
        t1 = np.where(np.isnan(t1), -np.inf, t1)
        t2 = np.where(np.isnan(t2), np.inf, t2)
        lo, hi = np.minimum(t1, t2), np.maximum(t1, t2)
        near, far = lo.max(1), hi.min(1)
        hit = (near <= far) & (far > 0) & (near < depth)
        if not hit.any():
            continue
        axis = lo.argmax(1)
        for i in np.flatnonzero(hit):
            a = axis[i]
            sign = -np.sign(d[a]) or 1.0
            point = o[i] + near[i] * d
            normal = np.zeros(3)
            normal[a] = sign
            lit = (m[:3, :3] @ normal) @ (LIGHT / np.linalg.norm(LIGHT))
            shade = next(b for floor, b in SHADES if lit >= floor)
            base = np.array(surface_color(palette, material, a, sign, point), np.float64)
            depth[i], part[i], color[i] = near[i], which, np.clip(base * shade, 0, 255)
    depth, part, color = depth.reshape(TILE, TILE), part.reshape(TILE, TILE), color.reshape(TILE, TILE, 3)
    solid = part > 0
    edge = np.zeros_like(solid)
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        other = np.roll(np.roll(part, dy, 0), dx, 1)
        other_depth = np.roll(np.roll(depth, dy, 0), dx, 1)
        if dy:
            (other[0] if dy > 0 else other[-1])[:] = 0
        else:
            (other[:, 0] if dx > 0 else other[:, -1])[:] = 0
        edge |= ~solid & (other > 0)                                            # around the figure
        with np.errstate(invalid="ignore"):                                    # (inf - inf: nothing either side)
            nearer = other_depth < depth - NEAR
            level = np.abs(other_depth - depth) <= NEAR
        edge |= solid & (other > 0) & (other != part) & (nearer | (level & (part < other)))   # between its parts
    rgba = np.zeros((TILE, TILE, 4), np.uint8)
    rgba[solid, :3] = color[solid].round().astype(np.uint8)
    rgba[solid, 3] = 255
    rgba[edge, :3] = palette.outline
    rgba[edge, 3] = 255
    return rgba


def bake(name):
    """(sheet surface, layout) of MODELS' `name`: a row per picture of each of its actions, VIEWS across, and those
    rows again for each of its looks."""
    import pygame
    source, actions, looks = MODELS[name]
    palette = Palette(os.path.join(ASSETS, source))
    rows, layout = [], {"views": VIEWS}
    if len(looks) > 1:
        layout["looks"] = list(looks)
    for look in looks:
        for action, (posed, count) in actions.items():
            layout.setdefault(action, list(range(len(rows), len(rows) + count)))   # (the first look's rows)
            for frame in range(count):
                pose = looking(posed((frame + 0.5) / count if count > 1 else 0.0), look)
                rows.append([render(boxes(pose, -45 * view), palette) for view in range(VIEWS)])
    sheet = pygame.Surface((TILE * VIEWS, TILE * len(rows)), pygame.SRCALPHA)
    for r, row in enumerate(rows):
        for v, picture in enumerate(row):
            tile = pygame.image.frombuffer(np.ascontiguousarray(picture).tobytes(), (TILE, TILE), "RGBA")
            sheet.blit(tile, (v * TILE, r * TILE))
    return sheet, layout


def main(names=None):
    import pygame
    pygame.init()
    for name in names or MODELS:
        if name not in MODELS:
            sys.exit(f"no model {name!r} (there are: {', '.join(MODELS)})")
        sheet, layout = bake(name)
        os.makedirs(BAKED, exist_ok=True)
        out = os.path.join(BAKED, name)
        pygame.image.save(sheet, out + ".png")
        with open(out + ".json", "w", encoding="utf-8") as f:
            json.dump(layout, f, indent=1)
        print("wrote", out + ".png", "and", out + ".json", f"({sheet.get_height() // TILE} rows of {VIEWS} views)")


if __name__ == "__main__":
    main(sys.argv[1:])
