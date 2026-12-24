"""A very basic character picture for other players: a little person seen from any side.

Sprites are tiles in the texture array, so these are made here and appended after the atlas's own
tiles (see main.py). The pictures are drawn in assets/character.png (see make_character.py); each
shirt color (so players can be told apart) gets its own copy with the shirt recolored: VIEWS
pictures standing, from the front round to the back, then VIEWS crouching, then VIEWS for each of the two steps of
walking (PICTURES per shirt). The one drawn follows which way the player faces relative to the viewer, whether they
crouch, and while they walk, how far they have walked (pose).

Other pictures in assets/ laid out the same way are sprite sheets for enemies (sheet_names): each adds one
copy, PICTURES tiles, after the players' (sheet_tiles; enemies pick theirs with Enemy.sheet).
"""
import functools
import math
import os

import pygame

from constants import TILE
from make_character import draw_attack, draw_crouched_view

SHIRTS = [(200, 60, 60), (60, 120, 210), (70, 170, 80), (225, 190, 60),
          (160, 90, 200), (230, 130, 50), (70, 190, 190), (210, 210, 210)]
VIEWS = 8                                           # pictures per pose: 45 degrees apart
POSES = 6                                           # standing, crouching, the two steps of walking, and attacking
STANDING, CROUCHING, STEP_LEFT, STEP_RIGHT, WINDUP, STRIKE = range(POSES)
WALK_CYCLE = (STEP_LEFT, STANDING, STEP_RIGHT, STANDING)    # the pictures of walking, one after another
STRIDE = 0.3                                        # cells walked while each picture of WALK_CYCLE shows
PICTURES = VIEWS * POSES                            # pictures per shirt
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
SHEET_PATH = os.path.join(ASSETS, "character.png")
NOT_SHEETS = ("character", "textures")              # pictures in assets/ that are not enemies' sprite sheets
SHEET_TILE = 32                                     # the sheet's tiles; scaled to TILE when that differs
SHEET_VIEWS = VIEWS // 2 + 1                        # front, turned, profile, turned away, back
LEG_TOP = 25                                        # the legs: the sheet's rows from this one down (make_character.py)
LIFT = 2                                            # pixels a made stepping leg's foot is raised (seen from the front)
SPREAD = 2                                          # ... and its feet are apart (in profile)
SHIRT_MARK = (255, 0, 255)                          # the sheet's pixels of this color are the player's shirt
ENEMY_SHIRT = 2                                     # the shirt enemies wear (green)


def character_tiles(path=SHEET_PATH):
    """PICTURES pictures per shirt color (shirt by shirt, pose by pose: VIEWS of each, see character_view),
    transparent around the figure. A sheet without some of the rows of poses gets them made (sheet_poses)."""
    poses = sheet_poses(path)
    return [picture for shirt in SHIRTS for pose in poses for picture in draw_views(pose, shirt)]


@functools.lru_cache(maxsize=None)
def sheet_names(folder=ASSETS):
    """The enemies' sprite sheets: the names of the pictures in `folder` laid out like character.png (other than
    NOT_SHEETS), in order. Their tiles follow the players' in that order (sheet_tiles)."""
    names = []
    for entry in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        name, ext = os.path.splitext(entry)
        if ext.lower() != ".png" or name in NOT_SHEETS:
            continue
        try:
            size = pygame.image.load(os.path.join(folder, entry)).get_size()
        except pygame.error:
            continue
        if size[0] == SHEET_TILE * SHEET_VIEWS and size[1] in range(SHEET_TILE, SHEET_TILE * POSES + 1, SHEET_TILE):
            names.append(name)
    return tuple(names)


def sheet_tiles(folder=ASSETS):
    """PICTURES pictures for each of sheet_names, sheet by sheet (as character_tiles' for one shirt: its
    SHIRT_MARK pixels, if any, in an enemy's green)."""
    return [picture for name in sheet_names(folder) for pose in sheet_poses(os.path.join(folder, name + ".png"))
            for picture in draw_views(pose, SHIRTS[ENEMY_SHIRT])]


