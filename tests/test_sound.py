"""Sound effects: where the game makes them, how loud each ear hears them, footsteps, guns' and ammo types' own sounds,
a host passing them (and their files) on, a joiner hearing its own shots and steps at once, the volume settings, and
make_sounds.py's synthesizer."""
import json
import math
import os
import random
import shutil
import sys
import wave

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest
from test_menu import SIZE, mouse
from test_session import DT, FIRST_CHARACTER, join, make_world, new_game, run

import make_sounds
import net
import sound
from game import Inputs
from inventory import GunState, Inventory
from mapfile import AmmoType, Gun, Level, level_text, parse_level
from menu import GameSettings, Menu
from physics import Player
from session import ClientSession, HostSession, LocalSession, ShotGuess, decoded_sounds
from sound import (
    LAND_SPEED,
    MAX_SAME,
    MUFFLED,
    REACH,
    SAME_FRAME,
    SOUND_NAMES,
    SPRINT_REACH,
    STRIDE,
    Audio,
    fire_sound,
    hit_sound,
    level_sounds,
    loudest,
    placement,
    sound_files,
    sound_names,
    steps_taken,
    valid_event,
)

EAR = (5.0, 5.0, 1.0)
STOCK_FOLDER = sound.SOUNDS_PATH


class Walled:
    """A world where everything is behind a wall."""
    def line_clear(self, a, b, step=0.1):
        return False


def names(sounds):
    return [s[0] for s in sounds]


# ------------------------------------------------------------------ how loud, and in which ear

def test_a_sound_fades_with_distance_to_nothing_at_its_reach():
    near = placement(EAR, 0.0, (6.0, 5.0, 1.0), 20.0)
    far = placement(EAR, 0.0, (15.0, 5.0, 1.0), 20.0)
    assert near[0] > far[0] > 0.0
    assert placement(EAR, 0.0, (25.0, 5.0, 1.0), 20.0) is None
    assert placement(EAR, 0.0, EAR, 20.0) == (1.0, 1.0)                 # right at the ear: full in both


def test_a_sound_to_one_side_is_louder_in_that_ear():
    # Facing +x (angle 0), +y is to the right.
    left, right = placement(EAR, 0.0, (5.0, 10.0, 1.0), 20.0)
    assert right > left > 0.0                                           # (the far ear still hears some)
    left, right = placement(EAR, 0.0, (5.0, 0.0, 1.0), 20.0)
    assert left > right
    left, right = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0)
    assert left == pytest.approx(right)                                 # straight ahead: the middle
    left, right = placement(EAR, math.pi / 2, (10.0, 5.0, 1.0), 20.0)
    assert left > right                                                 # facing +y, +x is to the left


def test_a_sound_close_by_is_hardly_panned():
    left, right = placement(EAR, 0.0, (5.0, 5.3, 1.0), 20.0)
    assert right >= left > 0.8 * right


def test_a_wall_between_muffles_a_sound():
    clear = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0)
    walled = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0, Walled())
    assert walled[0] == pytest.approx(clear[0] * MUFFLED)


def test_only_the_loudest_of_one_sound_in_a_frame_are_played():
    pellets = [("impact", 6.0 + i, 5.0, 1.0, 20.0) for i in range(8)] + [("shot", 5.0, 5.0, 1.0, 40.0)]
    heard = loudest(pellets, EAR, 0.0)
    impacts = [h for h in heard if h[0] == "impact"]
    assert len(impacts) == SAME_FRAME and names(heard).count("shot") == 1
    assert impacts[0][1] == pytest.approx(placement(EAR, 0.0, (6.0, 5.0, 1.0), 20.0)[0])     # the nearest
    assert loudest([("shot", 100.0, 5.0, 1.0, 40.0)], EAR, 0.0) == []      # out of reach: not played at all
    assert loudest([("shot", 30.0, 5.0, 1.0, 40.0)], EAR, 0.0)             # each event carries its own reach
    assert loudest([("shot", 30.0, 5.0, 1.0, 20.0)], EAR, 0.0) == []


