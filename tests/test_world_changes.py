"""Cells that change during a game (world.World.close_cells, open_cells, set_blocks, for_enemies): doors that close
a cell for everyone, and cells that stop only players or only enemies (a boarded-up window)."""
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from constants import MOVE_SPEED
from game import Inputs, move_body
from lighting import LightSystem
from mapfile import AmmoType, Gun, Level
from physics import Player, step
from projectiles import Projectiles
from world import World

DT = 1 / 60
DOOR = [(8, y) for y in range(1, 11)]          # a column of cells across the whole room


def room():
    return World(Level.blank(20, 12), 64)


def walk(world, seconds=3.0):
    """How far east a player starting at (3.5, 5.5) gets."""
    body = Player(3.5, 5.5, 0.0)
    for _ in range(round(seconds / DT)):
        move_body(world, body, Inputs(forward=1), DT)
    return body.x


def shot_lands(world):
    """Where a bullet fired east from (3.5, 5.5) strikes something (the room's far wall is at 19)."""
    bullets = Projectiles(random.Random(1))
    bullets.fire(Player(3.5, 5.5, 0.0), Gun(spread=0.0), AmmoType(speed=20.0, range=30.0), 0)
    for _ in range(200):
        for hit in bullets.update(world, DT):
            return hit.x
    return None


def test_a_closed_cell_stops_walking_bullets_and_sight():
    world = room()
    assert walk(world) > 9.0
    world.close_cells(DOOR, 5)
    assert walk(world) < 8.0
    assert shot_lands(world) < 8.0
    assert not world.line_clear((3.5, 5.5, 0.5), (12.5, 5.5, 0.5))
    assert world.solid[5, 8] and world.wall_tex[5, 8] == 5 and world.is_closed(8, 5)


def test_opening_a_cell_puts_back_what_the_level_made():
    world = room()
    before = {name: getattr(world, name).copy() for name in
              ("solid", "wall_tex", "blocked", "wall_on", "wall_sides", "pane_tex", "light_occluder")}
    world.close_cells(DOOR, 5)
    world.open_cells(DOOR)
    for name, array in before.items():
        assert np.array_equal(getattr(world, name), array), name
    assert walk(world) > 9.0 and not world.is_closed(8, 5)


def test_closing_again_and_opening_twice_do_nothing_more():
    world = room()
    world.close_cells(DOOR, 5)
    world.close_cells(DOOR, 7)                  # (already closed: keeps what it saved the first time)
    world.open_cells(DOOR)
    world.open_cells(DOOR)
    assert not world.solid[5, 8] and walk(world) > 9.0


def test_every_change_counts_a_revision():
    world = room()
    start = int(world.revision[0])
    world.close_cells(DOOR, 5)
    world.open_cells(DOOR)
    world.set_blocks(DOOR, enemies=True)
    assert int(world.revision[0]) == start + 3
    assert world.for_team(1).revision is world.revision and world.for_enemies().revision is world.revision


def test_a_door_casts_a_shadow():
    world = room()
    lights = LightSystem(Level.blank(20, 12), world)
    world.close_cells(DOOR, 5)
    assert lights.occluder[5, 8] == 1
    world.open_cells(DOOR)
    assert lights.occluder[5, 8] == 0


def test_an_enemy_block_stops_enemies_only():
    world = room()
    world.set_blocks(DOOR, enemies=True)
    assert walk(world) > 9.0                    # players go through
    assert walk(world.for_enemies()) < 8.0
    assert shot_lands(world) > 18.0             # and so do bullets


def test_a_player_block_stops_players_only():
    world = room()
    world.set_blocks(DOOR, players=True)
    assert walk(world) < 8.0
    assert walk(world.for_team(1)) < 8.0        # whatever their team
    assert walk(world.for_enemies()) > 9.0
    world.set_blocks(DOOR, players=False)
    assert walk(world) > 9.0


def test_blocks_are_per_floor():
    level = Level.blank(20, 12, floors=2)
    world = World(level, 64)
    world.set_blocks(DOOR, players=True, floor=1)
    assert walk(world) > 9.0                    # (the ground floor is open)


