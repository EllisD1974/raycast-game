"""Chat commands: a chat line starting with / runs a command instead of being said, /give, the suggestions shown while
one is typed and Tab completing them (commands.py, with chat.py, session.py and hud.py)."""
import math
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import hud
import net
from chat import ChatInput, ChatLine
from commands import COMMANDS, SPEEDS, find_gun, is_command, run_command, suggestions
from constants import HEIGHT, WIDTH
from game import Game, Inputs
from mapfile import MAX_CARRY, MAX_MONEY, POWER_UPS, Gun, Level, MapSettings
from session import LOCAL_ID, ClientSession, HostSession, LocalSession
from test_session import FIRST_CHARACTER, make_world, run
from test_throwables import FRAG
from test_zombies import go_live, zombie_level
from world import World

GUNS = ("Pistol", "Rocket Launcher", "Knife")


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    yield
    pygame.quit()


def command_game():
    level = Level.blank(12, 12)
    level.settings = MapSettings(mode="ffa")
    level.guns = [Gun(name, shot="melee" if name == "Knife" else "single") for name in GUNS]
    return Game(level, make_world(level), random.Random(1), character_tile=FIRST_CHARACTER)


def alone():
    return LocalSession(command_game(), name="Solo")


def answers(session):
    return [line.text for line in session.chat.lines if line.system]


def guns_of(state):
    return [g.gun.name for g in state.inventory.guns]


# ------------------------------------------------------------------ running them

def test_a_line_starting_with_a_slash_is_a_command():
    assert is_command("/give money 5") and is_command("  /x")
    assert not is_command("hi /give") and not is_command("") and not is_command(None)


def test_give_hands_over_a_gun_by_name_in_any_case():
    session = alone()
    session.say("/give rocket launcher")
    assert "Rocket Launcher" in guns_of(session.me)
    assert answers(session) == ["Gave you the Rocket Launcher"]


def test_give_hands_over_a_melee_weapon_too():
    session = alone()
    session.say("/give Knife")
    assert "Knife" in guns_of(session.me)


def test_give_takes_the_only_gun_a_name_starts():
    game = command_game()
    assert find_gun(game.level, "rock").name == "Rocket Launcher"
    assert find_gun(game.level, "") is None


def test_give_money_and_score_add_the_amount():
    session = alone()
    money, score = session.me.stats.money, session.me.stats.score
    session.say("/give money 250")
    session.say("/give score 7.5")
    assert session.me.stats.money == money + 250 and session.me.stats.score == score + 7.5


def game_of(*names):
    """A command_game with a player called each of `names` (ids 0, 1, ...)."""
    game = command_game()
    for pid, name in enumerate(names):
        game.add_player(pid)
        game.players[pid].name = name
    return game


def test_give_goes_to_the_players_named_at_the_end():
    game = game_of("Solo", "Ann", "Big Bob")
    money = game.players[0].stats.money
    assert run_command(game, 0, "/give money 50 ann big bob") == [f"Ann has ${money + 50:g}",
                                                                  f"Big Bob has ${money + 50:g}"]
    assert game.players[0].stats.money == money
    assert run_command(game, 0, "/give Rocket Launcher Big") == "Gave Big Bob the Rocket Launcher"
    assert "Rocket Launcher" in guns_of(game.players[2]) and not guns_of(game.players[0])
    assert run_command(game, 0, "/give Knife Ann Solo Ann") == ["Gave Ann the Knife", "Gave you the Knife"]
    assert run_command(game, 0, "/give ammo Ann") == "Full ammo for every gun of Ann's"
    assert run_command(game, 0, "/give ammo 5 Ann") == "Nothing in Ann's hands takes ammo"


def test_a_player_without_a_name_is_given_to_as_shown():
    game = game_of("Solo", "")
    assert run_command(game, 0, "/give score 2 player 2") == "Player 2 has 2 pts"


def test_give_takes_how_many_of_a_throwable_before_the_players():
    game = game_of("Solo", "Ann")
    game.level.throwables = [FRAG]
    assert run_command(game, 0, "/give Frag 2 Ann") == "Ann has 2 Frag"
    assert run_command(game, 0, "/give frag Ann") == f"Ann has {FRAG.max_carry} Frag"
    assert run_command(game, 0, "/give frag 1") == "You have 1 Frag"