def test_sound_events_from_a_host_are_checked():
    assert valid_event(["shot", 1.0, 2, 3.5, 40.0]) and valid_event(["my_zap", 1.0, 2.0, 3.0, 1])
    for bad in (["shot", 1.0, 2.0, 3.0], [3, 1.0, 2.0, 3.0, 9.0], ["shot", "1", 2.0, 3.0, 9.0],
                ["shot", True, 2.0, 3.0, 9.0], ["shot", math.nan, 2.0, 3.0, 9.0], ["shot", 1.0, 2.0, 3.0, 0.0],
                ["shot", 1.0, 2.0, 3.0, 1e6], ["../shot", 1.0, 2.0, 3.0, 9.0], ("shot", 1.0, 2.0, 3.0, 9.0), "shot"):
        assert not valid_event(bad)


# ------------------------------------------------------------------ footsteps

@pytest.fixture
def footsteps(monkeypatch):
    monkeypatch.setattr(sound, "FOOTSTEPS", True)


def test_there_are_no_footsteps_or_landings_while_they_are_off(monkeypatch):
    monkeypatch.setattr(sound, "FOOTSTEPS", False)
    body = walker()
    assert walk(body, STRIDE - 0.01, 0.25) == (STRIDE - 0.01, [])
    assert steps_taken(1.0, (5.0, 5.0, False, -LAND_SPEED - 0.5), body)[1] == []


def walker(x=5.0, y=5.0):
    body = Player(x, y, 0.0)
    body.on_ground = True
    return body


def walk(body, stride, cells, sprint=False):
    was = (body.x, body.y, body.on_ground, body.vz)
    body.x += cells
    return steps_taken(stride, was, body, sprint)


def test_a_footstep_every_stride_walked_on_the_ground(footsteps):
    body, stride, heard = walker(), 0.0, []
    for _ in range(30):
        stride, steps = walk(body, stride, 0.25)
        heard += steps
    assert heard == [("step", REACH["step"])] * int(30 * 0.25 / STRIDE)
    _, steps = walk(body, STRIDE - 0.01, 0.25, sprint=True)
    assert steps == [("step", SPRINT_REACH)]                            # sprinting is heard further


def test_no_footsteps_crouched_in_the_air_or_when_moved_far_at_once(footsteps):
    body = walker()
    body.crouched = True
    assert walk(body, STRIDE - 0.01, 0.25)[1] == []
    body.crouched, body.on_ground = False, False
    assert walk(body, STRIDE - 0.01, 0.25)[1] == []
    body.on_ground = True
    assert walk(body, STRIDE - 0.01, 5.0)[1] == []                       # (a respawn, not a step)


def test_landing_is_heard_after_a_jump_or_a_fall_not_a_step_down(footsteps):
    body = walker()
    assert steps_taken(1.0, (5.0, 5.0, False, -LAND_SPEED - 0.5), body) == (0.0, [("land", REACH["land"])])
    assert steps_taken(1.0, (5.0, 5.0, False, -0.5), body) == (0.0, [])


# ------------------------------------------------------------------ what makes a sound

def armed(game, gun, pid=0):
    state = game.players[pid]
    state.inventory.give_gun(gun)
    return state


def test_firing_reloading_and_hitting_a_wall_make_sounds():
    pistol = Gun("Pistol", mag_size=2, start_ammo=10, fire_rate=20, reload_time=0.5)
    game = new_game(guns=[pistol])
    session = LocalSession(game)
    armed(game, pistol)
    session.step(Inputs(fire=True), DT)
    heard = names(session.take_sounds())
    assert heard.count("shot") == 1 and "reload" not in heard
    assert session.take_sounds() == []                                  # (taken: not heard twice)
    for _ in range(5):                                                  # (let go of the trigger, past the cooldown)
        session.step(Inputs(), DT)
    session.step(Inputs(fire=True), DT)                                 # the last round: it reloads by itself
    assert names(session.take_sounds()).count("reload") == 1
    for _ in range(120):                                                # the bullets fly into the walls
        session.step(Inputs(), DT)
    heard = names(session.take_sounds())
    assert "impact" in heard and "reload" not in heard                  # (a reload is heard once, as it starts)


