"""Walking and attacking pictures: the two steps of walking and the two of attacking each sheet has (made from its
standing pictures if it does not draw them), the pose a character is drawn in as it walks, for players and enemies
alike, and an enemy's as it winds up an attack and strikes (character.py, physics.py, game.py, session.py,
zombies.py)."""
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import physics
from character import (ASSETS, CLASSIC, CROUCHING, LEG_TOP, PICTURES, ROW_STANDING, ROW_STEP_LEFT, ROW_STEP_RIGHT,
                       ROW_STRIKE, ROW_WINDUP, ROWS, SHEET_PATH, SHEET_TILE, SHEET_VIEWS, STANDING, STRIKE, VIEWS,
                       WALK_CYCLE, WALKING, WINDUP, Strides, draw_step, frame_row, pose, sheet_path, sheet_poses)
from constants import MOVE_SPEED
from game import character_sprite
from mapfile import Attack, Enemy, Level
from test_session import FIRST_CHARACTER
from test_zombies import go_live, place, play, zombie_game
from zombies import STRIKE_SHOWN
from world import World

DT = 1 / 60


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def room():
    level = Level.blank(20, 12)
    return World(level, 32)


def test_the_players_and_the_zombies_sheets_draw_their_walking_and_attacking_rows():
    for name in ("character", "zombie"):
        sheet = pygame.image.load(os.path.join(ASSETS, name + ".png"))
        assert sheet.get_size() == (SHEET_TILE * SHEET_VIEWS, SHEET_TILE * ROWS)


def test_a_sheet_without_walking_rows_gets_them_made_from_its_standing_pictures(tmp_path):
    two_rows = pygame.image.load(SHEET_PATH).subsurface((0, 0, SHEET_TILE * SHEET_VIEWS, SHEET_TILE * 2))
    pygame.image.save(two_rows, str(tmp_path / "old.png"))
    poses = sheet_poses(str(tmp_path / "old.png"))
    assert len(poses) == ROWS and all(len(row) == SHEET_VIEWS for row in poses)
    for view in range(SHEET_VIEWS):
        standing = pygame.surfarray.array_alpha(poses[ROW_STANDING][view])
        windup, strike = (pygame.surfarray.array_alpha(poses[p][view]) for p in (ROW_WINDUP, ROW_STRIKE))
        assert (windup[:, LEG_TOP:] == standing[:, LEG_TOP:]).all()            # the arms move, not the legs
        assert (windup != standing).any() and (strike != windup).any()
    for view in range(SHEET_VIEWS):
        standing = pygame.surfarray.array_alpha(poses[ROW_STANDING][view])
        for step in (ROW_STEP_LEFT, ROW_STEP_RIGHT):
            walking = pygame.surfarray.array_alpha(poses[step][view])
            assert (walking[:, :LEG_TOP] == standing[:, :LEG_TOP]).all()        # only the legs move
            assert (walking[:, LEG_TOP:] != standing[:, LEG_TOP:]).any()


def test_seen_from_the_front_each_step_raises_the_other_foot():
    standing = sheet_poses(SHEET_PATH)[ROW_STANDING][0]
    left, right = (pygame.surfarray.array_alpha(draw_step(standing, 0, foot)) for foot in (0, 1))
    middle = SHEET_TILE // 2
    assert not left[:middle, -1].any() and right[:middle, -1].any()             # the bottom row: whose foot is down
    assert left[middle:, -1].any() and not right[middle:, -1].any()


def test_the_pose_goes_round_the_walk_cycle_as_a_character_walks():
    assert pose() == STANDING and pose(walked=5.0) == STANDING                   # not walking: standing
    assert pose(crouched=True, walked=1.0, walking=True) == CROUCHING
    quarter = WALK_CYCLE / 4
    walked = [frame_row(CLASSIC, pose(walked=i * quarter + quarter / 2, walking=True)) for i in range(8)]
    assert walked == [ROW_STEP_LEFT, ROW_STANDING, ROW_STEP_RIGHT, ROW_STANDING] * 2


def test_a_pose_picks_its_frame_by_how_far_through_the_action_it_is():
    eight = ((0,), (1,), tuple(range(2, 10)), (10, 11, 12), (13, 14, 15))       # (a baked sheet's rows)
    assert [frame_row(eight, WALKING + i / 8 + 0.01) for i in range(8)] == list(range(2, 10))
    assert [frame_row(eight, STRIKE + f) for f in (0.0, 0.4, 0.999)] == [13, 14, 15]
    assert frame_row(eight, WINDUP + 0.999) == 12 and frame_row(CLASSIC, WINDUP + 0.5) == ROW_WINDUP