def test_walking_at_a_speed_of_its_own():
    world = room()
    slow, fast = Player(3.5, 5.5, 0.0), Player(3.5, 3.5, 0.0)
    for _ in range(30):
        step(world, slow, 1, 0, 0, False, DT, speed=1.0)
        step(world, fast, 1, 0, 0, False, DT)
    assert math.isclose(slow.x - 3.5, 0.5, abs_tol=1e-6)
    assert math.isclose(fast.x - 3.5, MOVE_SPEED * 0.5, abs_tol=1e-6)


# ------------------------------------------------------------------ doors on one floor

def two_floors():
    """A 20 x 12 room 1 tall, and over all of it a second floor from 1.5 to 2.5."""
    level = Level.blank(20, 12, floors=2)
    for y in range(12):
        for x in range(20):
            level.set("floor_h2", x, y, 1.5)
            level.set("ceil_h2", x, y, 2.5)
    return level


def test_a_cell_closed_on_the_ground_floor_leaves_the_floor_above_open():
    world = World(two_floors(), 64)
    world.close_cells(DOOR, 5, floor=0)
    assert world.wall_on[:, 5, 8].tolist() == [1, 0] and not world.blocked[5, 8]
    assert world.span_at(8.5, 5.5, 0.0, current=0) == -1
    assert world.span_at(8.5, 5.5, 1.5, current=1) == 1
    assert world.is_closed(8, 5, 0) and not world.is_closed(8, 5, 1)


def test_a_cell_closed_on_the_floor_above_leaves_the_ground_floor_open():
    world = World(two_floors(), 64)
    world.close_cells(DOOR, 5, floor=1)
    assert world.wall_on[:, 5, 8].tolist() == [0, 1]
    assert world.span_at(8.5, 5.5, 0.0, current=0) == 0 and walk(world) > 9.0
    assert world.span_at(8.5, 5.5, 1.5, current=1) == -1
    assert world.light_occluder[5, 8] == 0                      # (only ground floor walls stop light)


def test_a_door_above_hangs_into_a_taller_room_below_and_opening_it_puts_the_ceiling_back():
    level = two_floors()
    level.grids["ceil_h"] = [[2.0] * 20 for _ in range(12)]     # the ground floor's ceiling above floor 2's floor
    world = World(level, 64)
    before = world.ceil_plane.copy()
    world.close_cells(DOOR, 5, floor=1)
    assert world.ceil_of(0, 8.5, 5.5) == 1.5                    # down to the door's base
    world.open_cells(DOOR, 1)
    assert np.array_equal(world.ceil_plane, before)


def test_doors_on_both_floors_of_a_cell_open_one_at_a_time():
    world = World(two_floors(), 64)
    before = world.wall_on.copy()
    world.close_cells(DOOR, 5, floor=0)
    world.close_cells(DOOR, 7, floor=1)
    assert world.wall_on[:, 5, 8].tolist() == [1, 1] and world.blocked[5, 8]
    world.open_cells(DOOR, 0)
    assert world.wall_on[:, 5, 8].tolist() == [0, 1] and world.wall_tex[5, 8] == 7
    world.open_cells(DOOR, 1)
    assert np.array_equal(world.wall_on, before) and not world.is_closed(8, 5)


def test_a_door_is_on_its_own_floor_by_default_and_every_floor_when_asked():
    from mapfile import Door
    from zombies import apply_doors
    level = two_floors()
    level.doors = [Door("Low", 8, 1, 1, 10)]
    assert Door.from_dict({"x": 8, "y": 1}).floor == 0 and not Door.from_dict({"x": 8, "y": 1}).all_floors
    world = World(level, 64)
    apply_doors(world, level, [False])
    assert world.wall_on[:, 5, 8].tolist() == [1, 0]
    level.doors = [Door("All", 8, 1, 1, 10, all_floors=True)]
    world = World(level, 64)
    apply_doors(world, level, [False])
    assert world.wall_on[:, 5, 8].tolist() == [1, 1]
    apply_doors(world, level, [True])
    assert world.wall_on[:, 5, 8].tolist() == [0, 0]