def test_a_swing_explosion_and_damage_make_sounds():
    knife = Gun("Knife", shot="melee", fire_rate=2)
    game = new_game(guns=[knife])
    session = LocalSession(game)
    armed(game, knife)
    session.step(Inputs(fire=True), DT)
    assert "swing" in names(session.take_sounds())
    game.hurt(0, 10)
    session.step(Inputs(), DT)
    assert "hurt" in names(session.take_sounds())
    rocket = Gun("Rocket", ammo="Boom", mag_size=1, start_ammo=1)
    game.level.ammo_types = [AmmoType("Boom", explodes=True, blast_radius=2.0, blast_damage=1.0)]
    game.level.guns.append(rocket)
    armed(game, rocket)
    game.players[0].inventory.equip(1)
    session.step(Inputs(fire=True), DT)
    for _ in range(120):
        session.step(Inputs(), DT)
    assert "explosion" in names(session.take_sounds())


def test_sounds_are_made_where_they_happen_and_say_who_made_them():
    pistol = Gun("Pistol")
    game = new_game(guns=[pistol])
    LocalSession(game)
    body = armed(game, pistol).body
    game.tick({0: Inputs(fire=True)}, DT)
    shot = next(s for s in game.take_sounds() if s[0] == "shot")
    assert shot[0] == "shot" and shot[1:] == pytest.approx((body.x, body.y, body.eye_z, REACH["shot"], 0, True))


def test_walking_makes_footsteps(footsteps):
    game = new_game()
    session = LocalSession(game)
    for _ in range(120):
        session.step(Inputs(forward=1), DT)
    steps = [s for s in session.take_sounds() if s[0] == "step"]
    assert len(steps) >= 2 and all(len(s) == 5 for s in steps)


# ------------------------------------------------------------------ guns' and ammo types' own sounds

def test_a_gun_and_its_ammo_can_name_their_own_sounds():
    plain = Gun("Pistol")
    assert fire_sound(plain) == ("shot", REACH["shot"])
    assert fire_sound(Gun("Knife", shot="melee")) == ("swing", REACH["swing"])
    assert fire_sound(Gun("Zapper", fire_sound="zap")) == ("zap", REACH["shot"])     # (as far as any shot)
    ammo = AmmoType("Goo", world_hit_sound="splat", player_hit_sound="squelch")
    assert hit_sound(ammo, None) == ("splat", REACH["impact"]) and hit_sound(ammo, 3) == ("squelch", REACH["hit"])
    assert hit_sound(AmmoType(), None) == ("impact", REACH["impact"]) and hit_sound(None, 3) == ("hit", REACH["hit"])


def test_the_game_plays_a_guns_and_its_ammos_sounds():
    zapper = Gun("Zapper", ammo="Goo", fire_sound="zap", reload_sound="whirr", mag_size=1, start_ammo=5, raycast=True)
    game = new_game(guns=[zapper])
    game.level.ammo_types = [AmmoType("Goo", world_hit_sound="splat", explodes=True, explosion_sound="kaboom",
                                      blast_damage=0.0)]
    session = LocalSession(game)
    armed(game, zapper)
    session.step(Inputs(fire=True), DT)
    heard = names(session.take_sounds())
    assert {"zap", "whirr", "splat", "kaboom"} <= set(heard) and not {"shot", "reload", "impact"} & set(heard)