def test_a_step_counts_how_far_the_body_walked_along_the_ground():
    world = room()
    body = physics.spawn_at(world, 5.5, 5.5, 0, 0.0)
    physics.step(world, body, 0, 0, 0.0, False, DT)
    assert not body.walking and body.walked == 0.0
    for _ in range(30):
        physics.step(world, body, 1, 0, 0.0, False, DT)
    assert body.walking and body.walked == pytest.approx(MOVE_SPEED * 30 * DT)
    physics.step(world, body, 0, 0, 0.0, False, DT)
    assert not body.walking


def test_a_walking_player_is_drawn_stepping(players_classic):
    world = room()
    body = physics.spawn_at(world, 5.5, 5.5, 0, 0.0)
    poses = set()
    for _ in range(60):
        physics.step(world, body, 1, 0, 0.0, False, DT)
        tile = character_sprite(body, FIRST_CHARACTER, 0, 0.0)[4]
        poses.add((tile - FIRST_CHARACTER) % PICTURES // VIEWS)
    assert poses == {ROW_STANDING, ROW_STEP_LEFT, ROW_STEP_RIGHT}


def test_strides_follow_where_a_player_is_shown():
    strides = Strides()
    assert strides.pose(1, 2.0, 2.0, 0.0) == STANDING
    shown = [strides.pose(1, 2.0 + i * MOVE_SPEED * DT, 2.0, i * DT) for i in range(1, 60)]
    assert {ROW_STEP_LEFT, ROW_STEP_RIGHT} <= {frame_row(CLASSIC, p) for p in shown}
    assert strides.pose(1, 2.0 + 59 * MOVE_SPEED * DT, 2.0, 60 * DT) == STANDING   # stopped
    assert strides.pose(1, 9.0, 9.0, 61 * DT) == STANDING                          # a respawn is not a walk
    assert strides.pose(1, 9.0, 9.0, 61 * DT, crouched=True) == CROUCHING


def test_chasing_enemies_are_shown_walking_and_go_over_the_network_so():
    game = zombie_game()
    go_live(game)
    seen = set()
    play(game, 1.0, until=lambda: seen.update(e[6] for e in game.round.shown_enemies()) and False)
    assert {ROW_STEP_LEFT, ROW_STEP_RIGHT} <= {frame_row(CLASSIC, p) for p in seen}
    view = game.round.view()
    again = type(view).from_dict(view.to_dict())
    assert [e[6] for e in again.enemies] == pytest.approx([e[6] for e in view.enemies], abs=0.001)


def test_an_enemy_winds_up_then_strikes_for_as_long_as_the_code_says():
    game = zombie_game(enemies=[Enemy(speed=0.1, attacks=[Attack(damage=20, windup=0.5, range=0.5)])],
                       zombie_count=[[1, 1]])
    go_live(game)
    play(game, 0.2)
    enemy = next(iter(game.round.enemies.values()))
    me = game.players[0]
    place(me.body, enemy.body.x - 0.6, enemy.body.y)
    shown = []
    play(game, 0.5 + STRIKE_SHOWN + 0.1, until=lambda: shown.append(game.round.shown_enemies()[0][6]) and False)
    actions = [int(p) for p in shown]
    windups, strikes = actions.count(WINDUP), actions.count(STRIKE)
    assert windups == pytest.approx(0.5 / DT, abs=2)                            # the attack's windup
    assert strikes == pytest.approx(STRIKE_SHOWN / DT, abs=2)                   # then the strike, for STRIKE_SHOWN
    assert actions.index(STRIKE) > actions.index(WINDUP)
    winding = [p - WINDUP for p in shown if int(p) == WINDUP]                    # how far through, going up to 1
    assert winding == sorted(winding) and winding[0] < 0.1 and winding[-1] > 0.9


# ------------------------------------------------------------------ sheets laid out as their .json says (baked ones)

def test_a_sheet_with_a_layout_file_draws_all_its_views_and_names_its_actions_rows(tmp_path):
    import json
    from character import ACTIONS, load_layout, sheet_layouts
    sheet = pygame.Surface((SHEET_TILE * VIEWS, SHEET_TILE * 5), pygame.SRCALPHA)
    for row in range(5):
        for view in range(VIEWS):
            sheet.fill((row * 40, view * 30, 0, 255), (view * SHEET_TILE + 8, row * SHEET_TILE + 8, 8, 8))
    pygame.image.save(sheet, str(tmp_path / "baked.png"))
    (tmp_path / "baked.json").write_text(json.dumps({"views": 8, "walking": [1, 2, 3], "strike": [4]}))
    views, rows, actions, looks = load_layout(str(tmp_path / "baked.png"))
    assert (views, rows, looks) == (VIEWS, 5, (0.0,))
    assert dict(zip(ACTIONS, actions)) == {"standing": (0,), "crouching": (0,), "walking": (1, 2, 3),
                                           "windup": (0,), "strike": (4,)}      # (what it does not give: standing)
    pictures = sheet_poses(str(tmp_path / "baked.png"))
    assert len(pictures) == 5 and all(len(row) == VIEWS for row in pictures)
    right = pygame.surfarray.array3d(pictures[3][6])[10, 10]
    assert tuple(right) == (120, 180, 0)                                         # view 6 its own, not mirrored
    assert [name for name, _, _ in sheet_layouts(str(tmp_path))] == ["baked"]
    (tmp_path / "baked.json").write_text(json.dumps({"views": 8, "walking": [9]}))
    with pytest.raises(ValueError):
        load_layout(str(tmp_path / "baked.png"))                                 # a row it does not have


def test_the_baked_zombie_is_a_sheet_enemies_can_use_and_shows_its_frames():
    from character import load_layout, sheet_layouts
    from zombies import enemy_tile
    name = "zombie3d"
    layout = dict((n, (rows, actions)) for n, rows, actions in sheet_layouts())
    assert name in layout
    views, rows, actions, _looks = load_layout(sheet_path(name))
    assert views == VIEWS and len(actions[WALKING]) == 8
    first = enemy_tile(FIRST_CHARACTER, Enemy(sheet=name))
    walk = [enemy_tile(FIRST_CHARACTER, Enemy(sheet=name), posed=WALKING + (i + 0.5) / 8) for i in range(8)]
    assert walk == [first + r * VIEWS for r in actions[WALKING]]                 # every picture of the walk, in turn
    strike = [enemy_tile(FIRST_CHARACTER, Enemy(sheet=name), posed=STRIKE + f) for f in (0.1, 0.5, 0.9)]
    assert strike == [first + r * VIEWS for r in actions[STRIKE]]


def test_the_arrays_the_renderer_gets_pick_the_same_frames_as_the_sprites():
    from mapfile import Enemy as Kind
    from test_zombies import zombie_level
    from zombies import enemy_arrays, enemy_sprites
    level = zombie_level(enemies=[Kind(sheet="zombie3d"), Kind()])
    shown = [(kind, 5.5, 5.5, 0.0, 1.0, 0.0, action + f) for kind in (0, 1)
             for action in range(5) for f in (0.0, 0.3, 0.7, 0.99)]
    tiles = [s[4] for s in enemy_sprites(level, shown, FIRST_CHARACTER, 0.5)]
    assert enemy_arrays(level, shown, FIRST_CHARACTER, 0.5).tile.tolist() == tiles


# ------------------------------------------------------------------ the players drawn from the baked sheet

@pytest.fixture
def players_3d():
    from character import choose_players
    yield choose_players("3d")
    choose_players("3d")                                                        # (as the game draws them)


@pytest.fixture
def players_classic():
    from character import choose_players
    yield choose_players("classic")
    choose_players("3d")


def test_the_players_can_be_drawn_from_the_baked_sheet_their_shirts_recolored(players_3d):
    from character import SHIRTS, character_tiles, load_layout, player_actions, player_pictures
    from game import character_tile_for
    assert players_3d == "character3d"
    _views, rows, actions, _looks = load_layout(sheet_path("character3d"))
    assert player_pictures() == rows * VIEWS and player_actions() == actions
    tiles = character_tiles()
    assert len(tiles) == len(SHIRTS) * rows * VIEWS
    for shirt, first in zip(SHIRTS, range(0, len(tiles), player_pictures())):
        rgb = pygame.surfarray.array3d(tiles[first]).reshape(-1, 3)
        assert not ((rgb[:, 1] == 0) & (rgb[:, 0] == rgb[:, 2]) & (rgb[:, 0] > 0)).any()   # no marker left
        assert (rgb == shirt).all(axis=1).any()                                 # the lit side: the shirt itself
    walk = {character_tile_for(FIRST_CHARACTER, 1, 0.0, 0.0, WALKING + (i + 0.5) / 8) for i in range(8)}
    assert len(walk) == 8                                                       # all its walking pictures


def test_enemies_tiles_follow_however_many_pictures_the_players_have(players_3d):
    from character import SHIRTS, choose_players, player_pictures
    from zombies import enemy_tile
    baked, pictures = enemy_tile(FIRST_CHARACTER, Enemy()), player_pictures()
    choose_players("classic")
    assert enemy_tile(FIRST_CHARACTER, Enemy()) == baked - len(SHIRTS) * (pictures - PICTURES)


def test_shades_of_the_shirt_marker_take_the_same_shade_of_the_shirt():
    from character import tint
    picture = pygame.Surface((3, 1), pygame.SRCALPHA)
    for x, color in enumerate(((255, 0, 255), (217, 0, 217), (20, 20, 28))):
        picture.set_at((x, 0), color + (255,))
    shirt = (200, 60, 60)
    out = [tuple(tint(picture, shirt).get_at((x, 0)))[:3] for x in range(3)]
    assert out == [shirt, (170, 51, 51), (20, 20, 28)]


# ------------------------------------------------------------------ looking up and down

def test_a_sheet_can_draw_its_rows_again_for_each_angle_looked_at(tmp_path):
    import json
    from character import load_layout, look_block, sheet_layouts
    pygame.image.save(pygame.Surface((SHEET_TILE * VIEWS, SHEET_TILE * 6), pygame.SRCALPHA), str(tmp_path / "e.png"))
    (tmp_path / "e.json").write_text(json.dumps({"views": 8, "walking": [1], "looks": [-45, 0, 45]}))
    _views, rows, actions, looks = load_layout(str(tmp_path / "e.png"))
    assert rows == 6 and looks == (-45.0, 0.0, 45.0)
    assert [look_block(looks, math.radians(d)) for d in (-90, -30, -10, 10, 30, 90)] == [0, 0, 1, 1, 2, 2]
    assert sheet_layouts(str(tmp_path))[0][2][WALKING] == (3,)                 # an enemy's: the set looking ahead
    (tmp_path / "e.json").write_text(json.dumps({"views": 8, "walking": [2], "looks": [-45, 0, 45]}))
    with pytest.raises(ValueError):
        load_layout(str(tmp_path / "e.png"))                                     # 2 rows each: no row 2


def test_other_players_are_drawn_looking_up_or_down_as_they_do(players_3d):
    from character import load_layout, player_pictures
    from game import character_tile_for
    _views, rows, _actions, looks = load_layout(sheet_path("character3d"))
    each = rows // len(looks)
    row = lambda pitch: (character_tile_for(FIRST_CHARACTER, 0, 0.0, 0.0, STANDING, pitch) - FIRST_CHARACTER) // VIEWS
    ahead = looks.index(0.0) * each
    assert row(0.0) == ahead and row(math.radians(25)) == ahead + each      # (30 degrees up is nearest)
    assert row(math.radians(-90)) == 0 and row(math.radians(90)) == (len(looks) - 1) * each
    world = room()
    body = physics.spawn_at(world, 5.5, 5.5, 0, 0.0)
    physics.look(body, math.radians(60))
    assert (character_sprite(body, FIRST_CHARACTER, 0, 0.0)[4] - FIRST_CHARACTER) // VIEWS == row(math.radians(60))


def test_the_players_are_drawn_from_the_baked_sheet():
    from character import player_sheet
    assert player_sheet() == "character3d"


def test_a_walking_player_is_drawn_through_every_picture_of_the_baked_walk(players_3d):
    from character import player_actions, player_look_row, player_pictures
    world = room()
    body = physics.spawn_at(world, 5.5, 5.5, 0, 0.0)
    rows = set()
    for _ in range(60):
        physics.step(world, body, 1, 0, 0.0, False, DT)
        tile = character_sprite(body, FIRST_CHARACTER, 0, 0.0)[4]
        rows.add((tile - FIRST_CHARACTER) % player_pictures() // VIEWS - player_look_row(0.0))
    assert rows == set(player_actions()[WALKING])


def test_the_classic_players_and_the_enemies_do_not_change_looking_up_or_down(players_classic):
    from game import character_tile_for
    assert character_tile_for(FIRST_CHARACTER, 2, 0.0, 0.0, STANDING, 1.2) == \
        character_tile_for(FIRST_CHARACTER, 2, 0.0, 0.0, STANDING, 0.0)


def test_the_baked_sheets_are_in_their_own_folder_and_found_there(tmp_path):
    from character import BAKED, sheet_layouts
    for name in ("character3d", "zombie3d"):
        assert sheet_path(name) == os.path.join(ASSETS, BAKED, name + ".png")
        assert os.path.exists(os.path.join(ASSETS, BAKED, name + ".json"))
    assert sheet_path("zombie") == os.path.join(ASSETS, "zombie.png")
    (tmp_path / BAKED).mkdir()
    pygame.image.save(pygame.image.load(os.path.join(ASSETS, "zombie.png")), str(tmp_path / "hand.png"))
    pygame.image.save(pygame.image.load(os.path.join(ASSETS, "zombie.png")), str(tmp_path / BAKED / "made.png"))
    assert [name for name, _, _ in sheet_layouts(str(tmp_path))] == ["hand", "made"]   # both folders, by name
