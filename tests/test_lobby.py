"""The lobby: waiting in a lobby map, getting ready and unready, the countdown, then everyone moving to the hosted map
(lobby.py, with game.py, session.py, mapfile.py, the editor and main.py)."""
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import main
import map_editor
import net
from game import Game, Inputs
from lobby import READY_TIME, LobbyRound, LobbyView
from mapfile import Level, MapSettings, load_level, save_level
from session import ClientSession, HostSession
from test_session import FIRST_CHARACTER, make_world, run
from world import World

DT = 1 / 60


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def lobby_game(players=(0, 1), mode="ffa"):
    level = Level.blank(12, 10)
    level.settings = MapSettings(mode=mode)
    game = Game(level, World(level, 32), random.Random(1), lobby=True)
    for pid in players:
        game.add_player(pid)
    return game


def press_ready(game, *pids):
    game.tick({pid: Inputs(ready=True) for pid in pids}, DT)


def play(game, seconds):
    for _ in range(round(seconds / DT)):
        game.tick({}, DT)


# ------------------------------------------------------------------ getting ready and the countdown

def test_a_lobby_game_plays_the_lobby_round_whatever_the_maps_mode():
    game = lobby_game(mode="bomb")
    assert isinstance(game.round, LobbyRound) and game.round.view().alive == {0, 1}


def test_the_ready_key_marks_a_player_ready_and_again_not_ready():
    game = lobby_game()
    press_ready(game, 0)
    assert game.round.ready == {0}
    game.tick({0: Inputs()}, DT)                        # (not pressed: nothing changes)
    assert game.round.ready == {0}
    press_ready(game, 0)
    assert game.round.ready == set()


def test_no_countdown_until_everyone_is_ready():
    game = lobby_game()
    press_ready(game, 0)
    play(game, READY_TIME + 1)
    assert game.round.countdown is None and not game.round.finished
    assert game.round.view().countdown == -1.0


def test_the_game_starts_once_everyone_has_been_ready_for_the_ready_time():
    game = lobby_game()
    press_ready(game, 0, 1)
    play(game, READY_TIME - 0.5)
    assert not game.round.finished and 0 < game.round.view().countdown <= 0.6
    play(game, 1.0)
    assert game.round.finished


def test_unreadying_stops_the_countdown_and_it_starts_over():
    game = lobby_game()
    press_ready(game, 0, 1)
    play(game, READY_TIME - 2)
    press_ready(game, 1)
    assert game.round.countdown is None
    press_ready(game, 1)
    play(game, READY_TIME - 1)
    assert not game.round.finished                      # (a whole READY_TIME again)
    play(game, 1.5)
    assert game.round.finished


def test_someone_joining_stops_the_countdown_and_someone_leaving_can_start_it():
    game = lobby_game()
    press_ready(game, 0, 1)
    play(game, 2.0)
    game.add_player(2)
    play(game, DT)
    assert game.round.countdown is None
    game.remove_player(2)
    play(game, READY_TIME + DT * 2)
    assert game.round.finished


def test_a_player_leaving_is_no_longer_ready():
    game = lobby_game()
    press_ready(game, 1)
    game.remove_player(1)
    assert game.round.ready == set()


def test_a_player_knocked_out_in_the_lobby_comes_straight_back():
    game = lobby_game()
    game.hurt(1, 1000.0, attacker=0)
    state = game.players[1]
    assert state.alive and state.stats.health == game.level.settings.max_health


def test_loading_the_real_map_leaves_the_lobby():
    game = lobby_game()
    level = Level.blank(16, 10)
    level.settings = MapSettings(mode="koth")
    game.load_level(level, World(level, 32))
    assert not game.lobby and not isinstance(game.round, LobbyRound)


def test_the_ready_key_goes_over_the_network():
    assert Inputs.from_dict(Inputs(ready=True).to_dict()).ready
    assert not Inputs.from_dict({}).ready


def test_the_view_goes_over_the_network_and_junk_is_refused():
    view = LobbyView({0, 1, 2}, {}, {1}, 4.25)
    again = LobbyView.from_dict(view.to_dict(), {0: 0})
    assert (again.alive, again.ready, again.countdown, again.teams) == ({0, 1, 2}, {1}, 4.25, {0: 0})
    assert LobbyView.from_dict({"mode": "lobby", "alive": "x"}) is None


# ------------------------------------------------------------------ the map setting

def test_the_lobby_map_is_saved_with_the_map(tmp_path):
    level = Level.blank(8, 8)
    level.settings.lobby_map = "waiting room.json"
    save_level(str(tmp_path / "m.json"), level)
    assert load_level(str(tmp_path / "m.json")).settings.lobby_map == "waiting room.json"


@pytest.mark.parametrize("junk", ["../other.json", "sub/other.json", "sub\\other.json", "other.txt", 5, None,
                                  "x" * 200 + ".json"])