def test_sound_names_are_kept_in_the_map_and_anything_else_dropped():
    level = Level.blank(6, 6)
    level.guns = [Gun("Zapper", fire_sound="zap", reload_sound="whirr")]
    level.ammo_types = [AmmoType("Goo", world_hit_sound="splat", player_hit_sound="squelch", explosion_sound="kaboom")]
    again = parse_level(json.loads(level_text(level)), "test")
    assert (again.guns[0].fire_sound, again.guns[0].reload_sound) == ("zap", "whirr")
    goo = again.ammo_types[0]
    assert (goo.world_hit_sound, goo.player_hit_sound, goo.explosion_sound) == ("splat", "squelch", "kaboom")
    assert level_sounds(again) == {"zap", "whirr", "splat", "squelch", "kaboom"}
    data = json.loads(level_text(level))
    data["guns"][0]["fire_sound"] = "../../secret"
    data["guns"][0]["reload_sound"] = 7
    bad = parse_level(data, "test").guns[0]
    assert (bad.fire_sound, bad.reload_sound) == ("", "")


@pytest.fixture
def sounds_folder(tmp_path, monkeypatch):
    """A sounds folder with the stock shot, and a custom zap with a variant."""
    for stem in ("shot", "zap", "zap-2"):
        shutil.copy(os.path.join(STOCK_FOLDER, "shot.wav"), tmp_path / f"{stem}.wav")
    (tmp_path / "zap.json").write_text("{}")
    monkeypatch.setattr(sound, "SOUNDS_PATH", str(tmp_path))
    return tmp_path


def test_the_sounds_in_the_folder_are_listed_once_each(sounds_folder):
    assert sound_names(str(sounds_folder)) == ["shot", "zap"]


def test_only_the_files_of_a_maps_own_sounds_are_sent(sounds_folder):
    files = sound_files({"zap", "shot", "missing"})
    assert sorted(files) == ["zap", "zap-2"]                            # (every joiner has the stock ones)
    assert files["zap"] == (sounds_folder / "zap.wav").read_bytes()


def test_a_joiner_is_sent_the_files_of_the_maps_own_sounds(sounds_folder):
    game = new_game(guns=[Gun("Zapper", fire_sound="zap")])
    host = HostSession(game, net.Host("pw", port=0))
    try:
        client = join(host)
        files = client.take_sound_files()
        assert sorted(files) == ["zap", "zap-2"] and files["zap"] == (sounds_folder / "zap.wav").read_bytes()
        assert client.take_sound_files() == {}                           # (taken)
    finally:
        host.close()


def test_sound_files_from_a_host_are_checked():
    good = "UklGRg=="                                                   # (base64 of b"RIFF")
    files = decoded_sounds({"zap": good, "zap-2": good, "../evil": good, "bad": "not base64!", 5: good, "x": 5})
    assert files == {"zap": b"RIFF", "zap-2": b"RIFF"}
    assert decoded_sounds("zap") == {} and decoded_sounds(None) == {}


# ------------------------------------------------------------------ a host passing sounds on, and a joiner's own

@pytest.fixture
def host_session():
    session = HostSession(new_game(), net.Host("pw", port=0))
    yield session
    session.close()


def test_a_joiner_hears_what_happens_on_the_host():
    pistol = Gun("Pistol", fire_rate=20)
    game = new_game(guns=[pistol])
    host = HostSession(game, net.Host("pw", port=0))
    try:
        client = join(host)
        armed(game, pistol)
        heard = []
        run([host, client], until=lambda: (heard.extend(client.take_sounds()) or "shot" in names(heard)),
            inputs={host: Inputs(fire=True)})
        assert "shot" in names(host.take_sounds())                      # the host hears its own shot too
        assert all(valid_event(list(s)) for s in heard)
    finally:
        host.close()


