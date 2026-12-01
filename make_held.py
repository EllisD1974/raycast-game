"""Paints the pictures of guns in other players' hands (see game.held_sprite) into the global texture sheet "weapons"
(assets/sheets/weapons.png; see sheets.py), where the maps' gun pictures are.

Run once:  python make_held.py            (paints only slots that still hold the "missing texture" checker)
           python make_held.py --force    paints over the slots whatever is in them

Each gun gets two tiles, drawn at the scale of the character pictures (assets/character.png: a 32 pixel tile is a
whole player), not the big first-person pictures at the bottom of the screen:

    side      seen from the side, the muzzle pointing to the tile's left (held by someone facing the viewer's left;
              the game mirrors and narrows it as they turn), in row SIDE_ROW
    end on    seen along the barrel (held by someone facing the viewer, or facing away), in row END_ROW

in the same columns as the first-person pictures in the sheet's last row (shotgun, pistol, MP5, sniper rifle,
rocket launcher, crossbow, ray gun, knife). A tile's map id counts from the sheet's first (sheets.Sheet.first), so
the printout says which ids were painted. The hand holds the gun at the middle of the tile (pixel HAND): the
grip's top is drawn there, so the game puts that pixel in the character's hand. Hand-edit the tiles freely after,
keeping the grip at HAND; a gun's Held pictures (the editor's Guns section) pick which tiles a gun uses.
"""
import sys

import pygame

import sheets
from make_atlas import missing

TILE = 32
COLUMNS = 16
SIDE_ROW, END_ROW = 10, 11
HAND = (16, 16)                                     # the pixel of a tile the character's hand holds
SHEET_NAME = "weapons"                              # the global texture sheet painted into

PALETTE = {
    "K": (0, 0, 0),             # the black guns (pistol, MP5, sniper rifle)
    "g": (58, 58, 64),          # their highlights
    "m": (150, 150, 150),       # shotgun barrel
    "M": (119, 119, 119),
    "w": (153, 100, 22),        # wood
    "W": (110, 72, 16),
    "G": (58, 104, 28),         # rocket launcher
    "D": (47, 84, 22),
    "L": (86, 140, 46),
    "b": (158, 158, 158),       # bow, blade
    "B": (118, 118, 122),
    "s": (215, 215, 220),       # shine
    "y": (255, 199, 0),         # ray gun
    "r": (122, 0, 0),
    "R": (175, 35, 35),
    "c": (60, 130, 220),
    "h": (45, 35, 30),          # knife handle
    "o": (20, 20, 28),          # outline (as the character's)
}

