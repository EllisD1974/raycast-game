"""Map settings: the game mode and rules, the buy menu (saved with the map, edited in the editor's Map settings
section) and buying from it in the game, alone or through a host."""
import json
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import details
import map_editor
import net
from buymenu import BuyMenu, entry_tile, price_text
from entities import PlayerStats
from game import NO_TEAM, Game, Inputs
from mapfile import BUY_KINDS, BuyItem, Entity, Gun, Level, MapSettings, StartItem, level_text, load_level, parse_level, save_level
from session import ClientSession, HostSession
from test_session import FIRST_CHARACTER, make_world, run
from world import World


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def shop_level(cost="money", **rules):
    level = Level.blank(12, 12)
    level.guns = [Gun(name="Pistol", tile=16), Gun(name="Shotgun", tile=17, start_ammo=8)]
    level.settings = MapSettings(buy_menu=True, buy_cost=cost, buy_items=[
        BuyItem(kind="gun", gun="Shotgun", price=300),
        BuyItem(kind="gun", gun="Pistol", price=50),
        BuyItem(kind="health", amount=40, price=20),
        BuyItem(kind="item", item="Key", amount=2, price=0)], **rules)
    return level


def game_for(level, players=(0,)):
    game = Game(level, World(level, 32), random.Random(1))
    for pid in players:
        game.add_player(pid)
    return game


def buy(game, pid, *indices):
    return game.tick({pid: Inputs(buy=indices)}, 1 / 60)[pid].picked


# ------------------------------------------------------------------ the file

def test_settings_are_saved_with_the_map_and_read_back(tmp_path):
    level = shop_level(mode="teams", friendly_fire=True, max_health=150, regen_rate=4, regen_delay=2, start_money=800, kill_score=1,
                       kill_money=300, start_items=[StartItem("gun", "Pistol"), StartItem("item", "Key", 2),
                                                    StartItem("ammo", "", 40)])
    path = tmp_path / "m.json"
    save_level(str(path), level)
    again = load_level(str(path))
    assert again.settings == level.settings
    assert again.settings.buy_items[1] == BuyItem(kind="gun", gun="Pistol", price=50)


def test_ammo_is_not_sold_and_an_older_maps_ammo_entries_are_left_out():
    assert "ammo" not in BUY_KINDS
    data = json.loads(level_text(shop_level()))
    data["settings"]["buy_items"].insert(1, {"kind": "ammo", "ammo": "9mm", "amount": 30, "price": 50})
    assert [b.label() for b in parse_level(data).settings.buy_items] == ["Shotgun", "Pistol", "+40 health", "2 x Key"]


def test_a_map_with_default_settings_saves_none_and_old_maps_load():
    level = Level.blank(5, 5)
    assert '"settings"' not in level_text(level)
    assert parse_level(json.loads(level_text(level))).settings == MapSettings()


def test_unusable_settings_fall_back_to_the_defaults():
    data = json.loads(level_text(Level.blank(5, 5)))
    data["settings"] = {"mode": "battle royale", "max_health": "lots", "buy_cost": "gold", "start_money": -5,
                        "regen_rate": -3, "regen_delay": "soon",
                        "buy_items": [{"kind": "spaceship", "price": -1}, "nonsense"]}
    settings = parse_level(data).settings
    assert settings.mode == "ffa" and settings.max_health == 100.0 and settings.buy_cost == "money"
    assert settings.start_money == 0.0 and settings.regen_rate == 0.0 and settings.regen_delay == 5.0
    assert settings.buy_items == [BuyItem(kind="gun", price=0.0)]


def test_undo_copies_the_settings():
    level = shop_level()
    copy = level.copy()
    copy.settings.buy_items[0].price = 1
    copy.settings.mode = "coop"
    assert level.settings.buy_items[0].price == 300 and level.settings.mode == "ffa"


# ------------------------------------------------------------------ buying

def test_buying_with_money_gives_the_thing_and_takes_the_price():
    game = game_for(shop_level(start_money=400))
    me = game.players[0]
    assert me.stats.money == 400
    assert buy(game, 0, 0) == ["Bought Shotgun for 300"]
    assert me.inventory.find_gun("Shotgun") is not None and me.stats.money == 100
    assert buy(game, 0, 1) == ["Bought Pistol for 50"]
    assert me.inventory.find_gun("Pistol") is not None and me.stats.money == 50