def test_the_host_does_not_send_a_joiner_the_shots_and_steps_it_plays_for_itself(host_session):
    client = join(host_session)
    game = host_session.game
    client.take_sounds()
    game.sound("step", (2.0, 2.0, 0.0), 10.0, owner=client.id, predicted=True)     # theirs: they heard it already
    game.sound("reload", (2.0, 2.0, 1.0), 12.0, owner=client.id)                    # theirs, but not played by them
    game.sound("shot", (3.0, 3.0, 1.0), 40.0, owner=0, predicted=True)              # the host's
    heard = []
    run([host_session, client], until=lambda: heard.extend(client.take_sounds()) or "shot" in names(heard))
    assert "reload" in names(heard) and "step" not in names(heard)


def test_a_joiner_hears_its_own_shot_before_the_host_answers():
    pistol = Gun("Pistol", mag_size=10, start_ammo=30, fire_rate=10)
    game = new_game(guns=[pistol])
    host = HostSession(game, net.Host("pw", port=0))
    try:
        client = join(host)
        armed(game, pistol, client.id)
        run([host, client], until=lambda: client.me.inventory.current() is not None)
        client.take_sounds()
        client.step(Inputs(fire=True), DT)                              # (the host has not even seen it yet)
        assert names(client.take_sounds()) == ["shot"]
        heard = []
        run([host, client], until=lambda: client.me.inventory.current().mag < 10)
        for _ in range(10):                                             # (the host's events for that step arrive)
            run([host, client], until=lambda: heard.extend(client.take_sounds()) or True)
        assert "shot" not in names(heard)                               # not heard twice
    finally:
        host.close()


def test_a_joiner_hears_its_own_footsteps_as_it_walks(host_session, footsteps):
    client = join(host_session)
    client.take_sounds()
    for _ in range(60):
        client.step(Inputs(forward=1), DT)                              # (without the host: heard at once)
    assert "step" in names(client.take_sounds())


def inventory_with(gun, mag, reload_left=0.0):
    inventory = Inventory()
    inventory.guns = [GunState(gun, mag=mag, reload_left=reload_left, inventory=inventory)]
    inventory.equipped = 0
    return inventory


def test_shot_guesses_follow_the_trigger_the_fire_rate_and_the_rounds_left():
    pistol, rifle = Gun("Pistol", mode="semi", fire_rate=4), Gun("Rifle", mode="auto", fire_rate=10, mag_size=3)
    guess = ShotGuess()
    inventory = inventory_with(pistol, 5)
    assert guess.step(1, Inputs(fire=True), DT, inventory) is pistol
    assert guess.step(2, Inputs(fire=True), DT, inventory) is None     # semi: once a pull
    assert guess.step(3, Inputs(), DT, inventory) is None
    assert guess.step(4, Inputs(fire=True), DT, inventory) is None     # pulled again, but too soon (4 a second)
    guess = ShotGuess()
    inventory = inventory_with(rifle, 2)
    fired = [guess.step(seq, Inputs(fire=True), 0.1, inventory) for seq in range(1, 6)]
    assert fired == [rifle, rifle, None, None, None]                    # the 2 rounds the host said it has
    assert guess.step(6, Inputs(fire=True), 0.1, inventory, acked=5) is rifle   # (the host caught up: 2 left again)
    assert ShotGuess().step(1, Inputs(fire=True), DT, inventory_with(rifle, 2, reload_left=1.0)) is None
    assert ShotGuess().step(1, Inputs(fire=True, reload=True), DT, inventory) is None
    assert ShotGuess().step(1, Inputs(fire=True), DT, None) is None     # (out of the round)
    knife = Gun("Knife", shot="melee", fire_rate=2)
    assert ShotGuess().step(1, Inputs(fire=True), DT, inventory_with(knife, 0)) is knife     # never runs out


def test_a_joiner_ignores_bad_sound_events():
    client = ClientSession(None, make_world, FIRST_CHARACTER)
    client.apply_events({"sounds": [["shot", 1.0, 2.0, 3.0, 40.0], ["shot", "x"], 5, ["hit", 1, 2, math.inf, 9]]})
    assert client.take_sounds() == [("shot", 1.0, 2.0, 3.0, 40.0)]
    client.apply_events({"sounds": "shot"})
    assert client.take_sounds() == []