def test_a_lobby_map_that_is_not_a_file_name_in_the_folder_is_dropped(junk):
    assert MapSettings.from_dict({"lobby_map": junk}).lobby_map == ""


def test_the_editor_offers_the_other_maps_in_the_folder_as_the_lobby(tmp_path):
    for name in ("m", "lobby", "arena"):
        save_level(str(tmp_path / f"{name}.json"), Level.blank(8, 8))
    ed = map_editor.Editor(str(tmp_path / "m.json"))
    field = next(f for f in ed.rules_fields() if f.key == "lobby_map")
    assert field.choices == ("", "arena.json", "lobby.json")
    field.set("lobby.json")
    assert ed.level.settings.lobby_map == "lobby.json"
    ed.level.settings.lobby_map = "gone.json"
    field = next(f for f in ed.rules_fields() if f.key == "lobby_map")
    assert "gone.json" in field.choices and "missing" in field.labels["gone.json"]


# ------------------------------------------------------------------ hosting a map with a lobby

@pytest.fixture
def graphics():
    g = main.Graphics()
    g.load(main.ATLAS_PATH)
    return g


def maps_with_lobby(folder, lobby_name="lobby.json"):
    real = Level.blank(20, 9)
    real.settings.lobby_map = lobby_name
    save_level(str(folder / "real.json"), real)
    save_level(str(folder / "lobby.json"), Level.blank(10, 7))
    return str(folder / "real.json")


def test_a_map_without_a_lobby_or_with_a_missing_one_has_no_lobby_path(tmp_path):
    save_level(str(tmp_path / "plain.json"), Level.blank(8, 8))
    assert main.lobby_path(str(tmp_path / "plain.json")) is None
    assert main.lobby_path(maps_with_lobby(tmp_path, "gone.json")) is None
    itself = Level.blank(8, 8)
    itself.settings.lobby_map = "self.json"
    save_level(str(tmp_path / "self.json"), itself)
    assert main.lobby_path(str(tmp_path / "self.json")) is None


def test_hosting_starts_everyone_in_the_lobby_then_moves_them_to_the_map(tmp_path, graphics):
    real = maps_with_lobby(tmp_path)
    assert main.lobby_path(real) == str(tmp_path / "lobby.json")
    host = main.start_host(graphics, real, "pw", port=0, bind="127.0.0.1")
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        assert host.game.lobby and host.game.level.width == 10
        run([host, client], until=lambda: client.ready or client.ended)
        assert client.level.width == 10
        run([host, client], until=lambda: isinstance(client.round_view(), LobbyView))
        host.step(Inputs(ready=True), DT)
        run([host, client], until=lambda: client.round_view().ready == {0})
        assert not host.lobby_over()
        client.step(Inputs(ready=True), DT)
        run([host, client], until=lambda: client.round_view().countdown > 0)
        host.game.round.countdown = DT                  # (skip the wait)
        run([host, client], until=host.lobby_over)
        main.reload_game(host, graphics, real)
        run([host, client], until=lambda: client.loads == 2 and client.ready and client.level.width == 20)
        assert not host.game.lobby and not host.lobby_over() and client.round_view() is None
    finally:
        host.close()
        client.close()


def test_the_hud_shows_who_is_ready_and_the_countdown():
    import hud
    from constants import HEIGHT, WIDTH
    font, big = pygame.font.Font(None, 22), pygame.font.Font(None, 30)
    level = Level.blank(8, 8)
    for view in (LobbyView({0, 1}, {}, set(), -1.0), LobbyView({0, 1}, {}, {0, 1}, 3.2)):
        picture = pygame.Surface((WIDTH, HEIGHT))
        hud.draw_round(picture, font, big, view, 0, None, level)
        assert picture.get_bounding_rect().height > 0      # (something was drawn)


def test_the_host_changing_to_a_map_with_a_lobby_moves_everyone_to_the_lobby_first(tmp_path, graphics):
    real = maps_with_lobby(tmp_path)
    save_level(str(tmp_path / "plain.json"), Level.blank(14, 8))
    level = main.load_or_default(str(tmp_path / "plain.json"))
    host = HostSession(Game(level, graphics.make_world(level), random.Random(1), character_tile=graphics.character_tile),
                       net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], until=lambda: client.ready or client.ended)
        assert main.change_map(host, graphics, real) == (str(tmp_path / "lobby.json"), real)
        assert host.game.lobby and host.game.level.width == 10
        run([host, client], until=lambda: client.loads == 2 and isinstance(client.round_view(), LobbyView))
        assert client.level.width == 10
        assert main.change_map(host, graphics, str(tmp_path / "plain.json")) == (str(tmp_path / "plain.json"), None)
        assert not host.game.lobby and host.game.level.width == 14
    finally:
        host.close()
        client.close()