def test_a_number_of_a_throwable_is_given_past_the_most_the_map_lets_a_player_carry():
    game = game_of("Solo")
    game.level.throwables = [FRAG]
    assert run_command(game, 0, "/give frag 5") == "You have 5 Frag" and FRAG.max_carry < 5
    assert run_command(game, 0, "/give frag 2") == "You have 7 Frag"
    assert run_command(game, 0, "/give frag") == "You have 7 Frag (the most you can carry)"
    assert run_command(game, 0, "/give frag 1e30") == (f"You have {MAX_CARRY} Frag "
                                                       f"({MAX_CARRY} is the most anyone can carry)")


def test_give_suggests_the_players_after_what_is_given():
    level, names = command_game().level, ["Solo", "Ann", "Big Bob"]
    assert suggestions("/give Pistol ", level, names) == [(None, "/give Pistol [players]"),
        ("/give Pistol Solo ", "Solo"), ("/give Pistol Ann ", "Ann"), ("/give Pistol Big Bob ", "Big Bob")]
    assert suggestions("/give money 5 Ann b", level, names) == [(None, "/give money <amount> [players]"),
                                                                ("/give money 5 Ann Big Bob ", "Big Bob")]
    assert suggestions("/give money ", level, names) == [(None, "/give money <amount> [players]")]


def test_money_stays_between_none_and_the_most_a_player_may_have():
    session = alone()
    session.say("/give money 1e30")
    assert session.me.stats.money == MAX_MONEY
    session.say("/give money -1e30")
    assert session.me.stats.money == 0


@pytest.mark.parametrize("line, answer", [
    ("/give", "Usage: /give <gun | throwable | ammo | money | score | health> [amount] [players]"),
    ("/give ammo 0", "Usage: /give ammo [amount] [players]  (a number of rounds, 1 or more)"),
    ("/give health", "Usage: /give health <amount> [players]"),
    ("/give money", "Usage: /give money <amount> [players]"),
    ("/give money lots", "Usage: /give money <amount> [players]"),
    ("/give Pistol Nobody", "No player called Nobody"),
    ("/give score nan", "Usage: /give score <amount> [players]"),
    ("/give Bazooka", "This map has no gun or throwable called Bazooka"),
    ("/fly", "No command /fly (/help lists them)"),
    ("/speed fast", "Usage: /speed <times>  (1 is usual)"),
    ("/tp 3", "Usage: /tp <x> <y> [floor] | /tp forward <cells>"),
    ("/tp 3 4 0.5", "Usage: /tp <x> <y> [floor] | /tp forward <cells>"),
    ("/tp forward", "Usage: /tp forward <cells>"),
    ("/tp forward far", "Usage: /tp forward <cells>"),
    ("/tp forward 50", "That is off the map (it is 12 by 12)"),
    ("/tp 30 4", "That is off the map (it is 12 by 12)"),
    ("/tp 3 4 2", "This map's floors are 0 to 0"),
    ("/tp 0.5 0.5", "Something is in the way at x 0.5 y 0.5"),
    ("/round 3", "Rounds are only in zombies"),
    ("/spawn Walker", "Enemies are only in zombies"),
    ("/powerup nuke", "Power-ups are only in zombies"),
])
def test_a_command_that_cannot_be_run_says_why(line, answer):
    session = alone()
    guns, stats = guns_of(session.me), (session.me.stats.money, session.me.stats.score, session.me.stats.health)
    session.say(line)
    assert answers(session) == [answer]
    assert guns_of(session.me) == guns
    assert (session.me.stats.money, session.me.stats.score, session.me.stats.health) == stats


def test_give_health_heals_up_to_the_most_health():
    session = alone()
    stats = session.me.stats
    stats.health = 30
    session.say("/give health 25")
    assert stats.health == 55
    session.say("/give health 1e30")
    assert stats.health == stats.max_health
    assert answers(session)[-1] == f"You have {stats.max_health:g} health"


def test_taking_health_away_never_knocks_a_player_out():
    session = alone()
    session.say("/give health -1e30")
    assert session.me.stats.health == 1 and session.me.alive


