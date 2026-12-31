"""Zombies' targets (mapfile.Target): groups of cells whose walls, doors, floors... are shot as one, taking damage off a
shared health, firing "shot:<name>" on every strike and "destroyed:<name>" when the health runs out; the triggers'
target conditions and actions; and the editor's Target tool."""
import json
import math
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

from game import Game, Inputs, struck_cell
from logic import LogicView
from mapfile import (AmmoType, Action, Condition, Counter, Door, Gun, Level, Target, Trigger, level_text,
                     parse_level)
from projectiles import Hit
from test_session import FIRST_CHARACTER
from test_zombies import DT, place, play, zombie_level
from world import World
from zombies import apply_removed

WALL_X = 8                                      # the column of wall the targets are made of


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def target_game(targets, triggers=(), counters=(), doors=(), enemies=()):
    """A zombies game whose room has a wall across column WALL_X (rows 3 to 8) and the player (0) at (2.5, 5.5)
    facing it, holding a raycast gun that does 25 damage a shot."""
    level = zombie_level(enemies=list(enemies))
    for y in range(3, 9):
        level.set("walls", WALL_X, y, 1)
    level.targets, level.triggers, level.counters = list(targets), list(triggers), list(counters)
    level.doors = list(doors)
    level.ammo_types = [AmmoType("Ray", range=50.0)]
    game = Game(level, World(level, 32), random.Random(1), character_tile=FIRST_CHARACTER)
    game.add_player(0)
    body = game.players[0].body
    place(body, 2.5, 5.5)
    body.angle, body.pitch = 0.0, 0.0
    game.players[0].inventory.give_gun(Gun("Rail", damage=25.0, ammo="Ray", raycast=True, mode="semi"))
    return game


def shoot(game, times=1):
    """Fire `times` shots (letting go of the trigger and waiting out the gun between them)."""
    for _ in range(times):
        game.tick({0: Inputs(fire=True)}, DT)
        play(game, 1.0, {0: Inputs()})


def counted(name="hits", start=0.0):
    return Counter(name, start)


def counting(event, counter="hits"):
    return Trigger(f"count {event}", event, actions=[Action("add_counter", counter, 1.0)])


def wall(name="Wall", health=60.0, rows=range(4, 8), **kwargs):
    return Target(name, [[WALL_X, y] for y in rows], health=health, **kwargs)


# ------------------------------------------------------------------ the map file

def test_targets_are_saved_and_loaded():
    level = Level.blank(10, 10, floors=2)
    level.targets = [Target("Wall", [[3, 3], [3, 4]], floor=1, health=250.0), Target("Floor", [[5, 5]],
                                                                                     all_floors=True, health=0.0)]
    again = parse_level(json.loads(level_text(level)))
    assert again.targets == level.targets
    assert '"targets"' not in level_text(Level.blank(5, 5))


def test_unusable_target_values_fall_back_and_off_map_cells_are_dropped():
    target = Target.from_dict({"name": "", "cells": [[1, 2], [1, 2], ["x", 3], [4], True, [2.7, 1]],
                               "floor": "up", "health": -5})
    assert (target.name, target.cells, target.floor, target.health) == ("Target", [[1, 2], [2, 1]], 0, 0.0)
    data = json.loads(level_text(Level.blank(6, 6)))
    data["targets"] = [{"name": "A", "cells": [[2, 2], [40, 40]], "floor": 7},
                       {"name": "A", "cells": [[3, 3]]}, {"name": "B", "cells": [[50, 50]]}]
    level = parse_level(data)
    assert [(t.name, t.cells, t.floor) for t in level.targets] == [("A", [[2, 2]], 0)]   # (same name, no cells)


def test_resizing_and_removing_a_floor_keep_targets_on_their_cells():
    level = Level.blank(10, 10, floors=3)
    level.targets = [Target("A", [[0, 0], [5, 5]]), Target("B", [[9, 9]], floor=2), Target("C", [[4, 4]], floor=1)]
    level.resize_edges(left=-1, top=2)
    assert [(t.name, t.cells) for t in level.targets] == [("A", [[4, 7]]), ("B", [[8, 11]]), ("C", [[3, 6]])]
    level.resize(6, 20)
    assert [t.name for t in level.targets] == ["A", "C"]
    level.remove_floor(1)
    assert [(t.name, t.floor) for t in level.targets] == [("A", 0)]


def test_renaming_a_target_follows_through_the_triggers():
    level = Level.blank(6, 6)
    level.targets = [Target("Wall", [[1, 1]])]
    level.triggers = [Trigger("a", "shot:Wall", [Condition("target_intact", "Wall")],
                              [Action("damage_target", "Wall", 5)]),
                      Trigger("b", "destroyed:Wall", [Condition("target_health_below", "Wall", 5)],
                              [Action("repair_target", "Wall"), Action("open_door", "Wall")])]
    level.rename_reference("target", "Wall", "Vault")
    a, b = level.triggers
    assert (a.on, a.conditions[0].name, a.actions[0].name) == ("shot:Vault", "Vault", "Vault")
    assert (b.on, b.conditions[0].name, b.actions[0].name) == ("destroyed:Vault", "Vault", "Vault")
    assert b.actions[1].name == "Wall"                      # (a door of that name is not the target)


