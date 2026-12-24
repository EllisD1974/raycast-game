"""Sound effects: what the game plays, where, and how loud each ear hears it.

The game says what made a sound and where (Game.take_sounds()), the way it says which lights to flash. Each player's
machine works out how loud each one is in each ear from where they stand (placement(), no pygame) and plays it (Audio,
through pygame.mixer); a host passes the events on to its joiners.

The stock sounds, played unless a gun or an ammo type names another:

    shot        a gun fires                         impact      a bullet or swing strikes a wall
    swing       a melee weapon swings               hit         a bullet or swing strikes a player or an enemy
    explosion   ammo explodes                       reload      a gun starts reloading
    pickup      an item is picked up or bought      buy         something is bought from the buy menu
    hurt        a player takes damage               step, land  a footstep, and landing from a jump or a fall
                                                                (only with FOOTSTEPS on)

A sound fades out with distance, to nothing at its reach, is panned to the ear on its side, and is muffled when a
wall, a floor or a ceiling is between it and the listener. The sounds are the WAV files in assets/sounds/, by name
(make_sounds.py makes the stock ones). A sound can have variants, "<name>-2.wav", "<name>-3.wav"...: each time it is
played one of them is picked at random (footsteps that do not all sound the same). One with no file is not played.

A gun or ammo type can name any sound in the folder. A host sends joiners the files of the sounds its map names that
are not stock ones (sound_files()), so they need only the game, as with the textures.
"""
import io
import math
import os
import random
import re

SOUNDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "sounds")
SOUND_NAMES = ("shot", "swing", "impact", "hit", "explosion", "reload", "pickup", "buy", "hurt", "step", "land")
REACH = {"shot": 40.0, "swing": 12.0, "impact": 20.0, "hit": 20.0, "explosion": 60.0, "reload": 12.0,
         "pickup": 10.0, "buy": 10.0, "hurt": 15.0, "step": 10.0, "land": 14.0}  # cells at which each is silent
SPRINT_REACH = 18.0             # a sprinting player's footsteps carry further
MAX_REACH = 200.0
MUFFLED = 0.35                  # how loud a sound is with something solid between it and the listener
PAN = 0.7                       # how much quieter the far ear hears a sound straight to one side
NEAR = 1.5                      # cells: closer than this a sound is panned less (your own shots are in the middle)
CLEAR_STEP = 0.25               # cells between the points checked along the line from a sound to the listener
CHANNELS = 32                   # sounds playing at once, at most
MAX_SAME = 4                    # times one sound plays at once, at most (a fast gun does not take every channel)
SAME_FRAME = 2                  # times one sound starts in one frame, at most (the loudest: a shotgun's pellets)
FOOTSTEPS = False               # whether players make footsteps and land with a thud (off for now: True turns them on)
STRIDE = 1.5                    # cells walked between two footsteps
LAND_SPEED = 2.0                # cells per second falling, at least, for landing to be heard (a jump lands at 2.6)
TELEPORT = 2.0                  # cells moved in one step that are not walking (a respawn): no footstep
PREDICTED = ("shot", "swing", "step", "land")       # the stock kinds a joiner plays for itself (see ClientSession)
NAME = re.compile(r"[A-Za-z0-9_]{1,40}")            # a sound's name (its file is <name>.wav)
VARIANT = re.compile(r"([A-Za-z0-9_]{1,40})(?:-(\d{1,2}))?")
MAX_FILE = 4 * 1024 * 1024      # bytes of one sound file a joiner takes from a host, at most
MAX_FILES = 64


def fire_sound(gun):
    """(name, reach) of the sound a gun makes each time it fires (or swings)."""
    kind = "swing" if gun.melee else "shot"
    return gun.fire_sound or kind, REACH[kind]


def hit_sound(ammo, target):
    """(name, reach) of the sound where a bullet or swing of `ammo` (an AmmoType, or None) strikes: a player or an
    enemy, or a wall when `target` is None."""
    kind = "impact" if target is None else "hit"
    name = "" if ammo is None else (ammo.world_hit_sound if target is None else ammo.player_hit_sound)
    return name or kind, REACH[kind]


