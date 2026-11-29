"""Mystery boxes: spinning one with the use key, the gun it shows, taking it or losing it, and joiners seeing it."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import physics
from entities import BOX_GUN_SIZE, Entities, PlayerStats
from inventory import Inventory
from mapfile import Entity, Gun, Level, import_things, load_level, save_level
from world import World


def box_level(**settings):
    level = Level.blank(12, 12)
    level.guns = [Gun(name="Pistol", tile=16), Gun(name="Shotgun", tile=17, held_tile=40), Gun(name="Rifle", tile=18)]
    level.entities.append(Entity(4.5, 4.5, tile=12, effect="box", mode="persistent", size=0.5,
                                 **{"price": 950.0, "box_spin": 4.0, "box_wait": 10.0, **settings}))
    return level


def running(level):
    return Entities(level, World(level, 64))


def by_box():
    return physics.Player(4.5, 5.0, 0.0)


def rich():
    return PlayerStats(money=2000.0)


def spin(items, stats=None, inventory=None, who=1):
    return items.buy(by_box(), stats or rich(), inventory if inventory is not None else Inventory(), who=who)


def test_a_box_survives_save_and_load_with_its_guns_and_times(tmp_path):
    level = box_level(box_guns=("Shotgun", "Rifle"), box_spin=2.5, box_wait=7.0)
    save_level(str(tmp_path / "m.json"), level)
    box = load_level(str(tmp_path / "m.json")).entities[0]
    assert (box.effect, box.box_guns, box.box_spin, box.box_wait) == ("box", ("Shotgun", "Rifle"), 2.5, 7.0)


def test_bad_box_values_in_a_file_are_clamped_or_dropped():
    box = Entity.from_dict({"x": 1.5, "y": 1.5, "effect": "box", "box_guns": ["Rifle", 3, ""], "box_spin": -1,
                            "box_wait": 99999})
    assert box.box_guns == ("Rifle",) and box.box_spin == 0.5 and box.box_wait == 600.0


def test_the_use_key_pays_for_a_spin_and_the_box_chooses_a_gun():
    items = running(box_level())
    stats = rich()
    assert spin(items, stats) == "Spinning the mystery box for $950"
    assert stats.money == 1050.0
    assert items.items[0].box_gun in ("Pistol", "Shotgun", "Rifle")
    assert items.picked == [(1, items.items[0].entity)]                 # (a zombies trigger can hear of it)


def test_without_the_money_nothing_spins():
    items = running(box_level())
    stats = PlayerStats(money=100.0)
    assert "Not enough money" in spin(items, stats)
    assert stats.money == 100.0 and items.items[0].box_gun == ""


def test_a_free_box_spins_for_nothing():
    items = running(box_level(price=0.0))
    assert spin(items, PlayerStats()) == "Spinning the mystery box"


def test_the_gun_can_only_be_taken_after_the_spin_and_only_by_who_paid():
    items = running(box_level(box_guns=("Shotgun",)))
    inventory = Inventory()
    spin(items, inventory=inventory)
    assert spin(items, inventory=inventory) is None                     # still spinning
    items.advance(4.0)
    assert spin(items, who=2) is None                                   # someone else: not theirs, and no new spin
    assert items.offer(by_box(), 2) is None
    assert items.offer_line(items.offer(by_box(), 1)) == ("E: take Shotgun", 0.0)
    stats = rich()
    assert spin(items, stats, inventory) == "Took Shotgun"
    assert stats.money == 2000.0                                        # (taking it costs nothing more)
    assert inventory.current().gun.name == "Shotgun"                    # in their hands at once
    assert items.items[0].box_gun == ""                                 # the box can be spun again


def test_a_gun_nobody_takes_is_gone_after_the_wait_and_the_box_can_spin_again():
    items = running(box_level())
    spin(items)
    items.advance(4.0 + 9.9)
    assert items.items[0].box_gun != ""
    items.advance(0.2)
    assert items.items[0].box_gun == ""
    assert spin(items, who=2).startswith("Spinning")


def test_the_box_prefers_a_gun_the_player_does_not_carry():
    level = box_level(box_guns=("Pistol", "Rifle"))
    items = running(level)
    inventory = Inventory()
    inventory.give_gun(level.guns[0])
    for _ in range(20):
        spin(items, inventory=inventory)
        assert items.items[0].box_gun == "Rifle"
        items.items[0].box_gun = ""


def test_an_empty_list_means_every_gun_and_a_box_with_no_guns_does_not_charge():
    level = box_level()
    assert running(level).box_choices(level.entities[0]) == ["Pistol", "Shotgun", "Rifle"]
    level = box_level(box_guns=("Gone",))
    items, stats = running(level), rich()
    assert spin(items, stats) == "The mystery box has no guns to give" and stats.money == 2000.0


def test_touching_a_box_does_nothing():
    items = running(box_level(price=0.0))
    stats = PlayerStats()
    assert items.touch(by_box(), stats, Inventory()) == []


def test_the_gun_floats_above_the_box_as_its_held_picture():
    items = running(box_level(box_guns=("Shotgun",)))
    assert len(items.sprites()) == 1                                    # just the box while idle
    spin(items)
    items.advance(4.0)
    gun = items.sprites()[-1]
    assert gun[4] == 40 and gun[3] == BOX_GUN_SIZE                      # Shotgun's Held (side) tile
    assert gun[2] + BOX_GUN_SIZE / 2 > items.items[0].z + 0.5           # its middle above the box's top


def test_a_spinning_box_flips_through_its_guns():
    items = running(box_level(box_guns=("Pistol", "Rifle")))
    spin(items)
    seen = set()
    for _ in range(30):
        items.advance(0.1)
        seen.add(items.sprites()[-1][4])
    assert seen == {16, 18}


def test_a_joiner_sees_the_host_box_states_on_its_own_clock():
    level = box_level()
    host, joiner = running(level), running(level)
    joiner.clock = 100.0
    spin(host)
    host.advance(1.0)
    joiner.set_box_states(host.box_states())
    item = joiner.items[0]
    assert item.box_gun == host.items[0].box_gun and item.box_owner == 1
    assert abs(item.box_ready_at - 103.0) < 1e-6 and abs(item.box_gone_at - 113.0) < 1e-6
    joiner.set_box_states({})
    assert item.box_gun == ""


def test_importing_a_box_prefab_brings_its_guns():
    source = box_level()
    source.prefabs.append(Entity(0, 0, name="Box", effect="box", box_guns=("Rifle",)))
    level = Level.blank(8, 8)
    import_things(level, source, {("prefabs", "Box")})
    assert [g.name for g in level.guns] == ["Rifle"]
