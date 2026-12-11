"""The gun in a player's hands, as the others see it: its held pictures, where they are drawn and how a joiner
hears of it."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import map_editor
import net
from character import VIEWS
from constants import MAX_TILE
from game import HELD_KICK, Inputs, held_sprite
from make_held import GUNS, HAND, held_tiles
from mapfile import Gun, Level, level_text, parse_level
from physics import Player
from session import ClientSession, HostSession
from test_gun_editor import add_gun, click, row
from test_session import FIRST_CHARACTER, make_world, new_game, run

SIDE, END = 30, 31
RIFLE = Gun(name="Rifle", held_tile=SIDE, held_end_tile=END)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def facing(turn):
    """A body at (5, 5) seen by someone looking north (-y), turned `turn` from facing them (a quarter turn: facing
    their left)."""
    return Player(5.0, 5.0, 0.0, -math.pi / 2 + math.pi + turn)


def seen(body, gun=RIFLE):
    return held_sprite(body, gun, -math.pi / 2)


# ------------------------------------------------------------------ where it is drawn

def test_a_gun_without_a_held_picture_is_not_drawn():
    assert held_sprite(facing(0.0), Gun(), -math.pi / 2) is None
    assert held_sprite(facing(0.0), None, -math.pi / 2) is None


def test_facing_the_viewer_it_is_the_end_on_picture_in_their_right_hand_in_front_of_the_body():
    x, y, z, size, tile, spin = seen(facing(0.0))
    assert tile == END and spin == 0.0
    assert x < 5.0                                  # their right hand is on the viewer's left
    assert y > 5.0                                  # nearer the viewer (south) than the body: drawn over it


def test_facing_away_it_is_behind_the_body():
    x, y, z, size, tile, spin = seen(facing(math.pi))
    assert tile == END and x > 5.0 and y < 5.0


def test_in_profile_it_is_the_side_picture_mirrored_when_they_face_the_other_way():
    left = seen(facing(math.pi / 2))
    right = seen(facing(-math.pi / 2))
    assert left[4] == right[4] == SIDE
    assert math.cos(left[5]) == pytest.approx(1.0)              # the picture as drawn: muzzle to the viewer's left
    assert math.cos(right[5]) == pytest.approx(-1.0)            # mirrored: muzzle to the right
    turned = seen(facing(math.pi / 4))
    assert turned[4] == SIDE and 0.5 < math.cos(turned[5]) < 0.9         # narrowed as they turn


def test_it_follows_the_character_picture_and_sits_lower_when_crouching():
    for view in range(VIEWS):
        assert seen(facing(view * math.tau / VIEWS + 0.1))[4] == (END if view in (0, VIEWS // 2) else SIDE)
    body = facing(0.0)
    standing = seen(body)[2]
    body.crouched = True
    assert seen(body)[2] < standing


def test_the_end_on_picture_falls_back_to_the_side_one():
    gun = Gun(held_tile=SIDE)
    assert held_sprite(facing(0.0), gun, -math.pi / 2)[4] == SIDE


def test_a_shot_kicks_the_gun_back_and_up_and_it_settles():
    body = facing(math.pi / 2)                                  # in profile, aiming at the viewer's left (west)
    still = seen(body)
    kicked = held_sprite(body, RIFLE, -math.pi / 2, HELD_KICK)
    assert kicked[0] > still[0] and kicked[2] > still[2]        # back (east) and up
    half = held_sprite(body, RIFLE, -math.pi / 2, HELD_KICK / 2)
    assert still[0] < half[0] < kicked[0]
    assert held_sprite(body, RIFLE, -math.pi / 2, -1.0) == still


def test_a_swing_jabs_a_melee_weapon_forward():
    knife = Gun(name="Knife", shot="melee", held_tile=SIDE)
    body = facing(math.pi / 2)
    still, jab = held_sprite(body, knife, -math.pi / 2), held_sprite(body, knife, -math.pi / 2, HELD_KICK)
    assert jab[0] < still[0] and jab[2] == still[2]             # forward (west), not up


def test_firing_kicks_the_players_held_gun_for_a_moment():
    game = new_game(guns=[RIFLE])
    game.add_player(0)
    game.add_player(1)
    game.players[1].inventory.give_gun(RIFLE)
    before = game.held_sprites(viewer=0)
    game.tick({1: Inputs(fire=True)}, 1 / 60)
    assert game.players[1].kick > 0.0 and game.held_sprites(viewer=0) != before
    for _ in range(round(HELD_KICK * 60) + 2):
        game.tick({}, 1 / 60)
    assert game.players[1].kick == 0.0 and game.held_sprites(viewer=0) == before


def test_the_game_draws_the_others_guns_but_not_the_viewers_own():
    game = new_game(guns=[RIFLE])
    game.add_player(0)
    game.add_player(1)
    for pid in (0, 1):
        game.players[pid].inventory.give_gun(RIFLE)
    assert [s[4] for s in game.held_sprites(viewer=0)] in ([SIDE], [END])
    assert sum(1 for s in game.sprites(0) if s[4] in (SIDE, END)) == 1
    game.players[1].inventory.equip(0)                          # put away: empty hands
    assert game.held_sprites(viewer=0) == []


def test_the_held_tiles_load_and_save_with_the_gun():
    level = Level.blank(6, 6)
    level.guns = [RIFLE]
    gun = parse_level(json.loads(level_text(level))).guns[0]
    assert (gun.held_tile, gun.held_end_tile) == (SIDE, END)
    assert Gun.from_dict({"held_tile": 99999}).held_tile == MAX_TILE and Gun.from_dict({}).held_tile == -1


# ------------------------------------------------------------------ the pictures

def test_every_held_picture_has_its_grip_in_the_middle_of_its_tile():
    for (name, side, side_grip, end, end_grip), (_, side_tile, end_tile) in zip(GUNS, held_tiles()):
        for rows, grip, tile in ((side, side_grip, side_tile), (end, end_grip, end_tile)):
            assert rows[grip[1]][grip[0]] != ".", name
            assert tile.get_at(HAND).a == 255, name


# ------------------------------------------------------------------ the editor

def test_the_editor_sets_the_held_pictures_from_the_atlas(ed):
    gun = add_gun(ed)
    assert gun.held_tile == -1 and gun.held_end_tile == -1
    click(ed, row(ed, "held_tile").value.center)
    ed.atlas_drag = ((4, 0), (4, 0))
    ed.finish_atlas_drag()
    click(ed, row(ed, "held_end_tile").value.center)
    ed.atlas_drag = ((6, 0), (6, 0))
    ed.finish_atlas_drag()
    assert (gun.tile, gun.held_tile, gun.held_end_tile) == (Gun().tile, 4, 6)          # (not the gun's own sprite)
    click(ed, row(ed, "tile").value.center)
    ed.atlas_drag = ((7, 0), (7, 0))
    ed.finish_atlas_drag()
    assert gun.tile == 7 and gun.held_tile == 4


@pytest.fixture
def ed(tmp_path):
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(10, 10)
    editor.level.start_x = editor.level.start_y = 1.5
    editor.show_legend = False
    editor.draw(pygame.display.get_surface())
    return editor


# ------------------------------------------------------------------ over the network

def test_a_joiner_sees_the_gun_in_the_hosts_hands():
    host = HostSession(new_game(guns=[RIFLE]), net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], until=lambda: client.ready)
        assert not any(s[4] in (SIDE, END) for s in client.sprites())
        host.game.players[0].inventory.give_gun(RIFLE)
        run([host, client], until=lambda: any(s[4] in (SIDE, END) for s in client.sprites()))
        host.step(Inputs(fire=True), 1 / 60)                    # a shot: the joiner sees it kick
        assert host.game.players[0].kick > 0.0
        run([host, client], until=lambda: 0 in client.kicks)
        host.game.players[0].inventory.equip(0)                 # put away
        run([host, client], until=lambda: not any(s[4] in (SIDE, END) for s in client.sprites()))
    finally:
        host.close()
        client.close()


def test_make_held_paints_into_the_weapons_sheet(tmp_path, monkeypatch):
    import shutil
    import atlas
    import make_held
    import sheets
    from make_atlas import missing
    (tmp_path / "sheets").mkdir()
    shutil.copy(atlas.ATLAS_PATH, tmp_path / "textures.png")
    monkeypatch.setattr(atlas, "ATLAS_PATH", str(tmp_path / "textures.png"))
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.image.save(sheets.unused_sheet(), str(tmp_path / "sheets" / "weapons.png"))
    with open(tmp_path / sheets.LIST_FILE, "w", encoding="utf-8") as f:
        json.dump({"sheets": [{"name": "weapons", "file": "sheets/weapons.png", "slot": 1, "scope": "global"}]}, f)
    main_before = pygame.image.tobytes(pygame.image.load(str(tmp_path / "textures.png")), "RGBA")
    painted = make_held.main()
    first_side = 256 + make_held.SIDE_ROW * 16 + 1                 # (map ids: the weapons sheet is slot 1)
    assert painted[:2] == [first_side, first_side + 16] and len(painted) == 2 * len(GUNS)
    picture = pygame.image.load(str(tmp_path / "sheets" / "weapons.png")).convert_alpha()
    side = picture.subsurface((0, make_held.SIDE_ROW * 32, 32, 32))
    assert pygame.image.tobytes(side, "RGBA") == pygame.image.tobytes(held_tiles()[0][1].convert_alpha(), "RGBA")
    checker = pygame.image.tobytes(missing().convert_alpha(), "RGBA")
    assert pygame.image.tobytes(picture.subsurface((0, 0, 32, 32)), "RGBA") == checker    # (only those rows)
    assert make_held.main() == []                                  # painted tiles are left alone without --force
    assert pygame.image.tobytes(pygame.image.load(str(tmp_path / "textures.png")), "RGBA") == main_before
