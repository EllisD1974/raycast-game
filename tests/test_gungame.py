"""Gun Game: climbing the ladder of guns kill by kill, winning on the last, a new game, respawning, the map setting, the
editor and playing it through a host (gungame.py, with game.py, session.py and mapfile.py)."""
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import map_editor
import net
from game import NO_TEAM, Game, Inputs
from gungame import GunGameRound, GunGameView, ladder
from mapfile import Gun, Level, MapSettings, StartItem, load_level, save_level
from session import ClientSession, HostSession
from test_session import FIRST_CHARACTER, make_world, run
from world import World

DT = 1 / 60
GUNS = ["Pistol", "Shotgun", "Rifle"]


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def gun_level(**rules):
    level = Level.blank(20, 12)
    level.guns = [Gun(name=name) for name in GUNS + ["Knife"]]
    level.settings = MapSettings(**{"mode": "gungame", "gun_list": list(GUNS), "round_end_time": 1.0, **rules})
    return level


def gun_game(players=(0, 1), **rules):
    level = gun_level(**rules)
    game = Game(level, World(level, 32), random.Random(1))
    for pid in players:
        game.add_player(pid)
    return game


def play(game, seconds):
    for _ in range(round(seconds / DT)):
        game.tick({}, DT)


def held(game, pid):
    gun = game.players[pid].inventory.current()
    return gun.gun.name if gun is not None else None


def names(game, pid):
    return [g.gun.name for g in game.players[pid].inventory.guns]


def test_everyone_starts_on_the_first_gun_with_no_teams():
    game = gun_game()
    assert isinstance(game.round, GunGameRound)
    for pid in (0, 1):
        assert held(game, pid) == "Pistol" and names(game, pid) == ["Pistol"]
        assert game.players[pid].team == NO_TEAM
    assert not game.level.settings.has_teams()


def test_a_kill_moves_the_killer_to_the_next_gun_and_takes_the_old_one():
    game = gun_game()
    game.hurt(1, 1000, 0)
    assert game.round.rungs == {0: 1, 1: 0}
    assert held(game, 0) == "Shotgun" and names(game, 0) == ["Shotgun"]
    assert held(game, 1) == "Pistol"                            # (the victim keeps theirs)
    assert any("Gun 2 of 3: Shotgun" in note for note in game.notes[0])


def test_killing_yourself_does_not_climb():
    game = gun_game()
    game.hurt(0, 1000, 0)
    assert game.round.rungs[0] == 0 and held(game, 0) == "Pistol"


def test_the_starting_loadout_is_kept_beside_the_ladder_gun():
    game = gun_game(start_items=[StartItem("gun", "Knife")])
    assert names(game, 0) == ["Knife", "Pistol"] and held(game, 0) == "Pistol"
    game.hurt(1, 1000, 0)
    assert names(game, 0) == ["Knife", "Shotgun"] and held(game, 0) == "Shotgun"


def test_a_kill_on_the_last_gun_wins_and_a_new_game_starts():
    game = gun_game()
    for _ in range(2):
        game.hurt(1, 1000, 0)
    assert held(game, 0) == "Rifle" and game.round.phase == "live"
    game.hurt(1, 1000, 0)
    view = game.round.view()
    assert view.phase == "over" and "wins" in view.message and view.leader == "Player 1"
    game.hurt(0, 1000, 1)                                       # (no climbing once it is won)
    assert game.round.rungs[1] == 0
    assert game.round.act(1, Inputs(fire=True), DT).fire is False
    assert game.round.act(0, Inputs(fire=True), DT).fire is True
    play(game, 1.0 + 2 * DT)
    assert game.round.phase == "live" and game.round.rungs == {0: 0, 1: 0}
    assert held(game, 0) == "Pistol" and held(game, 1) == "Pistol"


