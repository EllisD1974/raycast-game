"""Generates assets/character.png: the pictures of a player seen by someone else (see character.py).

Run once:  python make_character.py            (refuses to overwrite an existing character.png; one made before
                                               there were crouching or walking pictures gets those rows added, the
                                               rows it has kept as they are)
           python make_character.py --force    regenerates it, replacing any hand-made changes
           python make_character.py assets/zombie.png     the same for another sheet laid out like it (an enemy's)

The sheet is six rows of 5 tiles of 32x32 pixels: the character standing (top row), crouching (second row), and
walking: stepping with the viewer's left foot (third row) and with the right (fourth row), each seen from the front,
turned a bit, in profile, turned away and from the back (the other three views are these mirrored). A crouching player
is drawn on the same size of tile as a standing one, so the crouching figure stands on the tile's bottom edge and only
reaches about two thirds of the way up (its head where a crouching body's top is). Then two rows of attacking (an
enemy's): winding up (fifth row) and striking (bottom row). The walking rows are made from the standing row
(character.draw_step: only the legs, rows 25 down, move), and so are the attacking ones (draw_attack: the body and
arms drawn again in the sheet's own colors); which row shows, and for how long, is up to the game (character.pose
and zombies.enemy_pose), not the sheet. A sheet with fewer rows still works: the game makes the missing ones.
Edit it in any image editor, keeping a transparent background. Paint the shirt (and anything else that should take
the player's color) in pure magenta (255, 0, 255): character.py swaps that for each player's shirt.
"""
import os
import sys

import pygame

TILE = 32
VIEWS = 5
ROWS = 6                                            # standing, crouching, stepping left and right, winding up, striking
SHIRT = (255, 0, 255)                               # the color character.py replaces with a player's own
SKIN = (235, 190, 150)
HAIR = (90, 60, 40)
TROUSERS = (50, 55, 90)
OUTLINE = (20, 20, 28)
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "character.png")

# body x and width, arm x positions, head x and width, eye x positions, hair height (0 for none), per view
SHAPES = {
    0: (10, 12, (6, 22), 12, 8, (14, 18), 0),
    1: (11, 10, (8, 21), 11, 9, (12, 16), 0),
    2: (12, 8, (14,), 12, 8, (13,), 0),
    3: (11, 10, (8, 21), 12, 9, (), 5),
    4: (10, 12, (6, 22), 12, 8, (), 9),
}


def painter(tile):
    def block(x, y, w, h, color):
        pygame.draw.rect(tile, OUTLINE, (x - 1, y - 1, w + 2, h + 2))
        pygame.draw.rect(tile, color, (x, y, w, h))
    return block


def draw_head(tile, block, view, top):
    """The head with its top at row `top`: face, hair, the nose in profile, the eyes."""
    _body_x, _body_w, _arms, head_x, head_w, eyes, hair = SHAPES[view]
    block(head_x, top, head_w, 9, SKIN)
    if hair:
        block(head_x, top, head_w, hair, HAIR)
    if view == 2:
        block(10, top + 4, 2, 3, SKIN)                              # nose, pointing the way the character faces
    for x in eyes:
        pygame.draw.rect(tile, OUTLINE, (x, top + 3, 1, 2))


def draw_view(view):
    """One standing picture: view 0 the front, 1 turned a bit to the viewer's left, 2 in profile, 3 turned away,
    4 the back."""
    tile = pygame.Surface((TILE, TILE), pygame.SRCALPHA)
    block = painter(tile)
    body_x, body_w, arms, *_head = SHAPES[view]
    profile = view == 2
    for x in (13, 17) if profile else (11, 17):                     # legs
        block(x, 23, 3 if profile else 4, 8, TROUSERS)
    block(body_x, 12, body_w, 12, SHIRT)                            # body, then arms (in front of it in profile)
    for x in arms:
        block(x, 12, 4, 9, SHIRT)
    draw_head(tile, block, view, 2)
    return tile


