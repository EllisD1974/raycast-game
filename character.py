"""A very basic character picture for other players: a little person seen from any side.

Sprites are tiles in the texture array, so these are made here and appended after the atlas's own
tiles (see main.py). The pictures are drawn in assets/character.png (see make_character.py); each
shirt color (so players can be told apart) gets its own copy with the shirt recolored: VIEWS
pictures standing, from the front round to the back, then VIEWS crouching, then VIEWS for each of the two steps of
walking, winding up an attack and striking (PICTURES per shirt). The one drawn follows which way the player faces
relative to the viewer and what they are doing (pose).

The players are drawn from the sheet baked from their 3D model, assets/baked/character3d.png, laid out as its .json says
(see below), its pictures per shirt player_pictures(); character.png (the "classic" sheet: choose_players) only when that
one is missing.

Other pictures in assets/ (and assets/baked/, the sheets bake_sprites.py makes) laid out the same way are sprite sheets
for enemies (sheet_names): each adds one copy after
the players' (sheet_tiles; enemies pick theirs with Enemy.sheet). A sheet may instead come with a .json file of the
same name saying how it is laid out (load_layout): how many views a row has (5, the others mirrored, or all 8) and
which rows are the pictures of each of the ACTIONS, one after another (a sheet baked from a 3D model has many: see
bake_sprites.py).

A baked sheet may also draw its rows again for each of a few angles the character looks up or down (its "looks"): the
game shows the set nearest the angle a player looks at (look_block). Every other sheet has one set, looking ahead.

What a character is doing is a pose: one of the ACTIONS, plus how far through it they are (0 to 1, the fraction),
which picks one of that action's pictures (frame_row). How long that takes is up to the game (pose,
zombies.enemy_pose), not the sheet: a sheet with more pictures of walking shows them over the same walk.
"""
import functools
import json
import math
import os

import pygame

from constants import TILE
from make_character import draw_attack, draw_crouched_view

SHIRTS = [(200, 60, 60), (60, 120, 210), (70, 170, 80), (225, 190, 60),
          (160, 90, 200), (230, 130, 50), (70, 190, 190), (210, 210, 210)]
VIEWS = 8                                           # pictures per row: 45 degrees apart
ROWS = 6                                            # the rows of a sheet laid out like character.png:
ROW_STANDING, ROW_CROUCHING, ROW_STEP_LEFT, ROW_STEP_RIGHT, ROW_WINDUP, ROW_STRIKE = range(ROWS)
ACTIONS = ("standing", "crouching", "walking", "windup", "strike")  # what a character is doing (a pose's whole part)
STANDING, CROUCHING, WALKING, WINDUP, STRIKE = range(len(ACTIONS))
CLASSIC = ((ROW_STANDING,), (ROW_CROUCHING,), (ROW_STEP_LEFT, ROW_STANDING, ROW_STEP_RIGHT, ROW_STANDING),
           (ROW_WINDUP,), (ROW_STRIKE,))           # the rows of each action, of a sheet laid out like character.png
WALK_CYCLE = 1.2                                    # cells walked in a step with each foot (one time through walking)
PICTURES = VIEWS * ROWS                             # pictures per shirt, of a sheet laid out like character.png
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
SHEET_PATH = os.path.join(ASSETS, "character.png")
BAKED = "baked"                                     # assets/' folder of the sheets baked from 3D models (bake_sprites.py)
PLAYER_SHEETS = {"classic": "character", "3d": "character3d"}   # the players' sprite sheets (choose_players)
NOT_SHEETS = tuple(PLAYER_SHEETS.values()) + ("textures",)  # pictures in assets/ that are not enemies' sheets
SHEET_TILE = 32                                     # the sheet's tiles; scaled to TILE when that differs
SHEET_VIEWS = VIEWS // 2 + 1                        # front, turned, profile, turned away, back (the rest mirrored)
LEG_TOP = 25                                        # the legs: the sheet's rows from this one down (make_character.py)
LIFT = 2                                            # pixels a made stepping leg's foot is raised (seen from the front)
SPREAD = 2                                          # ... and its feet are apart (in profile)
SHIRT_MARK = (255, 0, 255)                          # the sheet's pixels of this color are the player's shirt
ENEMY_SHIRT = 2                                     # the shirt enemies wear (green)


def sheet_path(name, folder=ASSETS):
    """The picture of sprite sheet `name`: in `folder`'s BAKED folder if it was baked there, else in `folder`."""
    baked = os.path.join(folder, BAKED, name + ".png")
    return baked if os.path.exists(baked) else os.path.join(folder, name + ".png")


_players = ["character"]                            # the name of the players' sheet in use (choose_players)