# ------------------------------------------------------------------ shooting one

def test_shooting_anywhere_in_a_target_takes_its_health_and_fires_shot_then_destroyed_once():
    game = target_game([wall(health=60.0)], [counting("shot:Wall"), counting("destroyed:Wall", "down")],
                       [counted(), counted("down")])
    logic = game.round.logic
    shoot(game)
    assert logic.counters == {"hits": 1.0, "down": 0.0} and logic.health["Wall"] == pytest.approx(35.0)
    game.players[0].body.y = 4.2                            # (another of its cells)
    shoot(game, 2)
    assert logic.counters == {"hits": 3.0, "down": 1.0} and logic.health["Wall"] == 0.0
    assert "Wall" in logic.destroyed
    shoot(game)                                             # a destroyed target is struck no more
    assert logic.counters == {"hits": 3.0, "down": 1.0}


def test_walls_outside_the_target_and_shots_into_the_open_do_nothing():
    game = target_game([wall(rows=(4,))], [counting("shot:Wall")], [counted()])
    shoot(game)                                             # (the wall at row 5)
    game.players[0].body.angle = 3.14159                    # (the room's far wall)
    shoot(game)
    assert game.round.logic.counters["hits"] == 0.0 and game.round.logic.health["Wall"] == 60.0


def test_a_target_with_no_health_is_only_ever_shot():
    game = target_game([wall(health=0.0)], [counting("shot:Wall"), counting("destroyed:Wall", "down")],
                       [counted(), counted("down")])
    shoot(game, 4)
    assert game.round.logic.counters == {"hits": 4.0, "down": 0.0}


def test_destroying_a_target_can_open_a_door_over_its_cells():
    """The way to make a target fall apart: build it of a door, and open the door when it is destroyed."""
    door = Door("Boards", WALL_X, 4, 1, 4, buyable=False)
    game = target_game([wall(rows=range(4, 8))],
                       [Trigger("down", "destroyed:Wall", actions=[Action("open_door", "Boards")])], doors=[door])
    for y in range(4, 8):
        game.level.set("walls", WALL_X, y, 0)
    game.world = World(game.level, 32)
    game.logic.reset()                                      # (the doors of the new world)
    assert not game.world.point_open(WALL_X + 0.5, 5.5, 0.5)
    shoot(game, 3)
    assert game.round.doors == [True] and game.world.point_open(WALL_X + 0.5, 5.5, 0.5)


def test_a_target_on_another_floor_is_not_struck_from_this_one():
    game = target_game([wall(floor=1), wall("Every", all_floors=True, rows=(5,))],
                       [counting("shot:Wall"), counting("shot:Every", "every")], [counted(), counted("every")])
    shoot(game)
    assert game.round.logic.counters == {"hits": 0.0, "every": 1.0}


def test_overlapping_targets_are_both_struck():
    game = target_game([wall("A"), wall("B", rows=(5,), health=10.0)], [counting("shot:A"), counting("shot:B")],
                       [counted()])
    shoot(game)
    assert game.round.logic.counters["hits"] == 2.0 and game.round.logic.destroyed == {"B"}


def test_struck_cell_is_the_solid_cell_just_ahead_of_the_hit():
    game = target_game([])
    hit = Hit(WALL_X - 0.02, 5.5, 0.5, 10.0, 0, None, dx=1.0)
    assert struck_cell(game.world, hit) == (WALL_X, 5, 0)
    assert struck_cell(game.world, Hit(4.5, 5.5, 0.5, 10.0, 0, None, dx=1.0)) is None
    down = Hit(4.5, 5.5, 0.03, 10.0, 0, None, dz=-1.0)                        # (into the floor)
    assert struck_cell(game.world, down) == (4, 5, 0)


