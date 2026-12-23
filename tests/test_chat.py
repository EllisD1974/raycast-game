"""The in-game chat: lines said to everyone (Y) or to a team (U), sent through the host, and drawn on the HUD (chat.py,
with session.py, hud.py and main.py)."""
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import hud
import net
from chat import CHAT_BURST, MAX_CHAT, SHOW_FOR, ChatInput, ChatLine, ChatLog, clean_chat, hearers
from constants import HEIGHT, WIDTH
from game import NO_TEAM, Game, Inputs
from mapfile import Level, MapSettings
from session import LOCAL_ID, ClientSession, HostSession, LocalSession
from test_session import DT, FIRST_CHARACTER, make_world, run


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    yield
    pygame.quit()


def chat_game(mode="ffa"):
    level = Level.blank(12, 12)
    level.settings = MapSettings(mode=mode)
    return Game(level, make_world(level), random.Random(1), character_tile=FIRST_CHARACTER)


@pytest.fixture
def hosting(request):
    """A host and two joiners in a game of `mode` (the test's parameter, free for all without one)."""
    mode = getattr(request, "param", "ffa")
    host = HostSession(chat_game(mode), net.Host("pw", port=0), name="Hosty")
    joiners = []
    for name in ("Ann", "Bob"):
        joiner = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER, name=name)
        run([host, *joiners, joiner], until=lambda: joiner.ready and joiner.me.name == name)
        joiners.append(joiner)
    yield host, joiners
    for s in (*joiners, host):
        s.close()


def texts(session):
    return [(line.name, line.text, line.team_only) for line in session.chat.lines]


# ------------------------------------------------------------------ who hears a line

def test_a_line_to_everyone_is_heard_by_everyone():
    teams = {0: 1, 1: 2, 2: 1}
    assert hearers(teams, 0, False, True) == {0, 1, 2}


def test_a_team_line_is_heard_by_the_senders_team_only():
    teams = {0: 1, 1: 2, 2: 1}
    assert hearers(teams, 0, True, True) == {0, 2}


def test_a_team_line_on_a_map_without_teams_is_heard_by_everyone():
    teams = {0: NO_TEAM, 1: NO_TEAM, 2: NO_TEAM}
    assert hearers(teams, 0, True, False) == {0, 1, 2}


def test_a_line_is_cleaned_before_it_is_said():
    assert clean_chat("  hi\x00 there\n ") == "hi there"
    assert clean_chat("x" * 500) == "x" * MAX_CHAT
    assert clean_chat(42) == "" and clean_chat(None) == ""


def test_a_line_off_the_network_that_is_not_one_is_dropped():
    assert ChatLine.from_dict({"from": 1, "team": 0, "text": "hi", "name": "A"}) == ChatLine(1, "A", "hi")
    assert ChatLine.from_dict({"from": 1, "team": 0, "text": "", "name": "A"}) is None
    assert ChatLine.from_dict({"from": "1", "team": 0, "text": "hi"}) is None
    assert ChatLine.from_dict({"from": True, "team": 0, "text": "hi"}) is None
    assert ChatLine.from_dict({"from": 2, "team": 0, "text": "hi"}).name == "Player 3"     # (no name: as shown)


def test_old_lines_leave_the_screen_but_show_again_while_typing():
    log = ChatLog()
    log.add(ChatLine(0, "A", "old"))
    log.update(SHOW_FOR + 1)
    log.add(ChatLine(0, "A", "new"))
    assert [line.text for line in log.shown()] == ["new"]
    assert [line.text for line in log.shown(everything=True)] == ["old", "new"]


def test_typing_keeps_printable_characters_and_stops_at_the_longest_line():
    typing = ChatInput()
    typing.type("a\tb\x08c")
    assert typing.text == "abc"
    typing.erase()
    assert typing.text == "ab"
    typing.type("z" * 500)
    assert len(typing.text) == MAX_CHAT


# ------------------------------------------------------------------ through the host

def test_playing_alone_a_line_is_shown_to_its_sender():
    session = LocalSession(chat_game(), name="Solo")
    session.say("hello")
    session.say("   ")                          # (nothing to say: nothing said)
    assert texts(session) == [("Solo", "hello", False)]


def test_a_joiners_line_to_everyone_reaches_everyone(hosting):
    host, (ann, bob) = hosting
    ann.say("hi all")
    run([host, ann, bob], until=lambda: texts(ann) and texts(bob) and texts(host))
    for session in (host, ann, bob):
        assert texts(session) == [("Ann", "hi all", False)]