def test_buying_without_enough_money_gives_nothing():
    game = game_for(shop_level(start_money=100))
    me = game.players[0]
    messages = buy(game, 0, 0)
    assert messages[0].startswith("Not enough money")
    assert me.inventory.guns == [] and me.stats.money == 100


def test_buying_with_score_spends_score():
    game = game_for(shop_level("score"))
    me = game.players[0]
    me.stats.score = 25
    me.stats.health = 50
    assert buy(game, 0, 2) == ["Bought +40 health for 20"]
    assert me.stats.health == 90 and me.stats.score == 5
    assert buy(game, 0, 0)[0].startswith("Not enough score")


def test_a_free_menu_costs_nothing():
    game = game_for(shop_level("free"))
    me = game.players[0]
    assert buy(game, 0, 0, 3) == ["Bought Shotgun", "Bought 2 x Key"]
    assert me.inventory.count("Key") == 2 and me.stats.money == 0


def test_nothing_is_bought_when_the_menu_is_off_or_the_entry_is_missing():
    level = shop_level("free")
    level.settings.buy_menu = False
    game = game_for(level)
    assert buy(game, 0, 0) == ["Nothing to buy"]
    game.level.settings.buy_menu = True
    assert buy(game, 0, 9) == ["Nothing to buy"]
    assert game.players[0].inventory.guns == []


def test_full_health_is_not_bought_and_costs_nothing():
    game = game_for(shop_level(start_money=100))
    assert buy(game, 0, 2) == ["Health is already full"]
    assert game.players[0].stats.money == 100


# ------------------------------------------------------------------ items for sale (bought with E)

def sale_level(**entity):
    level = shop_level(start_money=400)
    fields = {"x": 2.3, "y": 1.5, "effect": "gun", "gun": "Shotgun", "price": 300, **entity}
    level.entities = [Entity(**fields)]
    return level


def press_use(game, pid=0):
    picked = game.tick({pid: Inputs(use=True)}, 1 / 60)[pid].picked
    game.tick({pid: Inputs()}, 1 / 60)
    return picked


def test_an_item_for_sale_is_not_picked_up_by_touching_it():
    game = game_for(sale_level())
    me = game.players[0]
    me.body.x = 2.3
    assert game.tick({0: Inputs()}, 1 / 60)[0].picked == []
    assert me.inventory.find_gun("Shotgun") is None and game.items.items[0].present


def test_pressing_use_beside_an_item_for_sale_buys_it_once_a_press():
    game = game_for(sale_level(mode="persistent"))
    me = game.players[0]
    assert press_use(game) == ["Bought Shotgun for $300"]
    assert me.inventory.find_gun("Shotgun") is not None and me.stats.money == 100
    game.tick({0: Inputs(use=True)}, 1 / 60)
    assert game.tick({0: Inputs(use=True)}, 1 / 60)[0].picked == []      # (held: not bought again)
    game.tick({0: Inputs()}, 1 / 60)
    assert press_use(game)[0].startswith("Not enough money") and me.stats.money == 100


def test_an_item_bought_once_is_gone_and_one_far_away_cannot_be_bought():
    game = game_for(sale_level(effect="health", amount=30, price=50))
    me = game.players[0]
    me.stats.health = 50
    assert press_use(game) == ["Bought 30 health for $50"] and me.stats.health == 80
    assert not game.items.items[0].present and press_use(game) == []
    far = game_for(sale_level(x=6.5))
    assert press_use(far) == [] and far.players[0].stats.money == 400


def test_an_item_picked_up_with_e_is_not_picked_up_by_touching_it_and_one_that_stays_gives_each_press():
    game = game_for(sale_level(effect="score", amount=10, price=0, use_key=True, mode="persistent"))
    me = game.players[0]
    me.body.x = 2.3
    assert game.tick({0: Inputs()}, 1 / 60)[0].picked == [] and me.stats.score == 0     # (touching: nothing)
    line, price = game.items.offer_line(game.items.items[0])
    assert line == "E: pick up 10 score" and price == 0
    assert press_use(game) == ["+10 score"] and press_use(game) == ["+10 score"]
    assert me.stats.score == 20 and me.stats.money == 400 and game.items.items[0].present
    once = game_for(sale_level(effect="score", amount=10, price=0, use_key=True))
    assert press_use(once) == ["+10 score"] and not once.items.items[0].present and press_use(once) == []