def test_target_conditions_and_actions():
    triggers = [Trigger("hurt", "hurt", actions=[Action("damage_target", "Wall", 50.0)]),
                Trigger("fix", "fix", actions=[Action("repair_target", "Wall", 0.0)]),
                Trigger("patch", "patch", actions=[Action("repair_target", "Wall", 5.0)]),
                Trigger("check", "check", [Condition("target_health_below", "Wall", 20.0),
                                           Condition("target_intact", "Wall")],
                        [Action("add_counter", "low", 1.0)]),
                Trigger("gone", "gone", [Condition("target_destroyed", "Wall")], [Action("add_counter", "gone", 1.0)]),
                counting("destroyed:Wall", "down"), counting("shot:Wall")]
    game = target_game([wall(health=60.0)], triggers, [counted(), counted("low"), counted("gone"), counted("down")])
    logic = game.round.logic
    logic.fire("hurt")
    logic.fire("check")
    assert logic.health["Wall"] == 10.0 and logic.counters["low"] == 1.0 and logic.counters["hits"] == 0.0
    logic.fire("hurt")
    logic.fire("check")
    logic.fire("gone")
    assert logic.counters == {"hits": 0.0, "low": 1.0, "gone": 1.0, "down": 1.0}
    logic.fire("patch")
    assert logic.health["Wall"] == 5.0 and not logic.destroyed
    logic.fire("fix")
    assert logic.health["Wall"] == 60.0
    shoot(game)
    assert logic.counters["hits"] == 1.0 and logic.health["Wall"] == 35.0


def test_a_trigger_acts_where_a_target_was_shot():
    game = target_game([wall(health=0.0, rows=(3, 8))],
                       [Trigger("spark", "shot:Wall", actions=[Action("effect", "Spark", at="@hit"),
                                                               Action("effect", "Glow", at="Wall")])])
    game.take_fx()
    game.strike(Hit(WALL_X - 0.02, 3.5, 0.5, 20.0, 0, None, dx=1.0))
    fx = {e[0]: e[1:4] for e in game.take_fx()}
    assert fx["Spark"] == pytest.approx((WALL_X - 0.02, 3.5, 0.5))      # where it struck, not ...
    assert fx["Glow"][:2] == pytest.approx((WALL_X + 0.5, 6.0))         # ... the middle of the target's cells
    assert game.round.logic.shot_spot is None


def test_a_new_game_restores_every_target():
    game = target_game([wall(health=20.0)])
    shoot(game)
    assert game.round.logic.destroyed == {"Wall"}
    game.round.new_game()
    assert game.round.logic.destroyed == set() and game.round.logic.health == {"Wall": 20.0}


@pytest.mark.parametrize("mode", ["ffa", "teams", "bomb", "koth", "gungame"])
def test_targets_and_their_triggers_work_in_every_mode(mode):
    game = target_game([wall(health=30.0)], [counting("shot:Wall"),
                                              Trigger("down", "destroyed:Wall", actions=[Action("remove_target", "Wall"),
                                                                                         Action("message", text="Down!",
                                                                                                who="everyone")])],
                       [counted()])
    game.level.settings.mode = mode
    game = Game(game.level, World(game.level, 32), random.Random(1), character_tile=FIRST_CHARACTER)
    game.add_player(0)
    game.strike(Hit(WALL_X - 0.02, 5.5, 0.5, 20.0, 0, None, dx=1.0))
    assert game.logic.counters["hits"] == 1.0 and game.logic.health["Wall"] == 10.0
    game.strike(Hit(WALL_X - 0.02, 5.5, 0.5, 20.0, 0, None, dx=1.0))
    assert game.logic.removed == {"Wall"} and game.world.point_open(WALL_X + 0.5, 5.5, 0.5)
    said = game.tick({}, DT)
    assert "Down!" in said[0].picked or "Down!" in getattr(game.round, "message", "")


# ------------------------------------------------------------------ the editor

@pytest.fixture
def ed(tmp_path):
    import map_editor
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(12, 12)
    editor.level.settings.mode = "zombies"
    editor.show_legend = False
    editor.draw(pygame.display.get_surface())
    return editor


def drag(ed, a, b, button=1):
    ed.map_click(a, button)
    ed.target_drag = (ed.target_drag[0], b, ed.target_drag[2])
    ed.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(0, 0), button=button))


def test_the_target_tool_makes_grows_and_shrinks_targets(ed):
    ed.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=0, unicode="w"))
    assert ed.tool == "target"
    drag(ed, (3, 2), (3, 5))
    wall_ = ed.level.targets[0]
    assert (wall_.name, wall_.cells, wall_.floor) == ("Target", [[3, 2], [3, 3], [3, 4], [3, 5]], 0)
    assert ed.selected_target() is wall_ and ed.details_delete_label() == "Delete target"
    drag(ed, (4, 2), (4, 2))                                # (selected: a click adds the cell)
    assert len(wall_.cells) == 5
    drag(ed, (3, 4), (4, 5), button=3)                      # right-drag takes cells off
    assert wall_.cells == [[3, 2], [3, 3], [4, 2]]
    ed.draw(pygame.display.get_surface())
    ed.deselect()
    drag(ed, (2, 2), (4, 2))                                # a new one, leaving the first one's cells to it
    assert [t.cells for t in ed.level.targets] == [[[3, 2], [3, 3], [4, 2]], [[2, 2]]]
    assert ed.level.targets[1].name == "Target 2"
    drag(ed, (3, 3), (3, 3))                                # a click on the other one selects it
    assert ed.selected_target() is wall_
    ed.deselect()
    drag(ed, (0, 0), (11, 11), button=3)                    # nothing selected: off every target; empty ones go
    assert ed.level.targets == []
    ed.do("undo")
    assert len(ed.level.targets) == 2