def test_doors_on_different_floors_may_share_cells_but_do_not_open_together(tmp_path):
    from mapfile import Door, load_level, save_level
    level = two_floors()
    level.doors = [Door("Low", 8, 1, 1, 10), Door("High", 8, 1, 1, 10, floor=1), Door("Beside", 9, 1, 1, 10, floor=1)]
    assert level.door_at(8, 5, 0) == 0 and level.door_at(8, 5, 1) == 1 and level.door_at(9, 5, 0) is None
    assert level.door_groups() == [[0], [1, 2]]
    assert level.door_overlaps(Door("New", 8, 3, all_floors=True))
    assert not level.door_overlaps(Door("New", 9, 3, floor=0))
    save_level(tmp_path / "doors.json", level)
    loaded = load_level(tmp_path / "doors.json")
    assert [(d.name, d.floor) for d in loaded.doors] == [("Low", 0), ("High", 1), ("Beside", 1)]
    level.remove_floor(1)
    assert [d.name for d in level.doors] == ["Low"]


def test_a_door_under_a_wall_on_the_floor_above_leaves_that_walls_look_alone():
    level = two_floors()
    for y in range(1, 11):
        level.set("walls", 8, y, 4)
        level.set_wall_floors(8, y, 0b10)                       # a wall on floor 2 only, over the door
    world = World(level, 64)
    before = (world.wall_tex.copy(), world.wall_sides.copy())
    world.close_cells(DOOR, 1, floor=0)
    assert world.wall_on[:, 5, 8].tolist() == [1, 1]
    assert world.wall_tex[5, 8] == before[0][5, 8]                  # the wall above keeps its tile
    assert world.wall_sides[5, 8, :, 0].tolist() == [1] * 4         # the door's shows on the ground floor's heights
    assert world.wall_sides[5, 8, 0, 1:].tolist() == [0.0, 1.0]
    world.open_cells(DOOR, 0)
    assert np.array_equal(world.wall_tex, before[0]) and np.array_equal(world.wall_sides, before[1])


# ------------------------------------------------------------------ the top of stairs beside a room over a wall

def stair_top_beside_a_room_over_a_wall():
    """Floor 2 (3.0 to 4.75) over cells x >= 8, on a ground floor wall at x = 8 (a doorway upstairs, its ground
    floor walled up); at x = 7 the ground floor is raised to 3.0 (the top of stairs) under a tall ceiling."""
    level = Level.blank(20, 12, floors=2)
    for y in range(1, 11):
        level.set("ceil_h", 7, y, 8.0)
        level.set("floor_h", 7, y, 3.0)
        for x in range(8, 19):
            level.set("floor_h2", x, y, 3.0)
            level.set("ceil_h2", x, y, 4.75)
            level.set("ceil_h", x, y, 2.75)
        level.set("walls", 8, y, 1)
        level.set_wall_floors(8, y, 0b01)                       # the ground floor only
    return level


def test_from_the_top_of_stairs_a_mover_steps_onto_the_room_over_a_wall_and_back():
    world = World(stair_top_beside_a_room_over_a_wall(), 64)
    for view in (world, world.for_enemies()):
        assert view.span_at(8.5, 5.5, 3.0, current=0) == 1          # over the wall's top, onto floor 2
        assert view.span_at_slowly(8.5, 5.5, 3.0, current=0) == 1
        assert view.span_at(8.5, 5.5, 3.0, current=1) == 1
        assert view.span_at(7.5, 5.5, 3.0, current=1) == 0          # and back onto the stairs
        assert view.span_at(8.5, 5.5, 0.0, current=0) == -1         # (from the ground below: the wall)


def test_a_mover_on_floor_2_does_not_drop_through_a_wall_that_fills_floor_2_into_the_room_below():
    level = two_floors()
    for y in range(1, 11):
        level.set("walls", 8, y, 1)
        level.set_wall_floors(8, y, 0b10)                       # floor 2 only: open under it
    world = World(level, 64)
    assert world.span_at(8.5, 5.5, 1.5, current=1) == -1
    assert world.span_at_slowly(8.5, 5.5, 1.5, current=1) == -1
    assert world.span_at(8.5, 5.5, 0.0, current=0) == 0         # (the ground floor walks under it)


def test_enemies_find_their_way_from_the_top_of_stairs_into_the_room_over_a_wall():
    from pathing import Pathing
    world = World(stair_top_beside_a_room_over_a_wall(), 64)
    paths = Pathing(world.for_enemies(), 1.0)
    assert paths.next_place(paths.field((1, 10, 5)), (0, 7, 5)) == (1, 8, 5)