def test_picked_up_with_e_is_saved_with_the_map_and_set_by_a_prefab(tmp_path):
    level = sale_level(price=0, use_key=True)
    path = tmp_path / "m.json"
    save_level(str(path), level)
    assert load_level(str(path)).entities[0].use_key is True
    assert Entity.from_dict({"x": 1, "y": 1}).use_key is False                          # (an older map: touching)
    level.prefabs = [Entity(0, 0, name="Fountain", effect="health", price=0, use_key=True, mode="persistent")]
    level.entities = [Entity(2.3, 1.5, prefab="Fountain")]
    level.apply_prefabs()
    assert level.entities[0].use_key is True


def test_a_price_is_saved_with_the_map_and_shows_money(tmp_path):
    level = sale_level()
    level.settings = MapSettings()
    assert level.uses_money() and not level.settings.uses_money()
    path = tmp_path / "m.json"
    save_level(str(path), level)
    assert load_level(str(path)).entities[0].price == 300


def test_buys_survive_the_network_message():
    wish = Inputs.from_dict(Inputs(buy=(2, 0)).to_dict())
    assert wish.buy == (2, 0)
    assert Inputs.from_dict({"buy": [1, -1, 999, True, "x"]}).buy == (1,)
    assert Inputs.from_dict({"buy": "lots"}).buy == ()


def test_a_joiner_buys_through_the_host_and_sees_the_money_change():
    level = shop_level(start_money=400)
    host = HostSession(Game(level, make_world(level), random.Random(1), character_tile=FIRST_CHARACTER),
                       net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], until=lambda: client.ready or client.ended)
        assert client.level.settings.buy_menu and client.me.stats.money == 400
        client.step(Inputs(buy=(0,)), 1 / 60)                       # (one step asks for it, once)
        run([host, client], until=lambda: client.me.stats.money == 100)
        assert host.game.players[client.id].inventory.find_gun("Shotgun") is not None
        assert client.me.inventory.find_gun("Shotgun") is not None
    finally:
        client.close()
        host.close()


def test_an_older_maps_starting_gun_becomes_its_starting_loadout():
    assert MapSettings.from_dict({"start_gun": "Pistol"}).start_items == [StartItem("gun", "Pistol")]
    assert MapSettings.from_dict({"start_gun": ""}).start_items == []
    assert MapSettings.from_dict({"start_gun": "Pistol", "start_items": []}).start_items == []
    mended = MapSettings.from_dict({"start_items": [{"kind": "laser", "name": 5, "amount": "lots"}, "junk"]})
    assert mended.start_items == [StartItem("gun", "5", 1.0)]


def test_players_start_with_every_gun_item_and_ammo_of_the_loadout_and_the_first_gun_out():
    level = shop_level(start_items=[StartItem("item", "Key", 2), StartItem("gun", "Shotgun"), StartItem("gun", "Pistol"),
                                    StartItem("ammo", "", 10), StartItem("gun", "Gone")])
    me = game_for(level).players[0]
    assert [g.gun.name for g in me.inventory.guns] == ["Shotgun", "Pistol"] and me.inventory.current().gun.name == "Shotgun"
    assert me.inventory.count("Key") == 2
    assert me.inventory.ammo[""] == 8 + Gun().start_ammo + 10      # (both guns use the default bullet)


# ------------------------------------------------------------------ rules

def test_players_start_and_come_back_with_the_maps_health_and_gun():
    game = game_for(shop_level(max_health=150, start_items=[StartItem("gun", "Pistol")], start_money=500))
    me = game.players[0]
    assert me.stats.health == me.stats.max_health == 150
    assert [g.gun.name for g in me.inventory.guns] == ["Pistol"]
    me.stats.money = 120
    game.hurt(0, 1000)
    assert me.stats.health == 150 and me.stats.money == 120          # (the start money only comes once)
    assert [g.gun.name for g in me.inventory.guns] == ["Pistol"]


def test_health_comes_back_by_itself_once_the_regen_delay_has_passed_since_the_last_hurt():
    game = game_for(shop_level(regen_rate=10, regen_delay=2))
    me = game.players[0]
    game.hurt(0, 50)
    for _ in range(60):                                             # 1 s: still waiting
        game.tick({}, 1 / 60)
    assert me.stats.health == 50
    game.hurt(0, 10)                                                # a new hurt starts the wait again
    for _ in range(150):                                            # 2.5 s: 0.5 s of regen
        game.tick({}, 1 / 60)
    assert me.stats.health == pytest.approx(45, abs=0.5)
    for _ in range(600):
        game.tick({}, 1 / 60)
    assert me.stats.health == me.stats.max_health                   # never past max health


