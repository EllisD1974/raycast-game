"""Thin walls (rails.py, mapfile.RailKind and Rail, rail_editor.py): railings on the edges between cells, seen from
both sides with their end and middle pictures, that bodies cannot walk through, enemies' pathing goes round, and
bullets stop at unless they are shoot-through; and the editor's Rail tool."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pygame
import pytest

from mapfile import AmmoType, Gun, Level, Rail, RailKind, level_text, parse_level
from pathing import Pathing
from physics import Player, step
from projectiles import Projectiles, melee_strike
from rails import piece_tiles
from world import World

LEFT, RIGHT, MIDDLE = 4, 10, (2, 3)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def railed(*rails, height=0.6, shoot_through=False, size=12):
    """A walled room with a railing of type "Rail" on the edges `rails` ((x, y, side) each)."""
    level = Level.blank(size, size)
    level.rail_kinds = [RailKind("Rail", LEFT, RIGHT, MIDDLE, height, shoot_through)]
    level.rails = [Rail(x, y, side, kind="Rail") for x, y, side in rails]
    return level


def across(y=6, x0=2, x1=10):
    """A railing along the line y from x0 to x1."""
    return [(x, y, "h") for x in range(x0, x1)]


# ------------------------------------------------------------------ the map file

def test_railings_are_saved_and_loaded_and_bad_ones_dropped():
    level = railed(*across(), (10, 6, "v"), height=1.5, shoot_through=True)
    again = parse_level(json.loads(level_text(level)))
    assert again.rail_kinds == level.rail_kinds and again.rails == level.rails
    assert '"rails"' not in level_text(Level.blank(5, 5))
    data = json.loads(level_text(level))
    data["rails"] += [{"x": 2, "y": 6, "side": "h", "kind": "Rail"},           # (the same edge twice)
                      {"x": 40, "y": 1, "kind": "Rail"}, {"x": 1, "y": 1, "kind": "Nothing"}]
    assert len(parse_level(data).rails) == len(level.rails)
    kind = RailKind.from_dict({"left": 5, "middle": [], "height": 99, "shoot_through": 1})
    assert (kind.right, kind.middle, kind.height, kind.shoot_through) == (5, (5,), 8.0, True)


def test_the_far_edges_of_the_map_take_railings_and_resizing_keeps_them_in_place():
    level = railed((11, 12, "h"), (12, 3, "v"), (4, 4, "h"))
    assert len(parse_level(json.loads(level_text(level))).rails) == 3
    level.resize_edges(left=2, top=-1)
    assert [(r.x, r.y, r.side) for r in level.rails] == [(13, 11, "h"), (14, 2, "v"), (6, 3, "h")]
    level.resize(8, 8)
    assert [(r.x, r.y) for r in level.rails] == [(6, 3)]


# ------------------------------------------------------------------ which picture each piece shows

def test_the_ends_of_a_railing_show_the_end_pictures_from_either_side():
    level = railed(*across(x0=2, x1=6))
    tiles = piece_tiles(level, level.rails)
    # from the south (facing it, x runs left to right): the west end is the left one
    assert [tiles[(x, 6, "h")][0] for x in range(2, 6)] == [LEFT, *(level.rail_kinds[0].tile_at(x, 6, "h")
                                                                     for x in (3, 4)), RIGHT]
    # from the north it is the other way round
    assert tiles[(2, 6, "h")][1] == RIGHT and tiles[(5, 6, "h")][1] == LEFT
    assert all(tiles[(x, 6, "h")][0] in MIDDLE for x in (3, 4))


def test_a_railing_goes_round_corners_and_one_of_another_type_is_not_part_of_it():
    level = railed((2, 6, "h"), (3, 6, "h"), (4, 6, "v"), (4, 7, "v"))
    level.rails[1].x = 3
    tiles = piece_tiles(level, level.rails)
    assert tiles[(3, 6, "h")][0] in MIDDLE and tiles[(4, 6, "v")][0] in MIDDLE     # (the corner joins them)
    level.rail_kinds.append(RailKind("Other", 7, 8, (9,)))
    level.rails[2].kind = level.rails[3].kind = "Other"
    tiles = piece_tiles(level, level.rails)
    assert tiles[(3, 6, "h")][0] == RIGHT and tiles[(4, 6, "v")] in ((7, 8), (8, 7))


def test_a_middle_picture_is_picked_by_place_and_stays_the_same():
    kind = RailKind(middle=(1, 2, 3))
    picks = {kind.tile_at(x, 5, "h") for x in range(30)}
    assert picks == {1, 2, 3} and kind.tile_at(7, 5, "h") == kind.tile_at(7, 5, "h")


def test_each_piece_is_two_flat_pictures_back_to_back_a_cell_wide():
    world = World(railed((3, 6, "h"), (8, 2, "v"), height=0.9), 16)
    sprites = world.rails.sprites
    assert len(sprites) == 4 and world.rails.count == 2
    (x, y, z, size, tile, *_rest, facing, spans, width) = sprites[0]
    assert (x, y, z, size, width, spans) == (3.5, 6.0, 0.0, 0.9, 1.0, (1, 1)) and facing == pytest.approx(math.pi / 2)
    assert sprites[1][9] == pytest.approx(math.pi * 1.5) and sprites[2][:2] == (8.0, 2.5)


def test_a_railing_is_drawn_from_both_sides():
    from atlas import ATLAS_PATH, atlas_array, slice_tiles
    from renderer import Renderer
    tiles = slice_tiles(pygame.image.load(ATLAS_PATH))
    renderer = Renderer(atlas_array(tiles))
    plain, level = World(railed(), len(tiles)), railed(*across(x0=0, x1=12), height=0.6)
    world = World(level, len(tiles))
    for y, angle in ((9.5, -math.pi / 2), (3.5, math.pi / 2)):
        eye = Player(6.0, y, 0.0, angle=angle)
        with_rail = pygame.surfarray.array3d(renderer.draw(world, eye)).copy()
        without = pygame.surfarray.array3d(renderer.draw(plain, eye))
        changed = np.any(with_rail != without, axis=2)
        rows = np.nonzero(changed.any(axis=0))[0]
        assert changed.sum() > 1000 and rows.min() > with_rail.shape[1] // 2 - 20     # (low down: a railing)


# ------------------------------------------------------------------ what it stops

def walk_into(level, x=6.0, y=8.0, angle=-math.pi / 2, seconds=2.0):
    world = World(level, 16)
    body = Player(x, y, 0.0, angle=angle)
    for _ in range(round(seconds * 60)):
        step(world, body, 1, 0, 0.0, False, 1 / 60)
    return body


def test_bodies_cannot_walk_through_a_railing_but_step_over_a_low_one():
    body = walk_into(railed(*across()))
    assert 6.0 < body.y < 6.5                                   # (stopped against it, on its side)
    assert walk_into(railed(*across(), height=0.1)).y < 5.0     # no taller than a step: stepped over
    assert walk_into(railed()).y < 5.0
    body = walk_into(railed(*across()), x=1.5)                  # round its end, past x 2
    assert body.y < 6.0 or body.x < 2.0


def test_a_body_a_railing_stands_over_can_still_get_out():
    body = walk_into(railed(*across()), y=6.05, angle=math.pi / 2, seconds=0.5)
    assert body.y > 6.5


def test_enemies_find_their_way_round_a_railing():
    level = railed(*across(x0=1, x1=9))
    world = World(level, 16)
    paths = Pathing(world.for_enemies())
    field = paths.field((0, 5, 3))
    assert paths.next_place(field, (0, 5, 6)) != (0, 5, 5)     # (not straight across it)
    cost = field.at(0, 5, 6)
    assert cost > 10 * 4                                        # the long way round, past its end at x 9
    plain = Pathing(World(railed(), 16).for_enemies())
    assert plain.field((0, 5, 3)).at(0, 5, 6) == 30
    assert Pathing(World(railed(*across(x0=1, x1=9), height=0.1), 16).for_enemies()).field((0, 5, 3)).at(0, 5, 6) == 30


def test_bullets_stop_at_a_railing_unless_it_is_shoot_through():
    for shoot_through, stops in ((False, True), (True, False)):
        world = World(railed(*across(), shoot_through=shoot_through), 16)
        body = Player(6.0, 9.0, 0.0, angle=-math.pi / 2)
        (start, end, hit), = Projectiles().raycast(world, body, Gun("Rail", raycast=True), AmmoType(range=50.0))
        assert (hit is not None and 6.0 < hit.y < 6.1) == stops
        if not stops:
            assert hit is not None and hit.y < 2.0                   # (on to the wall beyond)
    world = World(railed(*across()), 16)
    body = Player(6.0, 9.0, 0.4, angle=-math.pi / 2)            # (eye over its top: flies on)
    (_, _, hit), = Projectiles().raycast(world, body, Gun("Rail", raycast=True), AmmoType(range=50.0))
    assert hit is not None and hit.y < 2.0


def test_flying_bullets_and_swings_stop_at_a_railing_too():
    world = World(railed(*across()), 16)
    body = Player(6.0, 9.0, 0.0, angle=-math.pi / 2)
    flying = Projectiles()
    flying.fire(body, Gun("Slow"), AmmoType(speed=30.0, range=50.0), 0)
    hits = []
    for _ in range(60):
        hits += flying.update(world, 1 / 60)
    assert hits and 6.0 < hits[0].y < 6.1
    body.y = 6.6
    swing = melee_strike(world, body, Gun("Knife", shot="melee", reach=1.5))
    assert swing is not None and 6.0 < swing.y < 6.1
    behind = melee_strike(world, body, Gun("Knife", shot="melee", reach=1.5), targets=[(1, 6.0, 5.5, 0.0, 1.0)])
    assert behind is None or behind.target is None             # (no hitting someone through it)


# ------------------------------------------------------------------ the editor

@pytest.fixture
def ed(tmp_path):
    import map_editor
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(12, 12)
    editor.show_legend = False
    editor.draw(pygame.display.get_surface())
    return editor


def screen_point(ed, point):
    origin = ed.cell_rect(0, 0)
    return origin.x + point[0] * ed.zoom, origin.y + point[1] * ed.zoom


def drag(ed, a, b, button=1):
    pa, pb = screen_point(ed, a), screen_point(ed, b)
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pa, button=button))
    ed.on_mouse_move(pygame.event.Event(pygame.MOUSEMOTION, pos=pb, rel=(0, 0), buttons=(1, 0, 0)))
    ed.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pb, button=button))


def test_the_rail_tool_lays_and_takes_off_railings(ed):
    ed.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a, mod=0, unicode="a"))
    assert ed.tool == "rail" and ed.details_width() > 0
    drag(ed, (2, 6), (6, 6.3))                                  # (along x: the longer way)
    assert [(r.x, r.y, r.side) for r in ed.level.rails] == [(2, 6, "h"), (3, 6, "h"), (4, 6, "h"), (5, 6, "h")]
    assert [k.name for k in ed.level.rail_kinds] == ["Railing"] and ed.level.rails[0].kind == "Railing"
    drag(ed, (6, 6), (6, 9))
    assert len(ed.level.rails) == 7 and ed.level.rails[-1].side == "v"
    drag(ed, (3, 6), (5, 6), button=3)
    assert len(ed.level.rails) == 5
    ed.draw(pygame.display.get_surface())
    ed.do("undo")
    assert len(ed.level.rails) == 7


def test_the_rail_tools_pane_sets_up_the_picked_type(ed):
    ed.do("tool:rail")
    drag(ed, (2, 6), (5, 6))
    ed.add_rail_kind()
    assert ed.rail_kind_pick == "Railing 2"
    drag(ed, (2, 2), (2, 5))
    keys = [r.field.key for r in ed.details_rows()]
    assert {"rail_pick_0", "rail_pick_1", "name", "height", "shoot_through", "rail_left", "rail_right",
            "rail_mid0", "rail_mid_add"} <= set(keys)
    ed.tile_target = "rail_right"
    ed.atlas_drag = ((7, 0), (7, 0))
    ed.finish_atlas_drag()
    ed.add_rail_middle()
    ed.atlas_drag = ((9, 0), (9, 0))
    ed.finish_atlas_drag()
    kind = ed.level.rail_kind_named("Railing 2")
    assert kind.right == 7 and kind.middle[-1] == 9 and len(kind.middle) == 2
    ed.set_rail_kind("height", 1.25)
    ed.set_rail_kind("name", "Fence")
    assert {r.kind for r in ed.level.rails if r.side == "v"} == {"Fence"} and kind.height == 1.25

    ed.rail_drag = ((3, 6), (3, 6), False)                      # a click on a piece of the first type picks it
    ed.finish_rail_drag(screen_point(ed, (3.5, 6.05)))
    assert ed.rail_kind_pick == "Railing"
    ed.draw(pygame.display.get_surface())
    assert ed.details_delete_label() == "Delete this railing type"
    ed.delete_selected()
    assert [k.name for k in ed.level.rail_kinds] == ["Fence"] and {r.kind for r in ed.level.rails} == {"Fence"}


def test_railing_types_can_be_imported_from_another_map():
    from mapfile import import_things
    source = railed(*across())
    level = Level.blank(8, 8)
    result = import_things(level, source, {("rail_kinds", "Rail")})
    assert level.rail_kinds == source.rail_kinds and result.added == [("rail_kinds", "Rail")]
    assert level.rails == []                                    # (the type, not the pieces)


def test_a_crowd_of_enemies_is_never_pushed_through_a_railing():
    import random
    from game import Game
    from test_session import FIRST_CHARACTER
    from test_zombies import quick
    from mapfile import Enemy
    level = railed(*across(x0=0, x1=12))
    level.settings = quick()
    level.enemies = [Enemy(name="Walker", radius=0.4)]
    game = Game(level, World(level, 16), random.Random(1), character_tile=FIRST_CHARACTER)
    game.round.number = 1
    enemies = [game.round.add_enemy(0, 5.0 + i * 0.05, 6.45, 0, 0.0) for i in range(4)]
    for _ in range(30):
        game.round.crowd(game.world.for_enemies())
    assert all(e.body.y > 6.0 for e in enemies)