# ------------------------------------------------------------------ playing them

class FakeChannel:
    def __init__(self, sound):
        self.sound, self.volume = sound, None

    def get_busy(self):
        return True

    def get_sound(self):
        return self.sound

    def set_volume(self, left, right):
        self.volume = (left, right)


class FakeSound:
    def __init__(self):
        self.channels = []

    def play(self):
        self.channels.append(FakeChannel(self))
        return self.channels[-1]


def fake_audio():
    audio = Audio.__new__(Audio)
    audio.volume = audio.effects = 1.0
    audio.mixer, audio.playing, audio.rng = object(), {}, random.Random(1)
    audio.sounds = {name: {name: FakeSound()} for name in SOUND_NAMES}
    return audio


def test_audio_plays_each_sound_at_its_volume_and_caps_how_many_play_at_once():
    audio = fake_audio()
    audio.set_volume(0.5, 0.5)
    listener = Player(5.0, 5.0, 0.0)
    audio.play([("shot", 5.0, 10.0, listener.eye_z, 40.0)], listener)
    channel = audio.sounds["shot"]["shot"].channels[0]
    expected = placement((5.0, 5.0, listener.eye_z), 0.0, (5.0, 10.0, listener.eye_z), 40.0)
    assert channel.volume == pytest.approx((expected[0] * 0.25, expected[1] * 0.25))
    for _ in range(MAX_SAME * 2):
        audio.play([("shot", 5.0, 6.0, 1.0, 40.0)], listener)
    assert len(audio.sounds["shot"]["shot"].channels) == MAX_SAME      # (the others were still playing)
    audio.set_volume(0.0, 1.0)
    audio.play([("hit", 5.0, 6.0, 1.0, 20.0)], listener)
    assert audio.sounds["hit"]["hit"].channels == []                    # muted


def test_audio_picks_one_of_a_sounds_variants_each_time():
    audio = fake_audio()
    audio.sounds["step"] = {f"step-{n}": FakeSound() for n in range(1, 5)}
    for _ in range(40):
        audio.playing = {}
        audio.play([("step", 5.0, 5.0, 0.0, 10.0)], Player(5.0, 5.0, 0.0))
    assert all(variant.channels for variant in audio.sounds["step"].values())


def test_audio_without_a_sound_device_or_files_is_silent():
    audio = fake_audio()
    audio.mixer = None
    audio.play([("shot", 5.0, 5.0, 1.0, 40.0)], Player(5.0, 5.0, 0.0))
    audio.preview("shot")
    audio.add_files({"zap": b"RIFF"})
    assert audio.sounds["shot"]["shot"].channels == [] and "zap" not in audio.sounds
    audio = fake_audio()
    del audio.sounds["shot"]
    audio.play([("shot", 5.0, 5.0, 1.0, 40.0)], Player(5.0, 5.0, 0.0))     # (no file for it: nothing, no error)


@pytest.fixture
def display():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


def test_real_audio_loads_variants_and_files_from_a_host_but_never_over_stock_sounds(display, sounds_folder):
    audio = Audio(str(sounds_folder))
    if audio.mixer is None:
        pytest.skip("no sound device")
    assert sorted(audio.sounds) == ["shot", "zap"] and sorted(audio.sounds["zap"]) == ["zap", "zap-2"]
    wav = (sounds_folder / "zap.wav").read_bytes()
    shot = audio.sounds["shot"]["shot"]
    audio.add_files({"boom": wav, "shot": wav})
    assert "boom" in audio.sounds and audio.sounds["shot"]["shot"] is shot


# ------------------------------------------------------------------ the volume settings