def test_no_regen_by_default_or_while_out():
    game = game_for(shop_level())
    game.hurt(0, 50)
    for _ in range(600):
        game.tick({}, 1 / 60)
    assert game.players[0].stats.health == 50
    game = game_for(shop_level(regen_rate=10, regen_delay=0))
    me = game.players[0]
    me.stats.health, me.alive = 0.0, False
    game.tick({}, 1)
    assert me.stats.health == 0.0


def test_two_teams_split_the_players_and_coop_puts_everyone_on_one():
    game = game_for(shop_level(mode="teams"), players=(0, 1, 2, 3))
    assert [game.players[p].team for p in range(4)] == [1, 2, 1, 2]
    game = game_for(shop_level(mode="coop"), players=(0, 1))
    assert {game.players[p].team for p in range(2)} == {1}
    game = game_for(shop_level(), players=(0, 1))
    assert {game.players[p].team for p in range(2)} == {NO_TEAM}


def test_a_new_map_deals_the_teams_again():
    game = game_for(shop_level(), players=(0, 1))
    level = shop_level(mode="teams")
    game.load_level(level, World(level, 32))
    assert sorted(game.players[p].team for p in range(2)) == [1, 2]


def test_knocking_out_an_opponent_earns_the_reward_but_not_a_teammate():
    game = game_for(shop_level(mode="teams", friendly_fire=True, kill_score=1, kill_money=300), players=(0, 1, 2))
    game.hurt(1, 1000, attacker=0)                                  # 1 is on the other team
    assert game.players[0].stats.score == 1 and game.players[0].stats.money == 300
    game.hurt(2, 1000, attacker=0)                                  # 2 is a teammate
    assert game.players[0].stats.score == 1 and game.players[0].stats.money == 300
    game.hurt(0, 1000, attacker=0)                                  # nor yourself
    assert game.players[0].stats.score == 1


def test_friendly_fire_off_keeps_teammates_safe():
    game = game_for(shop_level(mode="coop"), players=(0, 1))
    assert not game.can_hurt(0, 1) and game.can_hurt(0, 0)
    game.level.settings.friendly_fire = True
    assert game.can_hurt(0, 1)
    game = game_for(shop_level(), players=(0, 1))
    assert game.can_hurt(0, 1)


# ------------------------------------------------------------------ the buy menu in the game

def test_the_buy_menu_lists_the_entries_and_greys_out_what_cannot_be_afforded():
    level, stats = shop_level(), PlayerStats(money=60)
    menu = BuyMenu(None, lambda: level, lambda: stats)
    menu.show()
    items = menu.items((1280, 800))
    buttons = {i.action: i for i in items if i.action and i.action.startswith("buy:")}
    assert buttons["buy:0"].label == "Shotgun   $300" and not buttons["buy:0"].enabled
    assert buttons["buy:1"].enabled and buttons["buy:3"].label == "2 x Key   free"
    click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=buttons["buy:1"].rect.center, button=1)
    assert menu.handle(click, (1280, 800)) == "buy:1"
    assert menu.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_b, mod=0, unicode="b"), (1280, 800)) == "close"
    surface = pygame.Surface((1280, 800), pygame.SRCALPHA)
    menu.draw(surface)


def test_a_long_buy_menu_scrolls_with_a_bar_beside_the_entries():
    level, stats = shop_level(), PlayerStats(money=1000)
    level.settings.buy_items = [BuyItem(kind="health", amount=10, price=i) for i in range(1, 21)]
    menu = BuyMenu(None, lambda: level, lambda: stats)
    menu.show()
    track, thumb = menu.scrollbar((1280, 800))
    entries = [i.rect for i in menu.items((1280, 800)) if (i.action or "").startswith("buy:")]
    assert track.top == entries[0].top and track.bottom == entries[-1].bottom
    menu.handle(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=-50), (1280, 800))
    assert "buy:19" in {i.action for i in menu.items((1280, 800))}
    assert menu.scrollbar((1280, 800))[1].bottom == track.bottom
    menu.draw(pygame.Surface((1280, 800), pygame.SRCALPHA))