def test_a_target_is_set_up_in_the_details_pane_and_adds_its_own_triggers(ed):
    ed.level.triggers = [Trigger("t", "shot:Target", [Condition("target_intact", "Target")])]
    ed.do("tool:target")
    drag(ed, (5, 5), (6, 5))
    keys = [r.field.key for r in ed.details_rows()]
    assert {"name", "health", "all_floors", "add_shot", "add_destroyed"} <= set(keys)
    ed.set_target("name", "Totem")
    assert ed.level.triggers[0].on == "shot:Totem" and ed.level.triggers[0].conditions[0].name == "Totem"
    ed.set_target("health", 0.0)
    assert "add_destroyed" not in [r.field.key for r in ed.details_rows()]
    ed.set_target("health", 300.0)
    assert "destroyed:Totem" in ed.known_events() and "shot:Totem" in ed.known_events()
    ed.add_target_trigger(ed.selected_target(), "destroyed")
    trigger = ed.level.triggers[-1]
    assert ed.triggers_mode and ed.selected_trigger() is trigger and trigger.on == "destroyed:Totem"
    assert ed.trigger_summary(trigger).startswith("When Totem is destroyed")
    ed.set_part("actions", 0, "kind", "damage_target")
    keys = [r.field.key for r in ed.details_rows()]
    assert {"a0_name", "a0_amount"} <= set(keys)
    name_row = next(r for r in ed.details_rows() if r.field.key == "a0_name")
    assert "Totem" in name_row.field.choices
    ed.draw(pygame.display.get_surface())


def test_deleting_a_target(ed):
    ed.do("tool:target")
    drag(ed, (5, 5), (5, 5))
    ed.delete_selected()
    assert ed.level.targets == [] and ed.selected_target() is None


# ------------------------------------------------------------------ removing one

def test_removing_a_target_takes_its_walls_out_until_a_new_game():
    game = target_game([wall(health=50.0)], [Trigger("down", "destroyed:Wall", actions=[Action("remove_target", "Wall")]),
                                             counting("shot:Wall")], [counted()])
    world, before = game.world, game.world.revision[0]
    assert not world.point_open(WALL_X + 0.5, 5.5, 0.5)
    shoot(game, 2)
    assert game.round.logic.removed == {"Wall"} and world.revision[0] > before
    for y in range(4, 8):
        assert world.point_open(WALL_X + 0.5, y + 0.5, 0.5) and not world.is_blocked(WALL_X, y)
    assert not world.point_open(WALL_X + 0.5, 3.5, 0.5)     # (the wall's cells outside the target stay)
    shoot(game)                                             # the shot flies through: nothing to strike
    assert game.round.logic.counters["hits"] == 2.0
    assert game.logic.view().removed == [True]
    game.round.new_game()
    assert game.round.logic.removed == set() and not world.point_open(WALL_X + 0.5, 5.5, 0.5)


def test_joiners_see_a_removed_target_gone():
    from logic import LogicView
    from zombies import apply_removed
    game = target_game([wall(), wall("Other", rows=(3,))],
                       [Trigger("go", "go", actions=[Action("remove_target", "Wall")])])
    game.round.logic.fire("go")
    view = LogicView.from_dict(json.loads(json.dumps(game.logic.view().to_dict())))
    assert view.removed == [True, False]
    joiner = World(game.level, 32)
    apply_removed(joiner, game.level, {t.name for t, gone in zip(game.level.targets, view.removed) if gone})
    assert joiner.point_open(WALL_X + 0.5, 5.5, 0.5) and not joiner.point_open(WALL_X + 0.5, 3.5, 0.5)
    assert LogicView.from_dict({k: v for k, v in view.to_dict().items() if k != "removed"}).removed == []