def test_give_health_does_nothing_out_of_the_round():
    session = alone()
    session.me.alive, session.me.stats.health = False, 0.0
    session.say("/give health 50")
    assert session.me.stats.health == 0 and answers(session) == ["You are out of the round"]


def test_a_command_is_never_said_as_a_chat_line():
    session = alone()
    session.say("/give score 1")
    assert all(line.system for line in session.chat.lines)


# ------------------------------------------------------------------ hosting

@pytest.fixture
def hosting():
    host = HostSession(command_game(), net.Host("pw", port=0), name="Hosty")
    joiner = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER, name="Ann")
    run([host, joiner], until=lambda: joiner.ready)
    yield host, joiner
    joiner.close()
    host.close()


def test_the_hosts_command_is_answered_to_the_host_alone(hosting):
    host, joiner = hosting
    host.say("/give Pistol")
    joiner.say("marker")                        # (once the joiner has this, it would have had the answer too)
    run([host, joiner], until=lambda: joiner.chat.lines)
    assert "Pistol" in guns_of(host.me) and answers(host) == ["Gave you the Pistol"]
    assert [line.text for line in joiner.chat.lines] == ["marker"]


def test_a_joiner_cannot_use_commands_in_the_hosts_game(hosting):
    host, joiner = hosting
    joiner.say("/give money 1000")
    run([host, joiner], until=lambda: joiner.chat.lines)
    assert answers(joiner) == ["Only the host can use commands"]
    assert host.game.players[joiner.id].stats.money == host.level.settings.start_money
    assert not host.chat.lines                  # (nobody else is told of it)


def test_a_command_from_a_joiner_is_not_said_to_anyone(hosting):
    host, joiner = hosting
    joiner.client.send(net.HOST_ID, {"type": "chat", "text": "hi", "team_only": False})
    joiner.say("/give score 5")
    run([host, joiner], until=lambda: len(joiner.chat.lines) == 2)
    assert [line.text for line in host.chat.lines] == ["hi"]


# ------------------------------------------------------------------ suggestions and Tab

def labels(text):
    return [label for _, label in suggestions(text, command_game().level)]


def test_the_commands_are_suggested_while_their_name_is_typed():
    assert [c for c, _ in suggestions("/", None)] == ["/help ", "/give ", "/heal", "/god", "/speed ", "/pos", "/tp ",
                                                      "/round ", "/spawn ", "/powerup "]
    assert [c for c, _ in suggestions("/GI", None)] == ["/give "]
    assert [c for c, _ in suggestions("/he", None)] == ["/help ", "/heal"]
    assert suggestions("/x", None) == [] and suggestions("hello", None) == []


def test_give_suggests_money_score_and_every_gun():
    assert labels("/give ") == ["ammo [amount]", "money <amount>", "score <amount>", "health <amount>", *GUNS]
    assert labels("/give h") == ["health <amount>"]
    assert labels("/give r") == ["Rocket Launcher"]
    assert labels("/give Rocket L") == ["Rocket Launcher"]


def test_after_money_or_score_only_the_amount_is_hinted():
    assert suggestions("/give money ", None) == [(None, "/give money <amount> [players]")]


def test_tab_completes_the_only_option_and_then_what_comes_after_it():
    level = command_game().level
    typing = ChatInput()
    typing.type("/gi")

    def tab():
        typing.complete([c for c, _ in suggestions(typing.base, level) if c is not None])

    tab()
    assert typing.text == "/give "
    tab()                                       # (now the options after /give)
    assert typing.text == "/give ammo "
    tab()
    assert typing.text == "/give money "
    tab()
    assert typing.text == "/give score "
    tab()
    assert typing.text == "/give health "
    tab()
    assert typing.text == "/give Pistol"
    typing.erase()                              # typing again lists the options for what is there now
    assert typing.base == "/give Pisto" and typing.picked is None


def test_tab_wraps_round_the_options():
    typing = ChatInput()
    typing.type("/give ")
    options = ["/give a", "/give b"]
    for expected in ("/give a", "/give b", "/give a"):
        typing.complete(options)
        assert typing.text == expected
    typing.complete([])                         # (nothing to complete: left as it is)
    assert typing.text == "/give a"