def steps_taken(stride, was, body, sprint=False):
    """Footsteps for one move of `body` (a Player), from `was` (x, y, on_ground, vz before it): returns the stride
    walked since the last footstep and [(name, reach)] of the sounds to play. On the ground every STRIDE cells is a
    footstep (heard further when sprinting, not at all crouched); coming down fast enough is a landing. With FOOTSTEPS
    off there are none."""
    x, y, grounded, vz = was
    if not FOOTSTEPS or not body.on_ground:
        return stride, []
    if not grounded:
        return 0.0, [("land", REACH["land"])] if vz <= -LAND_SPEED else []
    moved = math.hypot(body.x - x, body.y - y)
    if body.crouched or moved > TELEPORT:
        return stride, []
    stride += moved
    if stride < STRIDE:
        return stride, []
    return stride - STRIDE, [("step", SPRINT_REACH if sprint else REACH["step"])]


def placement(listener, angle, source, reach, world=None):
    """(left, right) volumes from 0 to 1 of a sound at `source` (x, y, z) heard at `listener` (x, y, z: the ear)
    facing `angle` (radians, 0 along +x, turning right toward +y), or None when it is out of reach. With `world`,
    something solid between them muffles it."""
    dx, dy, dz = source[0] - listener[0], source[1] - listener[1], source[2] - listener[2]
    distance = math.sqrt(dx * dx + dy * dy + dz * dz)
    if distance >= reach:
        return None
    loud = (1.0 - distance / reach) ** 2
    if world is not None and distance > CLEAR_STEP and not world.line_clear(listener, source, CLEAR_STEP):
        loud *= MUFFLED
    flat = math.hypot(dx, dy)
    side = 0.0
    if flat > 1e-6:                                     # how far to the right it is: 1 right, -1 left
        side = (dx * -math.sin(angle) + dy * math.cos(angle)) / flat * min(1.0, distance / NEAR)
    return loud * (1.0 - PAN * max(0.0, side)), loud * (1.0 - PAN * max(0.0, -side))


def loudest(events, listener, angle, world=None):
    """The events (name, x, y, z, reach) worth playing, as (name, left, right): those in reach, at most SAME_FRAME of
    each sound (the loudest of them)."""
    heard = {}
    for name, x, y, z, reach in events:
        volumes = placement(listener, angle, (x, y, z), reach, world)
        if volumes is not None and max(volumes) > 0.0:
            heard.setdefault(name, []).append(volumes)
    out = []
    for name, volumes in heard.items():
        volumes.sort(key=max, reverse=True)
        out += [(name, left, right) for left, right in volumes[:SAME_FRAME]]
    return out


def valid_event(event):
    """True if `event` (from a host) is a sound event: [name, x, y, z, reach]."""
    return (isinstance(event, list) and len(event) == 5 and isinstance(event[0], str) and bool(NAME.fullmatch(event[0]))
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in event[1:])
            and 0.0 < event[4] <= MAX_REACH)


def file_name(stem):
    """The sound a file (its name without .wav) is a variant of, or None if it is not a sound's file."""
    match = VARIANT.fullmatch(stem)
    return match.group(1) if match else None


def sound_names(folder=SOUNDS_PATH):
    """The names of the sounds in `folder` (one for all of a sound's variants), sorted."""
    try:
        files = os.listdir(folder)
    except OSError:
        return []
    return sorted({file_name(f[:-4]) for f in files if f.lower().endswith(".wav")} - {None})