def test_a_trigger_removes_the_cell_of_a_target_shot():
    game = target_game([wall(health=0.0)], [counting("shot:Wall"),
                                             Trigger("chip", "shot:Wall", actions=[Action("remove_target_cell")])],
                       [counted()])
    world, logic = game.world, game.round.logic
    game.strike(Hit(WALL_X - 0.02, 5.5, 0.5, 20.0, 0, None, dx=1.0))
    assert logic.cells_removed == {("Wall", WALL_X, 5)} and logic.shot_cell is None
    assert world.point_open(WALL_X + 0.5, 5.5, 0.5) and not world.is_blocked(WALL_X, 5)
    for y in (4, 6, 7):                                     # (the rest of the target stays)
        assert not world.point_open(WALL_X + 0.5, y + 0.5, 0.5)
    game.strike(Hit(WALL_X - 0.02, 6.5, 0.5, 20.0, 0, None, dx=1.0))
    assert logic.cells_removed == {("Wall", WALL_X, 5), ("Wall", WALL_X, 6)} and logic.counters["hits"] == 2.0
    logic.strike("Wall", 20.0, 0, spot=(WALL_X - 0.02, 5.5, 0.5), cell=(WALL_X, 5))    # (a removed cell: not struck)
    assert logic.counters["hits"] == 2.0
    logic.fire("shot:Wall")                                 # (not set off by a strike: no cell to remove)
    assert len(logic.cells_removed) == 2
    view = LogicView.from_dict(json.loads(json.dumps(game.logic.view().to_dict())))
    assert view.removed_cells() == {("Wall", WALL_X, 5), ("Wall", WALL_X, 6)} and view.removed == [False]
    joiner = World(game.level, 32)
    apply_removed(joiner, game.level, view.removed_names(game.level), view.removed_cells())
    assert joiner.point_open(WALL_X + 0.5, 6.5, 0.5) and not joiner.point_open(WALL_X + 0.5, 4.5, 0.5)
    game.round.new_game()
    assert logic.cells_removed == set() and not world.point_open(WALL_X + 0.5, 5.5, 0.5)


def test_without_targets_erases_single_cells_of_targets():
    level = Level.blank(8, 8)
    for y in (3, 4):
        level.set("walls", 3, y, 1)
    level.targets = [Target("Wall", [[3, 3], [3, 4]])]
    without = level.without_targets(set(), {("Wall", 3, 4), ("Other", 3, 3)})
    assert without.get("walls", 3, 3) == 1 and without.get("walls", 3, 4) == 0


def test_without_targets_erases_their_walls_on_their_floors():
    level = Level.blank(8, 8, floors=2)
    level.set("walls", 3, 3, 1)
    level.set_wall_floors(3, 3, 0b11)                       # a wall on both floors
    level.set("walls", 4, 4, 1)
    level.set_wall_floors(4, 4, 0b11)
    level.targets = [Target("Up", [[3, 3]], floor=1), Target("All", [[4, 4]], all_floors=True)]
    gone = level.without_targets({"Up", "All"})
    assert gone.is_solid(3, 3, 0) and not gone.is_solid(3, 3, 1)
    assert not gone.is_solid(4, 4, 0) and not gone.is_solid(4, 4, 1)
    assert level.is_solid(3, 3, 1)                          # (a copy: the level itself keeps them)
    assert level.without_targets(set()).walls == level.walls


def test_remove_a_target_is_offered_and_described_in_the_editor(ed):
    ed.level.targets = [Target("Totem", [[2, 2]])]
    ed.do("triggers")
    ed.add_trigger()
    ed.set_part("actions", 0, "kind", "remove_target")
    keys = [r.field.key for r in ed.details_rows()]
    assert "a0_name" in keys and "a0_amount" not in keys
    ed.set_part("actions", 0, "name", "Totem")
    assert ed.trigger_summary(ed.level.triggers[0]).endswith("then remove Totem")
    ed.level.rename_reference("target", "Totem", "Idol")
    assert ed.level.triggers[0].actions[0].name == "Idol"


# ------------------------------------------------------------------ shootable items (prefabs)

def barrel(x, y=5.5, **kwargs):
    from mapfile import Entity
    return Entity(x, y, mode="scenery", effect="none", size=1.0, prefab="Barrel", shootable=True, target_health=40.0,
                  **kwargs)


def barrel_game(items, triggers=(), counters=()):
    from mapfile import Entity
    game = target_game([], triggers, counters)
    game.level.prefabs = [Entity(0, 0, mode="scenery", effect="none", size=1.0, name="Barrel", shootable=True,
                                 target_health=40.0)]
    game.level.entities = list(items)
    from entities import Entities
    game.items = Entities(game.level, game.world)
    return game


def test_shootable_items_are_saved_and_follow_their_prefab():
    from mapfile import Entity
    level = Level.blank(8, 8)
    level.prefabs = [Entity(0, 0, name="Barrel", shootable=True, target_health=75.0)]
    level.entities = [Entity(2.5, 2.5, prefab="Barrel")]
    level.apply_prefabs()
    assert level.entities[0].shootable and level.entities[0].target_health == 75.0
    again = parse_level(json.loads(level_text(level)))
    assert again.prefabs == level.prefabs and again.entities == level.entities
    assert Entity.from_dict({"x": 1, "y": 1, "shootable": "yes", "target_health": -4}).target_health == 0.0