def test_the_hosts_line_reaches_the_joiners(hosting):
    host, (ann, bob) = hosting
    host.say("welcome")
    assert texts(host) == [("Hosty", "welcome", False)]
    run([host, ann, bob], until=lambda: texts(ann) and texts(bob))
    assert texts(ann) == texts(bob) == [("Hosty", "welcome", False)]


@pytest.mark.parametrize("hosting", ["teams"], indirect=True)
def test_a_team_line_reaches_only_the_senders_team(hosting):
    host, (ann, bob) = hosting
    players = host.game.players
    assert players[LOCAL_ID].team == players[bob.id].team != players[ann.id].team     # (teams are filled evenly)
    bob.say("rush B", team_only=True)
    run([host, ann, bob], until=lambda: texts(bob) and texts(host))
    ann.say("marker")                           # (said after it: once Ann hears this, she would have heard it too)
    run([host, ann, bob], until=lambda: texts(ann) and len(texts(bob)) == len(texts(host)) == 2)
    assert texts(host) == texts(bob) == [("Bob", "rush B", True), ("Ann", "marker", False)]
    assert texts(ann) == [("Ann", "marker", False)]


def test_a_team_line_on_a_map_without_teams_reaches_everyone(hosting):
    host, (ann, bob) = hosting
    bob.say("gg", team_only=True)
    run([host, ann, bob], until=lambda: texts(ann) and texts(bob) and texts(host))
    for session in (host, ann, bob):
        assert texts(session) == [("Bob", "gg", False)]


def test_a_joiner_cannot_flood_the_chat(hosting):
    host, (ann, bob) = hosting
    for n in range(CHAT_BURST + 5):
        ann.client.send(net.HOST_ID, {"type": "chat", "text": f"spam {n}", "team_only": False})
    run([host, ann, bob], until=lambda: len(texts(bob)) >= CHAT_BURST)
    for _ in range(20):                         # (a few more frames: anything over the burst would be in by now)
        for s in (host, ann, bob):
            s.step(Inputs(), DT / 10)
    assert [text for _, text, _ in texts(bob)] == [f"spam {n}" for n in range(CHAT_BURST)]


def test_a_joiners_line_off_the_network_is_cleaned_by_the_host(hosting):
    host, (ann, bob) = hosting
    ann.client.send(net.HOST_ID, {"type": "chat", "text": "\x1b[31mred" + "!" * 300, "team_only": "yes"})
    run([host, ann, bob], until=lambda: texts(bob))
    name, text, team_only = texts(bob)[0]
    assert "\x1b" not in text and len(text) == MAX_CHAT and team_only is False


# ------------------------------------------------------------------ drawing it

def test_the_chat_draws_the_lines_and_the_line_being_typed():
    picture = pygame.Surface((WIDTH, HEIGHT))
    level = chat_game("teams").level
    lines = [ChatLine(1, "Ann", "hello there", 1), ChatLine(2, "Bob", "word " * 40, 2, True)]
    typing = ChatInput(team_only=True)
    typing.type("on my way")
    hud.draw_chat(picture, lines, typing, level)
    left = pygame.surfarray.array3d(picture)[:hud.CHAT_WIDTH + 8, :hud.CHAT_BOTTOM + 20]
    assert left.any()                           # (something was drawn at the left)
    assert not pygame.surfarray.array3d(picture)[hud.CHAT_WIDTH + 20:].any()    # (and nothing past its width)


def test_long_lines_are_wrapped_to_the_chats_width():
    font = hud.hud_font(16)
    rows = hud.wrap_text(font, "word " * 40 + "x" * 200, hud.CHAT_WIDTH)
    assert len(rows) > 2 and all(font.size(row)[0] <= hud.CHAT_WIDTH for row in rows)
    assert "".join(rows).replace(" ", "") == ("word" * 40 + "x" * 200)


def test_a_name_is_drawn_in_its_teams_color_on_a_map_with_teams():
    assert hud.chat_color(chat_game("teams").level, 1) == hud.TEAM_COLORS[1]
    assert hud.chat_color(chat_game("koth").level, 2) == hud.KOTH_TEXT[2]
    assert hud.chat_color(chat_game("ffa").level, 1) == hud.HIGHLIGHT