def choose_players(style):
    """Draw the players from the sheet of PLAYER_SHEETS `style` ("3d", as the game does, or "classic"; the classic
    one for anything else, or when that sheet is not there) from the next time the textures are made
    (character_tiles). Returns the sheet's name."""
    name = PLAYER_SHEETS.get(style, PLAYER_SHEETS["classic"])
    if not os.path.exists(sheet_path(name)):
        name = PLAYER_SHEETS["classic"]
    _players[0] = name
    return name


choose_players("3d")                                # (the players' sheet the game draws them from)


def player_sheet():
    """The name of the players' sheet in use (choose_players)."""
    return _players[0]


@functools.lru_cache(maxsize=None)
def _player_layout(name):
    return load_layout(sheet_path(name))


def player_pictures():
    """How many pictures each shirt has in the players' sheet in use: VIEWS for each of its rows."""
    return VIEWS * _player_layout(player_sheet())[1]


def player_actions():
    """The rows of each of ACTIONS in the players' sheet in use (load_layout), in the set of rows looking ahead."""
    return _player_layout(player_sheet())[2]


def player_look_row(pitch):
    """The first row of the set of rows in the players' sheet in use for looking `pitch` radians up (down below 0)."""
    _views, rows, _actions, looks = _player_layout(player_sheet())
    return look_block(looks, pitch) * (rows // len(looks))


def look_block(looks, pitch):
    """Which of `looks` (degrees up, one for each set of a sheet's rows) is nearest looking `pitch` radians up."""
    degrees = math.degrees(pitch)
    return min(range(len(looks)), key=lambda i: abs(looks[i] - degrees))


def character_tiles(path=None):
    """player_pictures() pictures per shirt color (shirt by shirt, row by row: VIEWS of each, see character_view),
    transparent around the figure, from the players' sheet in use (or the one at `path`). A sheet laid out like
    character.png without some of the rows gets them made (sheet_poses)."""
    poses = sheet_poses(path or sheet_path(player_sheet()))
    return [picture for shirt in SHIRTS for pose in poses for picture in draw_views(pose, shirt)]


def load_layout(path):
    """(views, rows, actions, looks) of the sheet at `path` (a .png): how many views each row has (SHEET_VIEWS or
    VIEWS), how many rows it has once those it does not draw are made, the rows of each of the ACTIONS, in order,
    and the angles (degrees up) it is drawn looking at, a set of rows for each. A sheet with a .json file of the same
    name is laid out as that says ({"views": 8, "walking": [2, 3, ...], "looks": [-30, 0, 30], ...}: an action it
    does not give shows the standing rows, and standing is row 0 unless it says; the actions' rows are those of the
    first set, each other set the same rows again after it, in the order of the looks, which are [0] unless it says);
    one without is laid out like character.png (CLASSIC; the rows it does not have are made: sheet_poses). Raises
    ValueError for a picture that is not a sheet."""
    width, height = pygame.image.load(path).get_size()
    side = os.path.splitext(path)[0] + ".json"
    if not os.path.exists(side):
        if width != SHEET_TILE * SHEET_VIEWS or height not in range(SHEET_TILE, SHEET_TILE * ROWS + 1, SHEET_TILE):
            raise ValueError(f"{path} should be {SHEET_VIEWS} tiles of {SHEET_TILE}x{SHEET_TILE} in a row, "
                             "standing, then the same again crouching under them, and if it has them, stepping with "
                             "the left foot, with the right, winding up an attack and striking (or come with a .json "
                             "file saying how it is laid out)")
        return SHEET_VIEWS, ROWS, CLASSIC, (0.0,)
    try:
        with open(side, encoding="utf-8") as f:
            data = json.load(f)
        views = int(data.get("views", SHEET_VIEWS))
        drawn = height // SHEET_TILE
        standing = tuple(int(r) for r in data.get("standing", [0]))
        actions = tuple(tuple(int(r) for r in data.get(name, [])) or standing for name in ACTIONS)
        looks = tuple(float(a) for a in data.get("looks", [0])) or (0.0,)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        raise ValueError(f"{side}: {e}") from e
    if views not in (SHEET_VIEWS, VIEWS) or width != SHEET_TILE * views or height % SHEET_TILE or not drawn:
        raise ValueError(f"{path} should be {views} tiles of {SHEET_TILE}x{SHEET_TILE} in a row (as {side} says)")
    if drawn % len(looks):
        raise ValueError(f"{path} has {drawn} rows, not the same number for each of its {len(looks)} looks")
    if not all(0 <= r < drawn // len(looks) for rows in actions for r in rows):
        raise ValueError(f"{side} names rows {path} does not have (it has {drawn // len(looks)} for each look)")
    return views, drawn, actions, looks


@functools.lru_cache(maxsize=None)
def sheet_layouts(folder=ASSETS):
    """((name, rows, actions) of each of the enemies' sprite sheets: the pictures in `folder` and its BAKED folder
    laid out like character.png or as their .json says (load_layout), other than NOT_SHEETS), in order of name, the
    actions' rows those of the set looking ahead (enemies do not look up or down). Their tiles follow the players' in
    that order (sheet_tiles), VIEWS for each row."""
    names = set()
    for place in (folder, os.path.join(folder, BAKED)):
        for entry in os.listdir(place) if os.path.isdir(place) else []:
            name, ext = os.path.splitext(entry)
            if ext.lower() == ".png" and name not in NOT_SHEETS:
                names.add(name)
    sheets = []
    for name in sorted(names):
        try:
            _views, rows, actions, looks = load_layout(sheet_path(name, folder))
        except (pygame.error, ValueError):
            continue
        ahead = look_block(looks, 0.0) * (rows // len(looks))
        sheets.append((name, rows, tuple(tuple(ahead + r for r in action) for action in actions)))
    return tuple(sheets)


def sheet_names(folder=ASSETS):
    """The names of the enemies' sprite sheets (sheet_layouts)."""
    return tuple(name for name, _rows, _actions in sheet_layouts(folder))


def sheet_tiles(folder=ASSETS):
    """VIEWS pictures for each row of each of sheet_layouts, sheet by sheet (as character_tiles' for one shirt: its
    SHIRT_MARK pixels, if any, in an enemy's green)."""
    return [picture for name in sheet_names(folder) for pose in sheet_poses(sheet_path(name, folder))
            for picture in draw_views(pose, SHIRTS[ENEMY_SHIRT])]


def sheet_poses(path):
    """The rows of pictures of a sheet (load_layout), each its views TILE square. A sheet laid out like character.png
    gets the rows it does not have made (draw_pose)."""
    views, rows, _actions, _looks = load_layout(path)
    sheet = pygame.image.load(path)
    sheet = sheet.convert_alpha() if pygame.display.get_surface() else sheet.convert(32, pygame.SRCALPHA)
    poses = [[sheet.subsurface((view * SHEET_TILE, row * SHEET_TILE, SHEET_TILE, SHEET_TILE)).copy()
              for view in range(views)] for row in range(sheet.get_height() // SHEET_TILE)]
    while len(poses) < rows:
        poses.append([draw_pose(poses[ROW_STANDING][view], view, len(poses)) for view in range(views)])
    if SHEET_TILE != TILE:
        poses = [[pygame.transform.scale(view, (TILE, TILE)) for view in pose] for pose in poses]
    return poses


def draw_pose(standing, view, row):
    """The picture of `row` (one of a sheet laid out like character.png's ROWS, other than ROW_STANDING) in `view` (0
    to SHEET_VIEWS - 1) for a sheet that does not draw it, made from its `standing` picture: crouching as
    make_character.py draws it, the steps of walking with draw_step, attacking with make_character.draw_attack."""
    if row == ROW_CROUCHING:
        return draw_crouched_view(view)
    if row in (ROW_STEP_LEFT, ROW_STEP_RIGHT):
        return draw_step(standing, view, row - ROW_STEP_LEFT)
    return draw_attack(standing, view, row == ROW_STRIKE)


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
    """The pose a character is drawn in (one of ACTIONS plus how far through it, see the module's description):
    crouching, or while `walking`, as far through a WALK_CYCLE as `walked` (cells, all told) has come, or standing."""
    if crouched:
        return float(CROUCHING)
    if not walking:
        return float(STANDING)
    return WALKING + walked / WALK_CYCLE % 1.0


def frame_row(actions, posed):
    """The row of a sheet whose ACTIONS have the rows `actions` (load_layout) showing pose `posed`: the action's row
    as far through its rows as the pose is through the action (standing's first for an action it does not know)."""
    action = int(posed)
    rows = actions[action] if 0 <= action < len(actions) else actions[STANDING]
    return rows[min(len(rows) - 1, max(0, int((posed - action) * len(rows))))]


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
    """The VIEWS pictures of one character in `shirt`, from the front round to the back. Unless the sheet draws them
    all, the right-hand ones (5 to 7) are the left-hand ones (3 to 1) mirrored."""
    left = [tint(view, shirt) for view in turned]
    return left + [pygame.transform.flip(left[VIEWS - view], True, False) for view in range(len(left), VIEWS)]


def tint(picture, shirt):
    """A copy of `picture` with its shirt-colored pixels in `shirt`: SHIRT_MARK, and darker shades of it (as a baked
    sheet's shading leaves it) in the same shade of `shirt`."""
    picture = picture.copy()
    rgb = pygame.surfarray.pixels3d(picture)
    red, green, blue = (rgb[..., i].astype(int) for i in range(3))
    marked = (green == 0) & (red == blue) & (red > 0)
    rgb[marked] = (red[marked, None] * shirt / 255).round().astype(rgb.dtype)
    del rgb                                         # let go of the surface's pixels
    return picture