def test_each_copy_of_a_shootable_prefab_has_its_own_health_and_one_set_of_triggers_covers_them():
    game = barrel_game([barrel(5.5), barrel(5.5, 3.5)],
                       [counting("shot:Barrel"), counting("destroyed:Barrel", "down")], [counted(), counted("down")])
    logic = game.round.logic
    shoot(game)                                             # the near one (the bullet stops at it)
    assert logic.counters == {"hits": 1.0, "down": 0.0} and logic.item_health == {0: 15.0}
    shoot(game)
    assert logic.counters == {"hits": 2.0, "down": 1.0} and logic.items_destroyed == {0}
    shoot(game)                                             # (a destroyed copy is struck no more: it still stops bullets)
    assert logic.counters["hits"] == 2.0
    game.players[0].body.y = 3.5
    shoot(game)
    assert logic.counters["hits"] == 3.0 and logic.item_health[1] == 15.0


def test_a_trigger_acts_at_the_item_shot_and_removes_it():
    game = barrel_game([barrel(5.5), barrel(6.5, 3.5)],
                       [Trigger("boom", "destroyed:Barrel", actions=[
                           Action("explode", amount=10.0, hurts="nobody", effects=("Fire",), at="@shot"),
                           Action("remove_item")])])
    game.take_fx()
    shoot(game, 2)
    items = game.items.items
    assert not items[0].present and items[1].present
    fire = [e for e in game.take_fx() if e[0] == "Fire"]
    assert len(fire) == 1 and fire[0][1:3] == pytest.approx((5.5, 5.5))
    shoot(game)                                             # gone: the shot flies on to the wall
    assert game.round.logic.items_destroyed == {0}
    game.round.new_game()
    assert items[0].present and game.round.logic.item_health == {}


def test_a_shot_item_plays_the_world_hit_effects_and_is_struck_in_any_mode():
    game = barrel_game([barrel(5.5)])
    game.level.ammo_types[0].world_hit_effects = ("Chips",)
    game.level.ammo_types[0].player_hit_effects = ("Blood",)
    game.take_fx()
    shoot(game)
    names = [e[0] for e in game.take_fx()]
    assert "Chips" in names and "Blood" not in names
    game.round = None                                       # (any mode: a shootable item is struck)
    assert [t[0] for t in game.item_targets()] == [("item", 0)]


def test_a_thrown_thing_does_not_hurt_an_enemy_through_an_items_id():
    game = barrel_game([barrel(5.5)])
    game.round.number = 1
    enemy = game.round.add_enemy(0, 12.5, 5.5, 0, 0.0)
    from mapfile import Throwable
    health = enemy.health
    game.strike(Hit(5.0, 5.5, 0.5, 30.0, 0, ("item", enemy.ident), thrown=Throwable("Rock", explodes=False)))
    assert enemy.health == health


def test_the_editor_makes_a_prefab_shootable_and_adds_its_triggers(ed):
    from mapfile import Entity
    ed.level.prefabs = [Entity(0, 0, name="Barrel")]
    ed.level.entities = [Entity(3.5, 3.5, prefab="Barrel")]
    ed.do("prefabs")
    ed.prefab_selected = 0
    ed.level.settings.mode = "ffa"
    assert "shootable" in [r.field.key for r in ed.details_rows()]             # (any mode)
    keys = [r.field.key for r in ed.details_rows()]
    assert "shootable" in keys and "target_health" not in keys
    ed.set_entity("shootable", True)
    keys = [r.field.key for r in ed.details_rows()]
    assert {"target_health", "add_item_shot", "add_item_destroyed"} <= set(keys)
    assert ed.level.entities[0].shootable                   # (its copies follow)
    assert "shot:Barrel" in ed.known_events() and "destroyed:Barrel" in ed.known_events()
    ed.add_shot_trigger("Barrel", "destroyed")
    trigger = ed.level.triggers[-1]
    assert ed.triggers_mode and trigger.on == "destroyed:Barrel"
    ed.set_part("actions", 0, "kind", "remove_item")
    assert ed.trigger_summary(trigger).endswith("then remove the item shot")
    ed.set_part("actions", 0, "kind", "explode")
    at = next(r for r in ed.details_rows() if r.field.key == "a0_at")
    assert "@shot" in at.field.choices
    ed.set_part("actions", 0, "at", "@shot")
    assert ed.trigger_summary(trigger).endswith("at the item shot")
    ed.do("prefabs")
    ed.prefab_selected = 0
    ed.set_entity("name", "Keg")
    assert trigger.on == "destroyed:Keg"


# ------------------------------------------------------------------ only hurt by some weapons