# name: (side picture, its grip pixel, end-on picture, its grip pixel). "." is see-through.
GUNS = [
    ("Shotgun",
     ["mmmmmmmmmmmmmmm.....",
      "MMMMMMMwwwwMMMMwwww.",
      ".......WWWW..WwWWwww",
      ".............Ww..WWw"],
     (14, 2),
     [".mm.",
      "mooM",
      ".MM.",
      ".ww.",
      ".wW."],
     (1, 3)),
    ("Pistol",
     ["ggggggg.",
      "KKKKKKKK",
      "....KKK.",
      "....KKK.",
      ".....KK."],
     (5, 2),
     ["ggg",
      "KgK",
      "KKK",
      ".KK",
      ".KK"],
     (1, 3)),
    ("MP5",
     ["......K.....K.....",
      "KKKKKKKggggggggKKK",
      "...KKKKKKKKKKKKKKK",
      ".....KK.KKK...K.KK",
      ".....K...KK.......",
      "....KK...KK......."],
     (9, 3),
     ["K...K",
      ".KgK.",
      "KKKKK",
      ".KKK.",
      ".KK..",
      ".K.K."],
     (2, 3)),
    ("Sniper rifle",
     [".......gggggg.......",
      "........K..K........",
      "KKKKKKKKKKKKKKKKKKK.",
      "..........KKKKKKKKKK",
      "............KK..KKKK",
      "............K....KKK"],
     (12, 4),
     [".gg.",
      ".gg.",
      "..K.",
      ".KKK",
      ".KgK",
      "..KK",
      "..KK"],
     (2, 5)),
    ("Rocket launcher",
     ["DGGGGGGGGGGGGGGGGGD",
      "GLLLLLLLLLLLLLLLLLG",
      "GGGGGGGGGGGGGGGGGGG",
      "DGGGGGGDDGGGGGGGGGD",
      "........DD.DD......",
      "........DD..D......"],
     (8, 4),
     [".DGGD.",
      "DGooGD",
      "GooooG",
      "DGooGD",
      ".DGGD.",
      "..DD..",
      "..DD.."],
     (2, 5)),
    ("Crossbow",
     [".s...........",
      ".bs..........",
      "wbwwwwwwwwwWW",
      ".bs....WW..WW",
      ".b.....WW....",
      ".s..........."],
     (7, 3),
     ["bs.......sb",
      ".bbs.w.sbb.",
      "...bbwbb...",
      ".....w.....",
      ".....W.....",
      ".....W....."],
     (5, 3)),
    ("Ray gun",
     [".....y..y....",
      "RRRrryrryrrrR",
      ".rrrryrryrrrr",
      ".......crr...",
      "........rr...",
      "........rr..."],
     (8, 3),
     [".yyy.",
      "yRcRy",
      ".yRy.",
      "..rr.",
      "..rr."],
     (2, 3)),
    ("Knife",
     ["..ssbbbbBohhhh",
      ".bbbbbbbBohhhh"],
     (11, 0),
     [".s.",
      ".b.",
      "ooo",
      ".h.",
      ".h."],
     (1, 3)),
]


def paint(rows, grip):
    """One tile with `rows` drawn so that its `grip` pixel is at HAND."""
    tile = pygame.Surface((TILE, TILE), pygame.SRCALPHA)
    ox, oy = HAND[0] - grip[0], HAND[1] - grip[1]
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch != ".":
                tile.set_at((ox + x, oy + y), PALETTE[ch])
    return tile


def held_tiles():
    """[(name, side tile, end-on tile)] for every gun in GUNS, in their atlas columns."""
    return [(name, paint(side, side_grip), paint(end, end_grip)) for name, side, side_grip, end, end_grip in GUNS]


def weapons_sheet():
    """The global texture sheet SHEET_NAME; exits with a message if there is none."""
    sheet = next((s for s in sheets.global_sheets() if s.name.lower() == SHEET_NAME), None)
    if sheet is None:
        sys.exit(f'there is no global texture sheet called "{SHEET_NAME}": make one in the map editor first')
    return sheet


def main(force=False):
    """Paint the held pictures into the weapons sheet. Returns the map ids painted."""
    if not pygame.display.get_surface():
        pygame.display.init()
        pygame.display.set_mode((1, 1), pygame.HIDDEN)
    sheet = weapons_sheet()
    picture = pygame.image.load(sheet.path).convert_alpha()

    def slot(index):
        return pygame.Rect((index % COLUMNS) * TILE, (index // COLUMNS) * TILE, TILE, TILE)

    placeholder = pygame.image.tobytes(missing().convert_alpha(), "RGBA")
    painted, kept = [], []
    for column, (name, side, end) in enumerate(held_tiles()):
        for row, tile in ((SIDE_ROW, side), (END_ROW, end)):
            index = row * COLUMNS + column
            if not force and pygame.image.tobytes(picture.subsurface(slot(index)), "RGBA") != placeholder:
                kept.append(sheet.first + index + 1)
                continue
            picture.fill((0, 0, 0, 0), slot(index))
            picture.blit(tile, slot(index))
            painted.append(sheet.first + index + 1)
    pygame.image.save(picture, sheet.path)
    print(f"painted {len(painted)} tiles into {sheet.path}" + (f" (map ids {painted})" if painted else "")
          + (f"; left {len(kept)} that are not the checker (map ids {kept}) - pass --force to paint over them"
             if kept else ""))
    return painted


if __name__ == "__main__":
    main(force="--force" in sys.argv)