def level_sounds(level):
    """The names of the sounds a map's guns, ammo types, throwables and enemy kinds name (stock ones included)."""
    names = set()
    for gun in level.guns:
        names |= {gun.fire_sound, gun.reload_sound}
    for ammo in level.ammo_types:
        names |= {ammo.world_hit_sound, ammo.player_hit_sound, ammo.explosion_sound}
    for thrown in level.throwables:
        names |= {thrown.throw_sound, thrown.bounce_sound, thrown.hit_sound, thrown.explosion_sound}
    names |= {enemy.death_sound for enemy in getattr(level, "enemies", ())}
    return names - {""}


def sound_files(names, folder=None):
    """{file name without .wav: its bytes} of every variant of the sounds `names` that are not stock ones: what a
    host sends its joiners. `folder` is SOUNDS_PATH unless given."""
    folder = folder or SOUNDS_PATH
    wanted = set(names) - set(SOUND_NAMES)
    out = {}
    try:
        files = sorted(os.listdir(folder))
    except OSError:
        return out
    for file in files:
        if file.lower().endswith(".wav") and file_name(file[:-4]) in wanted and len(out) < MAX_FILES:
            try:
                with open(os.path.join(folder, file), "rb") as f:
                    data = f.read(MAX_FILE + 1)
            except OSError:
                continue
            if len(data) <= MAX_FILE:
                out[file[:-4]] = data
    return out


class Audio:
    """Plays the sound events around a listener through pygame.mixer. Without a sound device it stays silent."""

    def __init__(self, folder=SOUNDS_PATH):
        import pygame
        self.pygame = pygame
        self.volume = 1.0                       # the master volume, 0 to 1
        self.effects = 1.0                      # the sound effects' volume, 0 to 1 (times the master)
        self.sounds = {}                        # name -> {file name: pygame Sound} of its variants
        self.playing = {}                       # name -> the Channels it was last started on
        self.rng = random.Random()
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.set_num_channels(CHANNELS)
        except pygame.error as e:
            print(f"No sound: {e}")
            self.mixer = None
            return
        self.mixer = pygame.mixer
        try:
            files = sorted(os.listdir(folder))
        except OSError:
            files = []
        for file in files:
            if file.lower().endswith(".wav") and file_name(file[:-4]):
                self.load(file[:-4], os.path.join(folder, file))

    def load(self, stem, source):
        """Load one sound file (a path, or a file object), a variant of the sound its name says."""
        try:
            self.sounds.setdefault(file_name(stem), {})[stem] = self.pygame.mixer.Sound(source)
        except self.pygame.error as e:
            print(f"Could not load the sound {stem}: {e}")

    def add_files(self, files):
        """Use sound files a host sent ({file name without .wav: bytes}, see sound_files()) in place of ours."""
        if self.mixer is None:
            return
        for stem, data in files.items():
            if file_name(stem) not in SOUND_NAMES and file_name(stem):
                self.load(stem, io.BytesIO(data))

    def preview(self, name):
        """Play sound `name` once at full volume in both ears (the map editor, as a sound is picked)."""
        variants = self.sounds.get(name)
        if self.mixer is not None and variants:
            channel = self.rng.choice(list(variants.values())).play()
            if channel is not None:
                channel.set_volume(1.0, 1.0)

    def set_volume(self, volume, effects):
        self.volume = max(0.0, min(1.0, volume))
        self.effects = max(0.0, min(1.0, effects))

    def play(self, events, body, world=None):
        """Play the sound events (name, x, y, z, reach) as heard by `body` (a Player: at its eye, facing its angle)."""
        gain = self.volume * self.effects
        if self.mixer is None or gain <= 0.0 or not events:
            return
        for name, left, right in loudest(events, (body.x, body.y, body.eye_z), body.angle, world):
            variants = self.sounds.get(name)
            if not variants:
                continue
            group = set(variants.values())
            channels = [c for c in self.playing.get(name, []) if c.get_busy() and c.get_sound() in group]
            if len(channels) >= MAX_SAME:
                continue
            channel = self.rng.choice(list(variants.values())).play()
            if channel is None:                 # (every channel is busy)
                continue
            channel.set_volume(left * gain, right * gain)
            self.playing[name] = channels + [channel]
