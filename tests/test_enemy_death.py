"""What an enemy kind plays when one of it dies: its death effects, lights and sound, where it died, the effects
sprayed away from whoever killed it; saved with the map, set in the editor's enemy settings, and sent on to joiners
(zombies.py, mapfile.py, map_editor.py, sound.py)."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

from mapfile import Effect, Enemy, Level, Light, level_text, parse_level
from sound import level_sounds
from test_power_ups import an_enemy, kill
from test_zombies import go_live, play, zombie_game, zombie_level
from zombies import DEATH_HEIGHT, DEATH_REACH

BLOOD = Enemy(name="Bleeder", health=50, speed=0.0, height=1.0, death_effects=("blood", "mist"),
              death_lights=("red glow",), death_sound="splat")


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def live(enemy=BLOOD, **rules):
    rules.setdefault("drop_chance", 0.0)
    game = zombie_game(enemies=[enemy], zombie_count=[[1, 3]], **rules)
    go_live(game)
    play(game, 0.5)
    game.take_fx(), game.take_flashes(), game.take_sounds()
    return game


def test_the_death_settings_are_saved_with_the_map_and_kept_to_names():
    level = zombie_level(enemies=[BLOOD])
    again = parse_level(json.loads(level_text(level)))
    assert again.enemies[0].death_effects == ("blood", "mist") and again.enemies[0].death_lights == ("red glow",)
    assert again.enemies[0].death_sound == "splat"
    old = Enemy.from_dict({"name": "Old"})                                   # (a map from before them)
    assert (old.death_effects, old.death_lights, old.death_sound) == ((), (), "")
    odd = Enemy.from_dict({"death_effects": ["a", 3, "", "b"], "death_lights": "not a list"})
    assert odd.death_effects == ("a", "b") and odd.death_lights == ()


def test_a_kill_plays_the_kinds_death_effects_lights_and_sound_where_it_died():
    game = live()
    enemy = an_enemy(game)
    shooter = game.players[0].body
    game.round.hurt_target(("z", enemy.ident), 10, 0, None)                 # (hurt, not killed: nothing)
    assert game.take_fx() == [] and game.take_flashes() == []
    x, y, z = enemy.body.x, enemy.body.y, enemy.body.z + 1.0 * DEATH_HEIGHT
    kill(game, enemy)
    fx = game.take_fx()
    assert [e[0] for e in fx] == ["blood", "mist"]
    name, *at, dx, dy, dz = fx[0]
    assert at == pytest.approx([x, y, z])
    away = math.atan2(y - shooter.y, x - shooter.x)
    assert math.atan2(dy, dx) == pytest.approx(away) and dz > 0             # away from the shooter, a little up
    assert math.hypot(dx, dy, dz) == pytest.approx(1.0)
    assert game.take_flashes() == [("red glow", *at)]
    assert ("splat", *at, DEATH_REACH, None, False) in game.take_sounds()


def test_a_nuke_plays_every_enemys_death_effects_up_from_where_each_was():
    game = live(**{"nuke_tile": 0})
    count = len(game.round.enemies)
    assert count > 0
    game.round.power_up("nuke")
    fx = game.take_fx()
    assert len(fx) == 2 * count and all(e[4:] == (0.0, 0.0, 1.0) for e in fx)


def test_a_kind_with_no_death_settings_plays_nothing():
    game = live(Enemy(health=50, speed=0.0))
    kill(game, an_enemy(game))
    assert game.take_fx() == [] and game.take_flashes() == []


def test_a_hosts_joiners_are_sent_the_death_sound_like_the_maps_other_sounds():
    assert "splat" in level_sounds(zombie_level(enemies=[BLOOD]))


# ------------------------------------------------------------------ the editor

@pytest.fixture
def ed(tmp_path):
    import map_editor
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(10, 10)
    editor.show_legend = False
    editor.level.effects = [Effect(name="blood"), Effect(name="mist")]
    editor.level.lights = [Light(name="red glow")]
    editor.draw(pygame.display.get_surface())
    editor.do("mapsettings")
    editor.set_rule("mode", "zombies")
    editor.add_enemy()
    return editor


def rows(ed):
    return {r.field.key: r.field for r in ed.details_rows()}


def test_an_enemy_kinds_death_effects_lights_and_sound_are_set_in_its_settings(ed):
    enemy = ed.selected_enemy()
    shown = rows(ed)
    assert {"death", "death_effects.0", "death_lights.0", "death_sound"} <= set(shown)
    assert shown["death_sound"].labels[""] == "(none)"
    shown["death_effects.0"].set("blood")
    rows(ed)["death_effects.1"].set("mist")
    rows(ed)["death_lights.0"].set("red glow")
    assert enemy.death_effects == ("blood", "mist") and enemy.death_lights == ("red glow",)
    rows(ed)["death_effects.0"].set("")                                     # (none): taken out
    assert enemy.death_effects == ("mist",)
    ed.do("undo")
    assert ed.selected_enemy().death_effects == ("blood", "mist")             # (undo brings back a copy of the map)


def test_renaming_or_deleting_an_effect_or_light_keeps_the_death_settings_right(ed):
    enemy = ed.selected_enemy()
    enemy.death_effects, enemy.death_lights = ("blood", "mist"), ("red glow",)
    kind = enemy
    ed.settings_mode, ed.effects_mode, ed.effect_selected = False, True, 0
    ed.set_effect("name", "gore")
    assert enemy.death_effects == ("gore", "mist")
    assert f"{enemy.name} death" in ed.effect_users(ed.level.effects[0])
    ed.delete_effect()
    assert enemy.death_effects == ("mist",)
    ed.effects_mode, ed.lights_mode, ed.light_selected = False, True, 0
    assert f"{kind.name} death" in ed.light_users(ed.level.lights[0])
    ed.set_light("name", "glow")
    assert enemy.death_lights == ("glow",)
    ed.delete_light()
    assert enemy.death_lights == ()