def test_a_respawn_delay_keeps_the_player_out_then_back_on_their_gun():
    game = gun_game(respawn_delay=1.0)
    game.hurt(1, 1000, 0)
    game.hurt(0, 1000, 1)
    assert not game.players[0].alive and game.round.view().respawns[0] == pytest.approx(1.0)
    play(game, 1.0 + 2 * DT)
    assert game.players[0].alive and held(game, 0) == "Shotgun"


def test_the_leader_and_a_late_joiner():
    game = gun_game()
    game.hurt(0, 1000, 1)
    assert game.round.view().leader == "Player 2" and "takes the lead" in game.round.message
    game.add_player(2)
    assert game.round.rungs[2] == 0 and held(game, 2) == "Pistol"
    game.remove_player(1)
    assert 1 not in game.round.rungs


def test_the_ladder_leaves_out_guns_the_map_does_not_have():
    level = gun_level(gun_list=["Pistol", "Gone", "Rifle"])
    assert ladder(level) == ["Pistol", "Rifle"]
    empty = gun_game(gun_list=[])
    empty.hurt(1, 1000, 0)                                      # (played as free for all)
    assert empty.round.phase == "live" and held(empty, 0) is None


def test_the_buy_menu_stays_closed():
    game = gun_game(buy_menu=True, buy_cost="free")
    assert game.round.view().can_buy is False
    assert game.buy(0, 0) in ("Nothing to buy", "The buy time is over")


def test_the_view_goes_through_a_dict():
    game = gun_game()
    game.hurt(1, 1000, 0)
    view = game.round.view()
    again = GunGameView.from_dict(view.to_dict(), view.teams)
    assert again == view
    assert GunGameView.from_dict({"mode": "gungame"}) is None


def test_the_gun_list_is_saved_with_the_map(tmp_path):
    level = gun_level()
    path = str(tmp_path / "m.json")
    save_level(path, level)
    loaded = load_level(path)
    assert loaded.settings.mode == "gungame" and loaded.settings.gun_list == GUNS
    assert MapSettings.from_dict({"gun_list": "Pistol"}).gun_list == []
    assert MapSettings.from_dict({"gun_list": ["A", 3, "B"]}).gun_list == ["A", "B"]


# ------------------------------------------------------------------ the editor

def test_the_editor_edits_the_ladder(tmp_path):
    ed = map_editor.Editor(str(tmp_path / "m.json"))
    ed.level.guns = [Gun(name="Pistol"), Gun(name="Rifle")]
    assert "gun_list" not in [f.key for f in ed.rules_fields()]
    ed.level.settings.mode = "gungame"
    add = next(f for f in ed.rules_fields() if f.key == "add_ladder")
    add.set("Pistol")
    add.set("Rifle")
    assert ed.level.settings.gun_list == ["Pistol", "Rifle"]
    keys = [f.key for f in ed.rules_fields()]
    assert {"gun_list", "g0", "g1", "respawn_delay", "round_end_time"} <= set(keys) and "friendly_fire" not in keys
    next(f for f in ed.rules_fields() if f.key == "g0_name").set("Rifle")
    assert ed.level.settings.gun_list == ["Rifle", "Rifle"]
    next(f for f in ed.rules_fields() if f.key == "g1").action()
    assert ed.level.settings.gun_list == ["Rifle"]
    ed.guns_mode, ed.gun_selected = True, 1
    ed.set_gun("name", "Carbine")
    assert ed.level.settings.gun_list == ["Carbine"]
    ed.delete_gun()
    assert ed.level.settings.gun_list == []
    assert "Gun Game" in ed.rules_summary()


# ------------------------------------------------------------------ through a host

def test_a_joiner_climbs_the_ladder():
    level = gun_level()
    host = HostSession(Game(level, World(level, 32), random.Random(1)), net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], lambda: client.ready and isinstance(client.round, GunGameView))
        assert client.round.guns == GUNS and client.round.rungs[client.id] == 0
        host.game.hurt(0, 1000, client.id)
        run([host, client], lambda: client.round.rungs.get(client.id) == 1
            and client.me.inventory.current() is not None and client.me.inventory.current().gun.name == "Shotgun")
    finally:
        client.close()
        host.close()