def draw_crouched_view(view):
    """One crouching picture, the same views as draw_view: knees bent and apart, the body low and a little hunched,
    the arms resting forward on the knees. The figure is about 22 pixels tall, standing on the tile's bottom edge."""
    tile = pygame.Surface((TILE, TILE), pygame.SRCALPHA)
    block = painter(tile)
    body_x, body_w, arms, *_head = SHAPES[view]
    if view == 2:                                                   # in profile, facing the viewer's left
        block(16, 27, 5, 4, TROUSERS)                               # the back leg, folded under the hips
        block(13, 19, 7, 7, SHIRT)                                  # the body, hunched forward
        block(7, 24, 12, 3, TROUSERS)                               # the thigh, out level to the knee
        block(7, 26, 3, 5, TROUSERS)                                # the shin, straight down to the foot
        block(7, 21, 9, 3, SHIRT)                                   # the arm, reaching forward over the knee
        draw_head(tile, block, view, 10)
        return tile
    spread = 2 if view in (1, 3) else 0                             # turned a bit: the knees look closer together
    hips = body_x + body_w // 2
    for side in (-1, 1):                                            # each leg: thigh out to a wide knee, shin down
        knee = hips + side * (11 - spread) - (3 if side > 0 else 0)
        block(min(hips, knee), 24, abs(hips - knee) + 3, 3, TROUSERS)
        block(knee, 26, 3, 5, TROUSERS)
    block(body_x, 18, body_w, 7, SHIRT)                             # the body, short and hunched between the knees
    for x in arms:                                                  # the forearms, resting on the knees
        block(x + (2 if x < body_x else -2), 20, 3, 5, SHIRT)
    draw_head(tile, block, view, 10)
    return tile


def draw_attack(standing, view, strike):
    """A picture of attacking made from a `standing` one laid out as draw_view draws it (the colors are the sheet's
    own: its shirt, arms and outline): the body and arms drawn again, the head and legs kept. Winding up (`strike`
    False) the arms are raised beside the head, in profile the arm is pulled back; striking they reach out at whoever
    is in front, short seen end on from the front or back, long in profile."""
    tile = standing.copy()
    body_x, body_w, arms, head_x, head_w, *_face = SHAPES[view]
    shirt = standing.get_at((body_x, 22))                           # (below the arms)
    arm = standing.get_at((arms[0] + 1, 16))
    outline = standing.get_at((body_x - 1, 23))

    def block(x, y, w, h, color):
        pygame.draw.rect(tile, outline, (x - 1, y - 1, w + 2, h + 2))
        pygame.draw.rect(tile, color, (x, y, w, h))

    for x in arms:                                                  # the arms as they stood, gone
        tile.fill((0, 0, 0, 0), (x - 1, 11, 6, 11))
    block(body_x, 12, body_w, 12, shirt)
    if view == 2:                                                   # in profile, facing the viewer's left
        if strike:
            block(4, 13, 13, 4, arm)                                # out in front, past the face
        else:
            block(17, 13, 8, 4, arm)                                # drawn back behind the shoulder
    else:
        for x in arms:
            if strike:
                block(x + (1 if x < body_x else -1), 12, 4, 5, arm)    # reaching toward (or away from) the viewer
            else:
                block(x, 4, 4, 9, arm)                              # up beside the head
    tile.blit(standing, (head_x - 1, 0), (head_x - 1, 0, head_w + 2, 12))   # the head as it was, over the arms
    if view == 2:
        tile.blit(standing, (0, 0), (0, 0, head_x - 1, 12))         # (the nose, in front of the face)
    return tile


def existing_rows(path):
    """The rows of an existing sheet at `path` (any of them may have been edited), on a transparent background; None
    if there is none or it is not laid out like this one."""
    if not os.path.exists(path):
        return None
    sheet = pygame.image.load(path)
    if sheet.get_width() != TILE * VIEWS or sheet.get_height() not in range(TILE, TILE * ROWS + 1, TILE):
        return None
    rows = []
    for row in range(sheet.get_height() // TILE):
        picture = pygame.Surface((TILE * VIEWS, TILE), pygame.SRCALPHA)   # (a color-keyed sheet's key: transparent)
        picture.blit(sheet, (0, 0), (0, row * TILE, TILE * VIEWS, TILE))
        rows.append(picture)
    return rows


def main():
    from character import draw_pose                                # (character imports this module)
    force = "--force" in sys.argv
    paths = [arg for arg in sys.argv[1:] if arg != "--force"]
    path = os.path.abspath(paths[0]) if paths else PATH
    rows = None if force else existing_rows(path)
    if rows is None and os.path.exists(path) and not force:
        sys.exit(f"{path} is not a sheet this script knows - pass --force to replace it")
    if rows is not None and len(rows) == ROWS:
        sys.exit(f"{path} already has all its rows - pass --force to replace it")
    kept = len(rows or [])
    sheet = pygame.Surface((TILE * VIEWS, TILE * ROWS), pygame.SRCALPHA)
    for index, row in enumerate(rows or []):
        sheet.blit(row, (0, index * TILE))                         # (edited rows stay as they were)
    for view in range(VIEWS):
        if kept < 1:
            sheet.blit(draw_view(view), (view * TILE, 0))
        standing = sheet.subsurface((view * TILE, 0, TILE, TILE))
        for row in range(max(1, kept), ROWS):
            sheet.blit(draw_pose(standing, view, row), (view * TILE, row * TILE))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pygame.image.save(sheet, path)
    print("wrote", path, f"(added rows {kept + 1} to {ROWS})" if kept else "")


if __name__ == "__main__":
    main()
