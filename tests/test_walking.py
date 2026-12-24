"""Walking and attacking pictures: the two steps of walking and the two of attacking each sheet has (made from its
standing pictures if it does not draw them), the pose a character is drawn in as it walks, for players and enemies
alike, and an enemy's as it winds up an attack and strikes (character.py, physics.py, game.py, session.py,
zombies.py)."""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import physics
from character import (ASSETS, CROUCHING, LEG_TOP, PICTURES, POSES, SHEET_PATH, SHEET_TILE, SHEET_VIEWS, STANDING, STEP_LEFT,
                       STEP_RIGHT, STRIDE, STRIKE, VIEWS, WALK_CYCLE, WINDUP, Strides, draw_step, pose,
                       sheet_poses)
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
        assert sheet.get_size() == (SHEET_TILE * SHEET_VIEWS, SHEET_TILE * POSES)


def test_a_sheet_without_walking_rows_gets_them_made_from_its_standing_pictures(tmp_path):
    two_rows = pygame.image.load(SHEET_PATH).subsurface((0, 0, SHEET_TILE * SHEET_VIEWS, SHEET_TILE * 2))
    pygame.image.save(two_rows, str(tmp_path / "old.png"))
    poses = sheet_poses(str(tmp_path / "old.png"))
    assert len(poses) == POSES and all(len(row) == SHEET_VIEWS for row in poses)
    for view in range(SHEET_VIEWS):
        standing = pygame.surfarray.array_alpha(poses[STANDING][view])
        windup, strike = (pygame.surfarray.array_alpha(poses[p][view]) for p in (WINDUP, STRIKE))
        assert (windup[:, LEG_TOP:] == standing[:, LEG_TOP:]).all()            # the arms move, not the legs
        assert (windup != standing).any() and (strike != windup).any()
    for view in range(SHEET_VIEWS):
        standing = pygame.surfarray.array_alpha(poses[STANDING][view])
        for step in (STEP_LEFT, STEP_RIGHT):
            walking = pygame.surfarray.array_alpha(poses[step][view])
            assert (walking[:, :LEG_TOP] == standing[:, :LEG_TOP]).all()        # only the legs move
            assert (walking[:, LEG_TOP:] != standing[:, LEG_TOP:]).any()


def test_seen_from_the_front_each_step_raises_the_other_foot():
    standing = sheet_poses(SHEET_PATH)[STANDING][0]
    left, right = (pygame.surfarray.array_alpha(draw_step(standing, 0, foot)) for foot in (0, 1))
    middle = SHEET_TILE // 2
    assert not left[:middle, -1].any() and right[:middle, -1].any()             # the bottom row: whose foot is down
    assert left[middle:, -1].any() and not right[middle:, -1].any()


def test_the_pose_goes_round_the_walk_cycle_as_a_character_walks():
    assert pose() == STANDING and pose(walked=5.0) == STANDING                   # not walking: standing
    assert pose(crouched=True, walked=1.0, walking=True) == CROUCHING
    walked = [pose(walked=i * STRIDE + STRIDE / 2, walking=True) for i in range(len(WALK_CYCLE) * 2)]
    assert walked == list(WALK_CYCLE) * 2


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


def test_a_walking_player_is_drawn_stepping():
    world = room()
    body = physics.spawn_at(world, 5.5, 5.5, 0, 0.0)
    poses = set()
    for _ in range(60):
        physics.step(world, body, 1, 0, 0.0, False, DT)
        tile = character_sprite(body, FIRST_CHARACTER, 0, 0.0)[4]
        poses.add((tile - FIRST_CHARACTER) % PICTURES // VIEWS)
    assert poses == {STANDING, STEP_LEFT, STEP_RIGHT}


def test_strides_follow_where_a_player_is_shown():
    strides = Strides()
    assert strides.pose(1, 2.0, 2.0, 0.0) == STANDING
    shown = [strides.pose(1, 2.0 + i * MOVE_SPEED * DT, 2.0, i * DT) for i in range(1, 60)]
    assert {STEP_LEFT, STEP_RIGHT} <= set(shown)
    assert strides.pose(1, 2.0 + 59 * MOVE_SPEED * DT, 2.0, 60 * DT) == STANDING   # stopped
    assert strides.pose(1, 9.0, 9.0, 61 * DT) == STANDING                          # a respawn is not a walk
    assert strides.pose(1, 9.0, 9.0, 61 * DT, crouched=True) == CROUCHING


def test_chasing_enemies_are_shown_walking_and_go_over_the_network_so():
    game = zombie_game()
    go_live(game)
    seen = set()
    play(game, 1.0, until=lambda: seen.update(e[6] for e in game.round.shown_enemies()) and False)
    assert {STEP_LEFT, STEP_RIGHT} <= seen
    view = game.round.view()
    again = type(view).from_dict(view.to_dict())
    assert [e[6] for e in again.enemies] == [e[6] for e in view.enemies]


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
    windups, strikes = shown.count(WINDUP), shown.count(STRIKE)
    assert windups == pytest.approx(0.5 / DT, abs=2)                            # the attack's windup
    assert strikes == pytest.approx(STRIKE_SHOWN / DT, abs=2)                   # then the strike, for STRIKE_SHOWN
    assert shown.index(STRIKE) > shown.index(WINDUP)
