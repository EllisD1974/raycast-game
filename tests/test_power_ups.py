"""Zombies' power-ups: dropped by killed enemies (the map's drop chance), picked up by walking into them, and what
each does for everyone: max ammo, insta-kill, double points, nuke and carpenter (zombies.py, with the map file, the
HUD, the network and the editor)."""
import json
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import hud
import map_editor
from game import Game
from mapfile import POWER_UP_TILES, POWER_UPS, Enemy, Gun, MapSettings, level_text, parse_level
from test_session import FIRST_CHARACTER
from test_zombies import DT, WINDOW, barricade_game, go_live, place, play, zombie_game
from world import World
from zombies import CARPENTER_MONEY, DROP_BLINK, NUKE_MONEY, ZombieView, drop_sprites


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def only(kind):
    """Map settings that make only power-up `kind` drop."""
    return {f"{k}_tile": (POWER_UP_TILES[k] if k == kind else -1) for k in POWER_UPS}


def live_game(players=(0,), **rules):
    rules.setdefault("drop_chance", 0.0)
    game = zombie_game(players=players, enemies=[Enemy(health=50, speed=0.0, hit_reward=10, kill_reward=60)],
                       zombie_count=[[1, 3]], **rules)
    go_live(game)
    play(game, 0.5)
    return game


def kill(game, enemy, pid=0):
    game.round.hurt_target(("z", enemy.ident), 1000, pid, None)


def an_enemy(game):
    return next(iter(game.round.enemies.values()))


# ------------------------------------------------------------------ dropping and picking up

def test_a_kill_drops_a_power_up_where_the_enemy_died_at_the_drop_chance():
    game = live_game(drop_chance=100.0, **only("max_ammo"))
    enemy = an_enemy(game)
    game.round.hurt_target(("z", enemy.ident), 10, 0, None)        # (a hit that does not kill drops nothing)
    assert game.round.drops == []
    x, y = enemy.body.x, enemy.body.y
    kill(game, enemy)
    assert [d[:3] for d in game.round.drops] == [["max_ammo", x, y]]
    never = live_game(drop_chance=0.0)
    kill(never, an_enemy(never))
    assert never.round.drops == []


def test_about_the_drop_chance_of_kills_drop():
    game = live_game(drop_chance=25.0)
    rolls = 0
    for _ in range(400):
        game.round.drops = []
        game.round.drop(an_enemy(game).body)
        rolls += len(game.round.drops)
    assert 60 <= rolls <= 140


def test_only_the_power_ups_with_a_picture_drop_and_never_the_carpenter_without_barricades():
    game = live_game(drop_chance=100.0, nuke_tile=-1)
    for _ in range(200):
        game.round.drop(an_enemy(game).body)
    assert {d[0] for d in game.round.drops} == {"max_ammo", "insta_kill", "double_points"}
    boarded = barricade_game(drop_chance=100.0)
    for _ in range(200):
        boarded.round.drop(boarded.players[0].body)
    assert {d[0] for d in boarded.round.drops} == set(POWER_UPS)


def test_walking_into_a_power_up_picks_it_up_and_it_goes_after_a_while():
    game = live_game(drop_chance=100.0, drop_time=2.0, **only("double_points"))
    game.round.drops = [["double_points", 8.5, 5.5, 0.0, 2.0], ["double_points", 4.5, 9.5, 0.0, 2.0]]
    place(game.players[0].body, 8.7, 5.5)
    play(game, DT)
    assert [d[1:3] for d in game.round.drops] == [[4.5, 9.5]] and "double_points" in game.round.powers
    assert game.round.message == "Double points!"
    place(game.players[0].body, 2.5, 2.5)
    play(game, 2.1)
    assert game.round.drops == []


def test_a_downed_player_cannot_pick_one_up():
    game = live_game(players=(0, 1), **only("nuke"))
    game.hurt(1, 1000)
    assert 1 in game.round.downed
    game.round.drops = [["nuke", 2.5, 9.5, 0.0, 10.0]]
    place(game.players[0].body, 15.5, 2.5)
    place(game.players[1].body, 2.5, 9.5)
    play(game, DT)
    assert len(game.round.drops) == 1


# ------------------------------------------------------------------ what each does

def test_max_ammo_gives_everyone_their_spare_rounds_back_and_leaves_the_magazines():
    game = live_game(players=(0, 1))
    rifle = Gun(name="Rifle", ammo="5.56", mag_size=30, start_ammo=90)
    for pid in (0, 1):
        game.players[pid].inventory.give_gun(rifle)
    mine = game.players[0].inventory
    mine.ammo["5.56"], mine.find_gun("Rifle").mag = 3, 7
    game.players[1].inventory.ammo["5.56"] = 500                     # (more than it comes with: kept)
    game.round.power_up("max_ammo")
    assert mine.ammo["5.56"] == 90 and mine.find_gun("Rifle").mag == 7
    assert game.players[1].inventory.ammo["5.56"] == 500
    assert game.round.message == "Max ammo!"


def test_insta_kill_kills_with_any_hit_until_it_wears_off():
    game = live_game(power_time=1.0)
    game.round.power_up("insta_kill")
    enemy = an_enemy(game)
    game.round.hurt_target(("z", enemy.ident), 1, 0, None)
    assert enemy.ident not in game.round.enemies
    play(game, 1.1)
    assert game.round.powers == {}
    enemy = an_enemy(game)
    game.round.hurt_target(("z", enemy.ident), 1, 0, None)
    assert enemy.ident in game.round.enemies