def test_an_answer_off_the_network_is_a_system_line():
    line = ChatLine.from_dict(ChatLine.answer("Gave you the Pistol").to_dict())
    assert line.system and line.name == "" and line.text == "Gave you the Pistol"


def test_the_suggestions_are_drawn_under_the_line_being_typed():
    picture = pygame.Surface((WIDTH, HEIGHT))
    typing = ChatInput()
    typing.type("/give ")
    shown = [(f"/give gun{n}", f"gun{n}") for n in range(12)]
    typing.complete([c for c, _ in shown])
    hud.draw_chat(picture, [ChatLine.answer("Gave you the Pistol")], typing, None, shown)
    pixels = pygame.surfarray.array3d(picture)
    assert pixels[:, hud.CHAT_BOTTOM + 20:hud.CHAT_BOTTOM + 60].any()      # (the suggestions, under the line)
    assert not pixels[hud.CHAT_WIDTH + 20:].any()


# ------------------------------------------------------------------ the other commands

def test_help_names_every_command():
    session = alone()
    session.say("/help")
    assert answers(session) == [" ".join(f"/{name}" for name in COMMANDS), "/help <command> says what one does"]
    session.say("/")                            # (a slash on its own: the same)
    assert answers(session)[2:] == answers(session)[:2]


def test_help_with_a_command_says_how_it_is_typed_and_what_it_does():
    session = alone()
    session.say("/help /tp")
    session.say("/help fly")
    assert answers(session) == ["/tp <x> <y> [floor] | /tp forward <cells>",
                                "Move there (floors count from 0), or that far the way you face",
                                "No command /fly (/help lists them)"]


def test_help_suggests_the_commands():
    assert [c for c, _ in suggestions("/help s", None)] == ["/help speed", "/help spawn"]


def test_give_ammo_fills_every_gun_without_an_amount():
    session = alone()
    session.say("/give Pistol")
    pistol = session.me.inventory.current()
    pistol.mag, pistol.reserve = 0, 0
    session.say("/give ammo")
    assert pistol.mag == pistol.gun.capacity and pistol.reserve == pistol.gun.start_ammo
    assert answers(session)[-1] == "Full ammo for every gun"


def test_give_ammo_adds_spare_rounds_for_the_gun_in_hand():
    session = alone()
    session.say("/give Pistol")
    pistol = session.me.inventory.current()
    before = pistol.reserve
    session.say("/give ammo 40")
    assert pistol.reserve == before + 40 and answers(session)[-1] == f"{before + 40} spare rounds for your Pistol"


def test_give_ammo_needs_a_gun_that_takes_ammo():
    session = alone()
    session.say("/give ammo")
    session.say("/give Knife")
    session.say("/give ammo 5")
    assert answers(session)[::2] == ["You have no guns", "Nothing in your hands takes ammo"]


def test_heal_gives_full_health():
    session = alone()
    session.me.stats.health = 3
    session.say("/heal")
    assert session.me.stats.health == session.me.stats.max_health


def test_god_mode_keeps_off_damage_until_it_is_turned_off():
    session = alone()
    game, stats = session.game, session.me.stats
    session.say("/god")
    game.hurt(LOCAL_ID, 1000)
    assert stats.health == stats.max_health and session.me.alive
    session.say("/god")
    game.hurt(LOCAL_ID, 10)
    assert stats.health == stats.max_health - 10
    assert answers(session) == ["God mode on: nothing hurts you", "God mode off"]


def test_speed_makes_the_player_walk_that_many_times_as_fast():
    def walked(times):
        session = alone()
        session.me.body.angle = 0.0
        session.me.body.x, session.me.body.y = 2.5, 6.0
        if times != 1:
            session.say(f"/speed {times}")
        for _ in range(20):
            session.step(Inputs(forward=1), 1 / 60)
        return session.me.body.x - 2.5

    assert walked(2) == pytest.approx(2 * walked(1), rel=0.05)


def test_speed_is_kept_between_the_slowest_and_the_fastest():
    session = alone()
    session.say("/speed 100")
    assert session.me.speed == SPEEDS[1]
    session.say("/speed")
    assert answers(session)[-1] == f"You walk at {SPEEDS[1]:g}x (/speed <times> changes it)"