def sheet_poses(path):
    """The pictures of a sheet laid out like character.png: [standing views, crouching views, views of each step of
    walking, winding up an attack, striking], each SHEET_VIEWS pictures TILE square. Rows the sheet does not have are
    made (draw_pose)."""
    sheet = pygame.image.load(path)
    if sheet.get_width() != SHEET_TILE * SHEET_VIEWS or sheet.get_height() not in range(SHEET_TILE,
                                                                                        SHEET_TILE * POSES + 1,
                                                                                        SHEET_TILE):
        raise ValueError(f"{path} should be {SHEET_VIEWS} tiles of {SHEET_TILE}x{SHEET_TILE} in a row, standing, "
                         "then the same again crouching under them, and if it has them, stepping with the left foot, "
                         "with the right, winding up an attack and striking")
    sheet = sheet.convert_alpha() if pygame.display.get_surface() else sheet.convert(32, pygame.SRCALPHA)
    poses = [[sheet.subsurface((view * SHEET_TILE, row * SHEET_TILE, SHEET_TILE, SHEET_TILE)).copy()
              for view in range(SHEET_VIEWS)] for row in range(sheet.get_height() // SHEET_TILE)]
    while len(poses) < POSES:
        poses.append([draw_pose(poses[STANDING][view], view, len(poses)) for view in range(SHEET_VIEWS)])
    if SHEET_TILE != TILE:
        poses = [[pygame.transform.scale(view, (TILE, TILE)) for view in pose] for pose in poses]
    return poses


def draw_pose(standing, view, posed):
    """The picture of pose `posed` (one of POSES other than STANDING) in `view` (0 to SHEET_VIEWS - 1) for a sheet
    that does not draw it, made from its `standing` picture: crouching as make_character.py draws it, the steps of
    walking with draw_step, attacking with make_character.draw_attack."""
    if posed == CROUCHING:
        return draw_crouched_view(view)
    if posed in (STEP_LEFT, STEP_RIGHT):
        return draw_step(standing, view, posed - STEP_LEFT)
    return draw_attack(standing, view, posed == STRIKE)


def draw_step(standing, view, foot):
    """A picture of walking made from a `standing` one (SHEET_TILE square, its legs from LEG_TOP down, either side of
    the middle as make_character.py draws them), stepping with the viewer's left foot (`foot` 0) or right (1): seen
    from the front or back that foot is raised LIFT pixels, in profile (view 2, facing the viewer's left) the feet are
    SPREAD pixels apart each way, more the lower down the leg."""
    picture = standing.copy()
    legs = standing.subsurface((0, LEG_TOP, SHEET_TILE, SHEET_TILE - LEG_TOP)).copy()
    rows, middle = legs.get_height(), SHEET_TILE // 2
    background = standing.get_at((0, SHEET_TILE - 1))   # (transparent, or a sheet's own backdrop)
    if view == 2:
        picture.fill(background, (0, LEG_TOP, SHEET_TILE, rows))
        for row in range(rows):
            apart = round(SPREAD * (row + 1) / rows)
            picture.blit(legs, (middle + apart, LEG_TOP + row), (middle, row, SHEET_TILE - middle, 1))
            picture.blit(legs, (-apart, LEG_TOP + row), (0, row, middle + 1, 1))
        return picture
    left = 0 if foot == 0 else middle
    picture.fill(background, (left, LEG_TOP, middle, rows))
    picture.blit(legs, (left, LEG_TOP), (left, LIFT, middle, rows - LIFT))
    return picture


def pose(crouched=False, walked=0.0, walking=False):
    """Which of the POSES a character is drawn in: crouching, or while `walking`, the picture of WALK_CYCLE that
    `walked` (cells, all told) has come to, or standing."""
    if crouched:
        return CROUCHING
    if not walking:
        return STANDING
    return WALK_CYCLE[int(walked / STRIDE) % len(WALK_CYCLE)]


class Strides:
    """How far characters known only by where they are shown (other players, on a joiner's screen) have walked, for
    their pose: the distance between where each was shown one time and the next, unless that is a jump of more than
    TELEPORT (a respawn)."""
    TELEPORT = 1.0              # cells
    WALKING = 0.5               # cells per second: slower than this is standing

    def __init__(self):
        self.seen = {}          # key -> (x, y, time, walked, walking)

    def pose(self, key, x, y, now, crouched=False):
        """The pose of the character `key`, shown at (x, y) at time `now` (seconds)."""
        walked, walking = 0.0, False
        last = self.seen.get(key)
        if last is not None:
            was_x, was_y, then, walked, walking = last
            if now != then:
                moved = math.hypot(x - was_x, y - was_y)
                if moved > self.TELEPORT or now < then:
                    moved = 0.0
                walked += moved
                walking = moved > self.WALKING * abs(now - then)
        self.seen[key] = (x, y, now, walked, walking)
        return pose(crouched, walked, walking)


def character_view(viewer_angle, angle):
    """Which of a character's VIEWS the viewer sees when looking along `viewer_angle` at someone facing
    `angle`: 0 is the front (facing the viewer), 2 facing the viewer's left, 4 the back, 6 facing their right."""
    turn = (angle - viewer_angle - math.pi) % math.tau
    return round(turn / (math.tau / VIEWS)) % VIEWS


def draw_views(turned, shirt):
    """The VIEWS pictures of one character in `shirt`, from the front round to the back. The right-hand
    ones (5 to 7) are the left-hand ones (3 to 1) mirrored."""
    left = [tint(view, shirt) for view in turned]
    return left + [pygame.transform.flip(left[VIEWS - view], True, False) for view in range(len(left), VIEWS)]


def tint(picture, shirt):
    """A copy of `picture` with its shirt-colored pixels (SHIRT_MARK) in `shirt`."""
    picture = picture.copy()
    rgb = pygame.surfarray.pixels3d(picture)
    rgb[(rgb == SHIRT_MARK).all(axis=2)] = shirt
    del rgb                                         # let go of the surface's pixels
    return picture