def test_an_entry_for_one_team_is_only_listed_and_sold_to_that_team(tmp_path):
    level = shop_level(mode="teams")
    level.settings.buy_items[3].team = 2                            # the Key: team 2 only
    game = game_for(level, players=(0, 1))
    assert [game.players[p].team for p in (0, 1)] == [1, 2]
    assert game.buy(0, 3).endswith("not for sale to your team")
    assert game.buy(1, 3) == "Bought 2 x Key"

    def listed(team):
        menu = BuyMenu(None, lambda: level, lambda: PlayerStats(money=1000), team=lambda: team)
        menu.show()
        return {i.action for i in menu.items((1280, 800)) if i.action and i.action.startswith("buy:")}
    assert listed(1) == {"buy:0", "buy:1", "buy:2"} and listed(2) == {"buy:0", "buy:1", "buy:2", "buy:3"}
    level.settings.mode = "ffa"                                     # no teams: everyone sees it
    assert "buy:3" in listed(0) and game.buy(0, 3) == "Bought 2 x Key"

    save_level(tmp_path / "shop.json", level)
    assert [b.team for b in load_level(tmp_path / "shop.json").settings.buy_items] == [0, 0, 0, 2]


def test_prices_and_icons():
    assert price_text("money", 300) == "$300" and price_text("score", 5) == "5 score"
    assert price_text("free", 300) == "free" and price_text("money", 0) == "free"
    guns = [Gun(name="Shotgun", tile=17)]
    assert entry_tile(BuyItem(kind="gun", gun="Shotgun"), guns) == 17
    assert entry_tile(BuyItem(kind="gun", gun="Shotgun", tile=3), guns) == 3
    assert entry_tile(BuyItem(kind="health"), guns) == -1


# ------------------------------------------------------------------ the editor's Map settings section

@pytest.fixture
def ed(tmp_path):
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(10, 10)
    editor.level.guns = [Gun(name="Pistol"), Gun(name="Rifle")]
    editor.show_legend = False
    editor.draw(pygame.display.get_surface())
    return editor


def click(ed, pos, button=1):
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=button))
    ed.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=button))


def row(ed, name):
    """The Details pane's row `name`, scrolled into view (the pane is short in the test window)."""
    r = next(r for r in ed.details_rows() if r.field.key == name)
    pane = ed.details_rect()
    if r.rect.bottom > pane.bottom:
        ed.details_scroll += r.rect.bottom - pane.bottom + 4
        r = next(r for r in ed.details_rows() if r.field.key == name)
    return r


def choose(ed, name, choice):
    r = row(ed, name)
    click(ed, details.menu_anchor(r).center)
    assert ed.menu_open == name
    for rect, option in details.menu_rects(r):
        if option == choice:
            click(ed, rect.center)
            return
    raise AssertionError(f"{choice} is not in {name}")


def test_j_opens_the_section_on_the_game_rules(ed):
    ed.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j, mod=0, unicode="j"))
    assert ed.settings_mode and ed.section_open()
    assert [r.field.key for r in ed.details_rows()][:1] == ["mode"]
    choose(ed, "mode", "teams")
    assert ed.level.settings.mode == "teams"
    keys = [r.field.key for r in ed.details_rows()]
    assert "regen_rate" in keys and "regen_delay" not in keys       # (the delay only shows once there is regen)
    click(ed, row(ed, "regen_rate").plus.center)
    assert ed.level.settings.regen_rate == 1 and "regen_delay" in [r.field.key for r in ed.details_rows()]
    assert "+1/s after 5s" in ed.rules_summary()
    assert "friendly_fire" in [r.field.key for r in ed.details_rows()]
    choose(ed, "add_start", "gun:Rifle")
    assert ed.level.settings.start_items == [StartItem("gun", "Rifle")]
    ed.do("undo")
    assert ed.level.settings.start_items == []
    ed.draw(pygame.display.get_surface())


def test_the_starting_loadout_takes_any_number_of_guns_items_and_ammo(ed):
    ed.do("mapsettings")
    for choice in ("gun:Pistol", "gun:Rifle", "item:", "ammo:"):
        choose(ed, "add_start", choice)
    items = ed.level.settings.start_items
    assert [(i.kind, i.name) for i in items] == [("gun", "Pistol"), ("gun", "Rifle"), ("item", "Item"), ("ammo", "")]
    assert items[3].amount == 30
    keys = [r.field.key for r in ed.details_rows()]
    assert {"s0_name", "s2_name", "s2_amount", "s3_amount"} <= set(keys) and "s0_amount" not in keys
    ed.set_start_item(2, "name", "  Medkit ")
    ed.set_start_item(1, "kind", "item")
    assert items[2].name == "Medkit" and (items[1].kind, items[1].name, items[1].amount) == ("item", "Item", 1)
    ed.remove_start_item(0)
    assert [i.kind for i in items] == ["item", "item", "ammo"]
    assert "starts with" in ed.rules_summary()
    ed.draw(pygame.display.get_surface())