def test_a_target_only_hurt_by_some_weapons_ignores_every_other():
    game = target_game([wall(health=60.0, weapons=("Rail",))], [counting("shot:Wall")], [counted()])
    shoot(game)
    assert game.round.logic.counters["hits"] == 1.0 and game.round.logic.health["Wall"] == 35.0
    state = game.players[0].inventory
    state.give_gun(Gun("Pea", damage=25.0, ammo="Ray", raycast=True, mode="semi"))
    state.equip(state.guns.index(state.find_gun("Pea")))
    shoot(game)                                             # another gun: nothing at all
    assert game.round.logic.counters["hits"] == 1.0 and game.round.logic.health["Wall"] == 35.0
    game.strike(Hit(WALL_X - 0.02, 5.5, 0.5, 10.0, 0, None, dx=1.0))        # no gun (a thrown thing): nothing
    assert game.round.logic.health["Wall"] == 35.0


def test_every_kind_of_shot_says_which_gun_fired_it():
    from projectiles import Projectiles, melee_strike
    game = target_game([])
    body = game.players[0].body
    shots = Projectiles().raycast(game.world, body, Gun("Rail", raycast=True), AmmoType(range=50.0))
    assert shots[0][2].gun == "Rail"
    flying = Projectiles()
    flying.fire(body, Gun("Slow"), AmmoType(speed=40.0, range=50.0), 0)
    hits = []
    for _ in range(60):
        hits += flying.update(game.world, DT)
    assert hits and hits[0].gun == "Slow"
    body.x = WALL_X - 0.6
    assert melee_strike(game.world, body, Gun("Knife", shot="melee", reach=1.0)).gun == "Knife"


def test_a_shootable_item_only_hurt_by_some_weapons():
    game = barrel_game([barrel(5.5, target_weapons=("Pea",))], [counting("shot:Barrel")], [counted()])
    shoot(game)
    assert game.round.logic.counters["hits"] == 0.0 and game.round.logic.item_health == {}


def test_weapons_are_saved_and_follow_renamed_and_deleted_guns():
    from mapfile import Entity
    level = Level.blank(8, 8)
    level.targets = [Target("Wall", [[1, 1]], weapons=("Rail", "Knife"))]
    level.prefabs = [Entity(0, 0, name="Barrel", shootable=True, target_weapons=("Rail",))]
    again = parse_level(json.loads(level_text(level)))
    assert again.targets == level.targets and again.prefabs == level.prefabs
    assert Target.from_dict({"cells": [[1, 1]], "weapons": ["A", "A", 3, ""]}).weapons == ("A",)
    level.rename_reference("gun", "Rail", "Railgun")
    assert level.targets[0].weapons == ("Railgun", "Knife") and level.prefabs[0].target_weapons == ("Railgun",)
    level.rename_reference("gun", "Railgun", "")
    assert level.targets[0].weapons == ("Knife",) and level.prefabs[0].target_weapons == ()


def test_the_editor_limits_a_target_to_some_weapons(ed):
    from mapfile import Entity
    ed.level.guns = [Gun("Rail"), Gun("Knife", shot="melee")]
    ed.do("tool:target")
    drag(ed, (5, 5), (5, 5))
    target = ed.selected_target()
    row = next(r for r in ed.details_rows() if r.field.key == "weapons.0")
    assert row.field.labels[""] == "(any weapon)" and {"Rail", "Knife"} <= set(row.field.choices)
    row.field.set("Rail")
    next(r for r in ed.details_rows() if r.field.key == "weapons.1").field.set("Knife")
    assert target.weapons == ("Rail", "Knife")
    next(r for r in ed.details_rows() if r.field.key == "weapons.0").field.set("")
    assert target.weapons == ("Knife",)
    ed.do("guns")
    ed.gun_selected = 1
    ed.set_gun("name", "Blade")
    assert target.weapons == ("Blade",)
    ed.delete_gun()
    assert target.weapons == ()
    ed.level.prefabs = [Entity(0, 0, name="Barrel", shootable=True)]
    ed.do("prefabs")
    ed.prefab_selected = 0
    next(r for r in ed.details_rows() if r.field.key == "target_weapons.0").field.set("Rail")
    assert ed.level.prefabs[0].target_weapons == ("Rail",)


# ------------------------------------------------------------------ effects while damaged

def attached(game, viewer=(2.5, 5.5)):
    from particles import ParticleSystem, damaged_in_view
    from mapfile import Effect
    system = ParticleSystem([Effect("Smoke", kind="stream"), Effect("Sparks", kind="stream")])
    logic = game.round.logic
    return damaged_in_view(system, game.level, game.world, game.items, logic.damaged, logic.items_damaged, viewer,
                           1 / 60)


def test_a_target_smokes_from_its_first_strike_until_it_is_destroyed():
    from entities import Entities
    game = target_game([wall(health=60.0, damaged_effects=("Smoke",)),
                        wall("Other", rows=(3,), damaged_effects=("Smoke",))])
    game.items = Entities(game.level, game.world)
    assert attached(game) == []
    shoot(game)
    assert game.round.logic.damaged == {"Wall": 1} and attached(game) == [("damaged", "Wall", 0, "Smoke")]
    assert game.logic.view().damaged == {"Wall": 1}
    shoot(game, 2)
    assert game.round.logic.damaged == {} and attached(game) == []
    game.round.new_game()
    shoot(game)
    game.round.logic.repair("Wall")                         # (repaired whole: no more smoke)
    assert game.round.logic.damaged == {}