def test_pos_says_where_the_player_is_and_tp_moves_them_there():
    session = alone()
    body = session.me.body
    session.say("/tp 7.5 3.25")
    assert (body.x, body.y, body.span) == (7.5, 3.25, 0)
    assert answers(session) == ["Moved to x 7.5  y 3.25  floor 0"]
    body.angle = math.pi / 2
    session.say("/pos")
    assert answers(session)[-1] == "x 7.50  y 3.25  floor 0  facing 90 degrees"


def test_tp_forward_moves_the_player_that_far_the_way_they_face():
    session = alone()
    body = session.me.body
    session.say("/tp 3.5 5.5")
    body.angle = 0.0
    session.say("/tp forward 4")
    assert (body.x, body.y, body.span) == (7.5, 5.5, 0)
    assert answers(session)[-1] == "Moved to x 7.50  y 5.50  floor 0"
    body.angle = math.pi / 2                                        # facing +y
    session.say("/tp forward 2.5")
    assert body.x == pytest.approx(7.5) and body.y == pytest.approx(8.0)
    session.say("/tp forward -2.5")                                 # (backward)
    assert body.y == pytest.approx(5.5)
    session.say("/tp forward 30")
    assert answers(session)[-1] == "That is off the map (it is 12 by 12)" and body.y == pytest.approx(5.5)
    assert suggestions("/tp f", None) == [("/tp forward ", "/tp forward <cells>")]


# ------------------------------------------------------------------ zombies

def zombies_alone():
    level = zombie_level()
    game = Game(level, World(level, 32), random.Random(1), character_tile=FIRST_CHARACTER)
    session = LocalSession(game, name="Solo")
    session.me.body.angle = 0.0                 # (facing the room, east)
    return session


def test_round_starts_that_round_at_once():
    session = zombies_alone()
    session.say("/round 5")
    round_ = session.game.round
    assert round_.number == 5 and round_.phase == "live" and answers(session) == ["Round 5 started"]
    session.say("/round")
    assert answers(session)[-1] == "Round 5 (/round <number> starts another)"


def test_spawn_puts_enemies_in_front_of_the_player():
    session = zombies_alone()
    body = session.me.body
    session.say("/spawn 3 walk")
    enemies = list(session.game.round.enemies.values())
    assert len(enemies) == 3
    assert all(e.body.x == pytest.approx(body.x + 2.0) and e.body.y == pytest.approx(body.y) for e in enemies)
    assert answers(session) == ["Spawned 3 Walker (they wait for the round to start)"]


def test_spawn_without_a_count_brings_one_and_needs_a_known_kind():
    session = zombies_alone()
    session.say("/spawn Walker")
    session.say("/spawn Runner")
    assert len(session.game.round.enemies) == 1
    assert answers(session)[1] == "Usage: /spawn [count] <enemy>  (enemies here: Walker)"


def test_spawn_suggests_the_maps_enemies_after_a_count():
    level = zombie_level()
    assert suggestions("/spawn ", level) == [("/spawn Walker", "Walker")]
    assert suggestions("/spawn 4 w", level) == [("/spawn 4 Walker", "Walker")]
    assert suggestions("/spawn 4 x", level) == [(None, "/spawn [count] <enemy>")]


def test_powerup_works_as_if_picked_up():
    session = zombies_alone()
    session.say("/powerup Insta-Kill")
    assert "insta_kill" in session.game.round.powers and answers(session) == ["Power-up: Insta-kill"]
    session.say("/powerup max")
    assert answers(session)[-1] == "Power-up: Max ammo"


def test_powerup_suggests_every_power_up():
    assert [c for c, _ in suggestions("/powerup ", None)] == [f"/powerup {kind}" for kind in POWER_UPS]
    assert [c for c, _ in suggestions("/powerup n", None)] == ["/powerup nuke"]


def test_heal_gets_a_downed_player_up():
    session = zombies_alone()
    game = session.game
    game.add_player(1)                          # (someone else standing: the player goes down rather than out)
    go_live(game)
    game.hurt(LOCAL_ID, 1000)
    assert LOCAL_ID in game.round.downed
    session.say("/heal")
    assert LOCAL_ID not in game.round.downed and session.me.stats.health == session.me.stats.max_health