def test_the_volume_sliders_set_the_volumes(display):
    settings = GameSettings()
    menu = Menu(settings)
    menu.show()
    menu.go("settings")
    slider = next(i for i in menu.items(SIZE) if i.action == "slider:volume").rect
    start, end = menu.track(slider)
    mouse(menu, pygame.MOUSEBUTTONDOWN, (start, slider.centery))
    assert settings.volume == 0.0 and settings.effects_volume == 1.0 and settings.sensitivity == 1.0
    mouse(menu, pygame.MOUSEMOTION, ((start + end) // 2, slider.centery))
    assert mouse(menu, pygame.MOUSEBUTTONUP, ((start + end) // 2, slider.centery)) == "settings"
    assert settings.volume == pytest.approx(0.5, abs=0.05)
    assert any(i.label == f"Volume {round(settings.volume * 100)}%" for i in menu.items(SIZE))


def test_volumes_are_kept_and_held_to_the_range(tmp_path):
    path = str(tmp_path / "game.json")
    GameSettings(volume=0.3, effects_volume=0.6).save(path)
    loaded = GameSettings.load(path)
    assert (loaded.volume, loaded.effects_volume) == (0.3, 0.6)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"volume": 7, "effects_volume": -1}, f)
    loaded = GameSettings.load(path)
    assert (loaded.volume, loaded.effects_volume) == (1.0, 0.0)


# ------------------------------------------------------------------ make_sounds.py

def test_the_synthesizer_makes_the_same_sound_from_the_same_seed():
    settings = make_sounds.settings_of(make_sounds.STOCK["shot"])
    a = make_sounds.synthesize(settings, random.Random(1))
    b = make_sounds.synthesize(settings, random.Random(1))
    assert a == b and 0.05 < len(a) / make_sounds.RATE < 1.0
    assert max(abs(v) for v in a) > 0.1 and all(-1.0 <= v <= 1.0 for v in a)


@pytest.mark.parametrize("wave_type", [0, 1, 2, 3])
def test_every_wave_shape_makes_a_sound(wave_type):
    samples = make_sounds.synthesize(make_sounds.settings_of({"wave_type": wave_type, "p_env_sustain": 0.1,
                                                              "p_env_decay": 0.1}), random.Random(0))
    assert len(samples) > 100 and max(abs(v) for v in samples) > 0.05


def test_jsfxr_settings_are_read_and_anything_else_ignored():
    settings = make_sounds.settings_of({"oldParams": True, "wave_type": 3, "p_base_freq": 0.7, "sample_size": 8,
                                        "p_env_decay": "loud", "wave_type_extra": 1})
    assert settings["wave_type"] == 3 and settings["p_base_freq"] == 0.7
    assert settings["p_env_decay"] == make_sounds.DEFAULTS["p_env_decay"]
    assert make_sounds.settings_of({"wave_type": 9})["wave_type"] == make_sounds.SQUARE


def test_make_sounds_writes_the_stock_settings_and_renders_only_what_changed(tmp_path):
    make_sounds.main(str(tmp_path))
    for name in SOUND_NAMES:
        assert (tmp_path / f"{name}.json").exists()
        with wave.open(str(tmp_path / f"{name}.wav")) as f:
            assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (1, 2, make_sounds.RATE)
    made_elsewhere = tmp_path / "shot.wav"
    made_elsewhere.write_bytes(b"not rendered here")
    os.utime(made_elsewhere, (os.path.getmtime(tmp_path / "shot.json") + 10,) * 2)
    make_sounds.main(str(tmp_path))
    assert made_elsewhere.read_bytes() == b"not rendered here"        # newer than its settings: left alone
    make_sounds.main(str(tmp_path), force=True)
    assert made_elsewhere.read_bytes() != b"not rendered here"


def test_footsteps_are_rendered_as_variants_that_differ(tmp_path):
    make_sounds.main(str(tmp_path))
    steps = sorted(f for f in os.listdir(tmp_path) if f.startswith("step") and f.endswith(".wav"))
    assert steps == ["step-2.wav", "step-3.wav", "step-4.wav", "step.wav"]
    assert len({(tmp_path / f).read_bytes() for f in steps}) == 4
    assert sound_names(str(tmp_path)).count("step") == 1