def test_each_copy_of_a_shootable_prefab_plays_all_its_effects_once_hit_until_destroyed_and_joiners_are_told():
    from logic import LogicView
    game = barrel_game([barrel(5.5, damaged_effects=("Smoke", "Sparks")),
                        barrel(6.5, 3.5, damaged_effects=("Smoke", "Sparks"))])
    shoot(game)
    assert attached(game) == [("damaged_item", 0, 0, "Smoke"), ("damaged_item", 0, 0, "Sparks")]
    view = LogicView.from_dict(json.loads(json.dumps(game.logic.view().to_dict())))
    assert view.damaged_items == {0: 1} and view.damaged == {}
    shoot(game)
    assert attached(game) == []                             # (destroyed: they stop)
    assert LogicView.from_dict({k: v for k, v in view.to_dict().items()
                                if k not in ("damaged", "damaged_items")}).damaged_items == {}


def test_stacking_effects_play_once_more_with_every_hit_a_little_apart():
    from particles import stack_shift
    tough = barrel(5.5, damaged_effects=("Smoke",), damaged_stack=True)
    tough.target_health = 1000.0
    game = barrel_game([tough])
    shoot(game, 3)
    assert game.round.logic.items_damaged == {0: 3}
    assert attached(game) == [("damaged_item", 0, n, "Smoke") for n in range(3)]
    shifts = {stack_shift(n) for n in range(16)}
    assert len(shifts) == 16 and all(math.hypot(*s) < 0.6 for s in shifts)
    game.round.logic.items_damaged[0] = 99
    assert len(attached(game)) == 16                        # (no more than MAX_DAMAGE_STACK)
    game.level.entities[0].damaged_stack = False
    assert len(attached(game)) == 1


def test_a_removed_item_stops_smoking_and_renamed_effects_follow():
    from mapfile import Entity
    game = barrel_game([barrel(5.5, damaged_effects=("Smoke",))],
                       [Trigger("go", "shot:Barrel", actions=[Action("remove_item")])])
    shoot(game)
    assert game.round.logic.items_damaged == {}
    level = Level.blank(6, 6)
    level.targets = [Target("Wall", [[1, 1]], damaged_effects=("Smoke", "Sparks"), damaged_stack=True)]
    level.prefabs = [Entity(0, 0, name="Barrel", shootable=True, damaged_effects=("Smoke",), damaged_stack=True)]
    again = parse_level(json.loads(level_text(level)))
    assert again.targets == level.targets and again.prefabs == level.prefabs
    assert Target.from_dict({"cells": [[1, 1]], "damaged_effect": "Old"}).damaged_effects == ("Old",)
    assert Entity.from_dict({"x": 1, "y": 1, "damaged_effect": "Old"}).damaged_effects == ("Old",)
    level.rename_reference("effect", "Smoke", "Fumes")
    assert level.targets[0].damaged_effects == ("Fumes", "Sparks") and level.prefabs[0].damaged_effects == ("Fumes",)
    level.rename_reference("effect", "Fumes", "")
    assert level.targets[0].damaged_effects == ("Sparks",) and level.prefabs[0].damaged_effects == ()


def test_the_while_damaged_effects_are_picked_in_the_editor(ed):
    from mapfile import Effect, Entity
    ed.level.effects = [Effect("Smoke"), Effect("Sparks")]
    ed.do("tool:target")
    drag(ed, (5, 5), (5, 5))
    row = next(r for r in ed.details_rows() if r.field.key == "damaged_effects.0")
    assert "Smoke" in row.field.choices and "damaged_stack" not in [r.field.key for r in ed.details_rows()]
    row.field.set("Smoke")
    assert ed.selected_target().damaged_effects == ("Smoke",)
    ed.level.prefabs = [Entity(0, 0, name="Barrel", shootable=True)]
    ed.do("prefabs")
    ed.prefab_selected = 0
    next(r for r in ed.details_rows() if r.field.key == "damaged_effects.0").field.set("Smoke")
    next(r for r in ed.details_rows() if r.field.key == "damaged_effects.1").field.set("Sparks")
    next(r for r in ed.details_rows() if r.field.key == "damaged_stack").field.set(True)
    assert ed.level.prefabs[0].damaged_effects == ("Smoke", "Sparks") and ed.level.prefabs[0].damaged_stack
    next(r for r in ed.details_rows() if r.field.key == "damaged_effects.0").field.set("")
    assert ed.level.prefabs[0].damaged_effects == ("Sparks",)
    ed.draw(pygame.display.get_surface())