def test_double_points_pays_twice_for_hits_and_kills():
    game = live_game()
    game.round.power_up("double_points")
    enemy = an_enemy(game)
    game.round.hurt_target(("z", enemy.ident), 10, 0, None)
    assert game.players[0].stats.money == 20
    kill(game, enemy)
    assert game.players[0].stats.money == 140


def test_double_points_pays_twice_for_boards():
    game = barricade_game()
    game.round.boards = [1]
    game.round.power_up("double_points")
    x, y = WINDOW
    place(game.players[0].body, x - 0.6, y + 0.5)
    from game import Inputs
    play(game, 0.6, {0: Inputs(use=True)})
    assert game.round.boards == [2] and game.players[0].stats.money == 20


def test_the_nuke_kills_every_enemy_in_the_map_and_pays_everyone():
    game = live_game(players=(0, 1))
    assert len(game.round.enemies) > 1 and game.round.to_spawn == 0
    game.round.power_up("nuke")
    assert game.round.enemies == {}
    assert game.players[0].stats.money == NUKE_MONEY and game.players[1].stats.money == NUKE_MONEY
    play(game, DT * 2)
    assert game.round.phase == "intermission"                     # (that was the round's last)


def test_the_carpenter_boards_every_barricade_up_and_pays_everyone():
    game = barricade_game(players=(0, 1), boards=4)
    game.round.boards = [0]
    game.round.power_up("carpenter")
    assert game.round.boards == [4] and game.world.pane_tex[WINDOW[1], WINDOW[0]] >= 0
    assert game.players[1].stats.money == CARPENTER_MONEY


def test_a_new_game_has_no_power_ups():
    game = live_game()
    game.round.drops = [["nuke", 8.5, 5.5, 0.0, 10.0]]
    game.round.power_up("insta_kill")
    game.round.new_game()
    assert game.round.drops == [] and game.round.powers == {}


# ------------------------------------------------------------------ the map file, the screen and the network

def test_the_power_up_settings_are_saved_and_loaded():
    level = zombie_game().level
    level.settings.drop_chance, level.settings.power_time, level.settings.nuke_tile = 7.5, 12.0, -1
    again = parse_level(json.loads(level_text(level))).settings
    assert (again.drop_chance, again.power_time, again.nuke_tile) == (7.5, 12.0, -1)
    junk = MapSettings.from_dict({"drop_chance": 500, "insta_kill_tile": "x", "carpenter_tile": -9, "max_ammo_tile": 3.7})
    assert junk.drop_chance == 100.0 and junk.insta_kill_tile == POWER_UP_TILES["insta_kill"]
    assert junk.carpenter_tile == -1 and junk.max_ammo_tile == 3


def test_power_ups_are_drawn_and_blink_before_they_go():
    game = live_game(**only("max_ammo"))
    game.round.drops = [["max_ammo", 8.5, 5.5, 0.0, 20.0]]
    (sprite,) = [s for s in game.sprites(0) if s[4] == POWER_UP_TILES["max_ammo"]]
    assert sprite[:2] == (8.5, 5.5) and sprite[7] == 1.0                # (it glows)
    seen = {len(drop_sprites(game.level, [("max_ammo", 8.5, 5.5, 0.0, DROP_BLINK - t * 0.05)], 0.0))
            for t in range(40)}
    assert seen == {0, 1}


def test_the_view_carries_the_drops_and_the_power_ups_running_and_the_hud_shows_them():
    view = ZombieView({0}, {}, 2, "live", 0.0, 5, "", 0.0, [], drops=[("nuke", 1.5, 2.5, 0.0, 9.5)],
                      powers={"insta_kill": 12.5})
    again = ZombieView.from_dict(json.loads(json.dumps(view.to_dict())))
    assert again == view
    junk = view.to_dict()
    junk["drops"], junk["powers"] = [["flying", 1, 2, 3, 4]], {"flying": 3}
    assert ZombieView.from_dict(junk).drops == [] and ZombieView.from_dict(junk).powers == {}
    picture = pygame.Surface((hud.WIDTH, hud.HEIGHT))
    font = pygame.font.Font(None, 18)
    hud.draw_zombies(picture, font, font, again, 0)


def test_the_host_view_and_its_sprites():
    game = live_game()
    game.round.drops = [["carpenter", 8.5, 5.5, 0.0, 20.0]]
    game.round.power_up("double_points")
    view = game.round.view()
    assert view.drops == [("carpenter", 8.5, 5.5, 0.0, 20.0)] and "double_points" in view.powers


# ------------------------------------------------------------------ the editor

def test_the_editor_sets_the_drop_settings_and_pictures(tmp_path):
    ed = map_editor.Editor(str(tmp_path / "m.json"))
    assert "drop_chance" not in [f.key for f in ed.rules_fields()]
    ed.level.settings.mode = "zombies"
    keys = [f.key for f in ed.rules_fields()]
    assert {"drop_chance", "drop_time", "power_time"} | {f"{k}_tile" for k in POWER_UPS} <= set(keys)
    next(f for f in ed.rules_fields() if f.key == "nuke_tile").set(-1)
    assert ed.level.settings.nuke_tile == -1
    ed.settings_mode = True
    ed.tile_target = "insta_kill_tile"
    ed.atlas_drag = ((3, 0), (3, 0))
    ed.finish_atlas_drag()
    assert ed.level.settings.insta_kill_tile == 3
    ed.draw(pygame.display.get_surface())