def test_adding_entries_turns_the_menu_on_and_they_can_be_edited(ed):
    ed.do("mapsettings")
    _rules, _buy, _rows, add = ed.settings_rows()
    click(ed, add.center)
    click(ed, ed.settings_rows()[3].center)
    items = ed.level.settings.buy_items
    assert ed.level.settings.buy_menu
    assert [(b.kind, b.gun) for b in items] == [("gun", "Pistol"), ("gun", "Rifle")]
    assert ed.selected_buy_item() is items[1]
    choose(ed, "kind", "health")
    assert items[1].kind == "health" and items[1].amount == 50
    click(ed, row(ed, "price").plus.center)
    assert items[1].price == 150
    click(ed, details.button_box(row(ed, "move_up")).center)
    assert items[0].kind == "health" and ed.settings_selected == 0
    ed.draw(pygame.display.get_surface())
    ed.delete_selected()
    assert [b.gun for b in ed.level.settings.buy_items] == ["Pistol"]


def test_the_buy_menu_row_adds_any_gun(ed):
    ed.do("mapsettings")
    click(ed, ed.settings_rows()[1].center)
    assert ed.settings_row() == map_editor.BUY_ROW
    choose(ed, "buy_cost", "score")
    choose(ed, "add_buy", "gun:Rifle")
    assert ed.level.settings.buy_cost == "score"
    assert ed.level.settings.buy_items == [BuyItem(kind="gun", gun="Rifle")]
    assert ed.selected_buy_item() is ed.level.settings.buy_items[0]
    add = next(f for f in ed.buy_menu_fields() if f.key == "add_buy")
    assert not any(c.startswith("ammo:") for c in add.choices)             # ammo is not sold
    kind = next(f for f in ed.buy_item_fields(ed.selected_buy_item()) if f.key == "kind")
    assert "ammo" not in kind.choices


def test_renaming_or_deleting_a_gun_follows_into_the_settings(ed):
    ed.level.settings = MapSettings(start_items=[StartItem("gun", "Pistol"), StartItem("item", "Pistol")], buy_items=[BuyItem(kind="gun", gun="Pistol"),
                                                                     BuyItem(kind="gun", gun="Rifle")])
    ed.do("guns")
    ed.gun_selected = 0
    ed.set_gun("name", "Sidearm")
    assert ed.level.settings.start_items == [StartItem("gun", "Sidearm"), StartItem("item", "Pistol")]
    assert ed.level.settings.buy_items[0].gun == "Sidearm"
    ed.delete_gun()
    assert ed.level.settings.start_items == [StartItem("item", "Pistol")]      # (an item of the same name stays)
    assert [b.gun for b in ed.level.settings.buy_items] == ["Rifle"]


def test_an_atlas_click_sets_the_selected_entrys_icon(ed):
    ed.do("mapsettings")
    ed.add_buy_item()
    atlas = ed.atlas_rect()
    click(ed, (atlas.x + 40, atlas.y + 5))
    assert ed.level.settings.buy_items[0].tile == 1


def test_the_map_settings_button_is_lit_while_the_section_shows(tmp_path):
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(10, 10)
    screen = pygame.display.get_surface()

    def button_color():
        editor.mouse = (0, screen.get_height() - 1)                   # (not hovering it)
        editor.draw(screen)
        rect = next(r for r, _label, action in editor.buttons if action == "mapsettings")
        return tuple(screen.get_at((rect.x + 3, rect.centery)))[:3]

    assert button_color() == map_editor.BUTTON
    editor.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j, mod=0, unicode="j"))
    assert editor.settings_mode and button_color() == map_editor.BUTTON_ON
    editor.do("mapsettings")
    assert not editor.settings_mode and button_color() == map_editor.BUTTON


def test_each_perk_has_a_hud_icon_tile_in_the_map_settings():
    from mapfile import PERK_TILES, PERKS
    assert all(getattr(MapSettings(), f"{perk}_tile") == PERK_TILES[perk] for perk in PERKS)
    settings = MapSettings.from_dict({"juggernaut_tile": 3, "fast_hands_tile": -1, "double_tap_tile": "x"})
    assert (settings.juggernaut_tile, settings.fast_hands_tile, settings.double_tap_tile) == (3, -1, PERK_TILES["double_tap"])
