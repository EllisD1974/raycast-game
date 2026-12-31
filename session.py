"""One game seen from one keyboard: playing alone, hosting others, or joining a host.

No pygame. The three sessions look the same to main.py:

    events = session.step(inputs, dt)   # this player's Inputs for the frame -> what happened to them
    session.me                          # their PlayerState (body, stats, inventory) to draw and show
    session.sprites()                   # what the renderer draws around them (items, bullets, others)
    session.clouds()                    # the smoke and fire in the world (throwables.Cloud), for the smoke veil
    session.ended                       # None, or why the game is over for them (host left, kicked...)
    session.round_view()                # the round as they are shown it (bomb.RoundView, koth.HillView), else None
    session.logic_view()                # the map's triggers as they are shown them (logic.LogicView: doors, counters)
    session.watchable()                 # [(id, body, name)] of the players the map's death camera lets us watch when out
    session.watch(pid)                  # who we watch now (None: nobody), so a host knows whose HUD to send us
    session.watched(pid)                # their PlayerState for the HUD (stats, inventory), or None if not known yet
    session.take_sounds()               # the sounds to play since the last call, (name, x, y, z, reach) (see sound.py)
    session.take_sound_files()          # sound files the host sent since the last call ({name: bytes}, see sound.py)
    session.say(text, team_only)        # say a line in the chat (to everyone, or to our team), see chat.py; a line
                                        # starting with / is run as a command instead (see commands.py)
    session.chat                        # the ChatLog of the lines we have been shown

The host runs the real Game. Joiners send their steps and get back snapshots of it, which they draw;
a joiner predicts its own movement and smooths everyone else's (see ClientSession).

Snapshots and steps may be lost on the way (they go unreliably, see net.py): each snapshot holds the whole
state, and each packet of steps repeats the last few. What happens only once (effects, shots, pickups,
damage) goes in a reliable "events" message instead. Snapshots carry the map's number so one left over
from before a reload is not drawn on the new map.
"""
import base64
import json
import math
import time
from collections import deque
from contextlib import contextmanager

import net
from commands import is_command, run_command
from chat import CHAT_BURST, CHAT_RATE, ChatLine, ChatLog, clean_chat, hearers
from bomb import BOMB_TILE, RoundView, bomb_sprite
from entities import Entities, PlayerStats
from gungame import GunGameView
from koth import HillView, hill_sprite
from lobby import LobbyRound, LobbyView
from respawn import RespawnView
from sound import MAX_FILE, MAX_FILES, VARIANT, fire_sound, level_sounds, sound_files, steps_taken
from sound import valid_event as valid_sound
from logic import LogicView
from zombies import (ZombieView, apply_boards, apply_doors, apply_removed, drop_sprites, enemy_arrays, enemy_sprites,
                     interact_sprites)
from character import Strides
from constants import CROUCH_HEIGHT, PLAYER_HEIGHT
from game import (MAX_STEP_DT, NO_TEAM, Events, Inputs, PlayerState, character_sprite, character_tile_for, clean_name, speed_of,
                  eye, held_gun_sprites, move_body, shown_name, watchable_ids)
from inventory import GunState, Inventory
from lighting import LightSystem, follow as follow_lights, item_lights
from mapfile import MAX_NAME, MAX_REPEAT_LEVEL, PERKS, POWA_BOOST, level_text, parse_level
from particles import ParticleSystem, damaged_in_view, emitters_in_view, follow
from physics import Player, look
from projectiles import HIT_ZONES
from throwables import MAX_CLOUDS, Cloud, attach_effects, smoke_between
from throwables import age as age_clouds, sprites as cloud_sprites
from tracers import Tracers, valid_event

LOCAL_ID = net.HOST_ID                          # whoever sits at the host's keyboard
SNAPSHOT_RATE = 60                              # snapshots a second sent to each joiner
MAX_QUEUE = 64                                  # steps kept per joiner waiting their turn; older ones are dropped
MAX_CREDIT = 1.0                                # seconds of steps a joiner may save up (to catch up after a stall)
INTERP_DELAY = 3 / SNAPSHOT_RATE                # other players are drawn this far in the past (three snapshots)
CLOCK_BLEND = 0.1                               # how fast our game time estimate follows each snapshot's
MAX_SAMPLES = 12                                # positions kept per other player to interpolate between
MAX_EXTRAPOLATION = 0.1                         # longest a bullet is carried on without a new snapshot
SNAP = 1.5                                      # a body that moved further than this in one step (it respawned or was
                                                # sent somewhere) is drawn where it is, not on the way there
MAX_FX = 32                                     # particle effects sent to joiners in one snapshot
MAX_SOUNDS = 48                                 # sounds sent to a joiner in one events message
REPEAT_STEPS = 4                                # steps in each packet a joiner sends: the newest and the ones before


class LocalSession:
    """Playing alone: the game and the one player in it."""

    def __init__(self, game, name=""):
        self.game = game
        self.world = game.world
        self.id = LOCAL_ID
        self.me = game.add_player(LOCAL_ID)
        self.me.name = clean_name(name)
        self.ended = None
        self.particles = ParticleSystem(game.level.effects, game.world)     # looks only; worked out on this machine
        self.lights = LightSystem(game.level, game.world)                   # likewise
        self.tracers = Tracers()                                            # likewise
        self.heard = []                                                     # sounds to play, until take_sounds()
        self.chat = ChatLog()
        self.before = []                        # what moves and where it was before the last step (see view)
        self.blend = 1.0                        # inside view: how far the picture is from that step to the last

    @property
    def level(self):
        """The map being played (its settings say whether there is a buy menu, and what is in it)."""
        return self.game.level

    @property
    def items(self):
        """The items in the world (Entities), as a joiner has them too (to say what is for sale beside us)."""
        return self.game.items

    def step(self, wish, dt, elapsed=None):
        """`dt` is the frame time the game runs by (capped); `elapsed` the real time since the last frame,
        which a network session paces itself by (it is dt if not given)."""
        events = self.game.tick({LOCAL_ID: wish}, dt)[LOCAL_ID]
        self.animate(dt, self.game.take_fx(), self.game.take_flashes(), self.game.take_tracers())
        self.heard += [sound[:5] for sound in self.game.take_sounds()]
        return events

    def take_sounds(self):
        out, self.heard = self.heard, []
        return out

    def take_sound_files(self):
        return {}                               # (the sounds are all here already)

    def say(self, text, team_only=False):
        if is_command(text):
            self.command(LOCAL_ID, text)
        else:
            self.speak(LOCAL_ID, text, team_only)

    def command(self, sender, text):
        """Run a command line for `sender` and tell them (alone) what came of it."""
        text = clean_chat(text)
        if sender not in self.game.players or not text:
            return
        if not self.may_command(sender):
            self.tell(sender, ChatLine.answer("Only the host can use commands"))
            return
        said = run_command(self.game, sender, text)
        for line in [said] if isinstance(said, str) else said:
            self.tell(sender, ChatLine.answer(line))

    def may_command(self, pid):
        """Whether a player may run commands: only whoever sits at this keyboard (they change the game)."""
        return pid == LOCAL_ID

    def speak(self, sender, text, team_only):
        """Tell everyone who hears it (see chat.hearers) a line `sender` said. A team line on a map without teams, or
        from a player on none, goes to everyone."""
        state, text = self.game.players.get(sender), clean_chat(text)
        if state is None or not text:
            return
        teams = {pid: s.team for pid, s in self.game.players.items()}
        team_only = team_only and self.level.settings.has_teams() and state.team != NO_TEAM
        line = ChatLine(sender, shown_name(state.name, sender), text, state.team, team_only)
        for pid in sorted(hearers(teams, sender, team_only, True)):
            self.tell(pid, line)

    def tell(self, pid, line):
        """Show one player a chat line (playing alone, there is only us)."""
        if pid == LOCAL_ID:
            self.chat.add(line)

    def reload(self, level, world, character_tile=None, atlas_png=None, lobby=False):
        """Carry on in a new map (see Game.load_level; with `lobby`, a lobby map). `atlas_png` is the textures it is
        drawn with, if they changed: a host passes them on to its joiners."""
        self.game.load_level(level, world, character_tile, lobby)
        self.world = world
        self.particles = ParticleSystem(level.effects, world)
        self.lights = LightSystem(level, world)
        self.tracers.clear()
        self.heard = []

    def lobby_over(self):
        """Whether everyone in the lobby map has stayed ready long enough: time to move to the real map (see
        lobby.py). False when not in a lobby."""
        return isinstance(self.game.round, LobbyRound) and self.game.round.finished

    def animate(self, dt, effects, flashes=(), tracers=()):
        """Move the particles and lights on: play the effects and flashes just fired, attach trails and lights
        to the bullets and emitters and lights to the items that have them, and age everything."""
        for name, x, y, z, dx, dy, dz, *offset in effects:
            self.particles.play(name, x, y, z, (dx, dy, dz), tuple(offset) if offset else None)
        for name, x, y, z in flashes:
            self.lights.flash(name, x, y, z)
        self.tracers.update(dt)
        for tracer in tracers:
            self.tracers.add(tracer)
        viewer = (self.me.body.x, self.me.body.y)
        keys = follow_lights(self.lights, [(b.ident, b.light, b.x, b.y, b.z) for b in self.game.projectiles.bullets])
        self.lights.keep(keys + item_lights(self.lights, self.game.items, viewer))
        self.lights.update(dt)
        bullets = [(b.ident, b.trail, b.x, b.y, b.z, b.vx, b.vy, b.vz, b.trail_offset)
                   for b in self.game.projectiles.bullets]
        keys = follow(self.particles, bullets, dt=dt)
        keys += emitters_in_view(self.particles, self.game.items, (self.me.body.x, self.me.body.y), dt)
        logic = self.game.logic                         # (the targets and shootable items struck)
        keys += damaged_in_view(self.particles, self.game.level, self.game.world, self.game.items, logic.damaged,
                                logic.items_damaged, (self.me.body.x, self.me.body.y), dt)
        keys += attach_effects(self.particles, self.game.clouds, dt)
        self.particles.keep(keys)
        self.particles.update(dt)

    def sprites(self, hide=None, particles=True, enemies=True):
        """What the renderer draws around this player; `hide` is a player not to draw (the one being watched). Without
        `particles` or `enemies`, those are left out: the renderer is handed them as arrays (particle_sprites,
        enemy_arrays)."""
        return self.game.sprites(LOCAL_ID, hide, enemies) + (self.particles.sprites() if particles else [])

    def enemy_arrays(self):
        """The enemies as the renderer draws them (particles.Sprites), or None when there are none."""
        return self.game.enemy_arrays(LOCAL_ID)

    def particle_sprites(self):
        """The particles as the renderer draws them (particles.Sprites), or None when there are none to draw."""
        return self.particles.sprite_arrays(self.blend)

    def moving(self):
        """[(thing, snaps)] of what moves from step to step: the players' and enemies' bodies (snaps: drawn where they
        are after a jump across the map) and the bullets and thrown things."""
        return ([(state.body, True) for state in self.game.players.values()]
                + [(body, True) for _, body in self.game.other_targets()]
                + [(bullet, False) for bullet in self.game.projectiles.bullets])

    def remember(self):
        """Note where everything that moves is, just before a step (see view)."""
        self.before = remembered(self.moving())

    @contextmanager
    def view(self, blend=1.0, step=0.0, turn=0.0, tilt=0.0):
        """Within it, what moves is `blend` (0 to 1) of the way from where it was before the last step to where it is
        now (the game runs in steps of `step` seconds and the picture is drawn between them), and our view is turned
        by `turn` and tilted by `tilt` more: what the mouse has done since the last step, so looking round answers at
        once. Everything is put back as it was afterwards."""
        moved = between(self.before, blend)
        body = self.me.body
        angle, pitch = body.angle, body.pitch
        body.angle += turn
        look(body, tilt)
        self.blend = blend
        try:
            yield
        finally:
            self.blend = 1.0
            body.angle, body.pitch = angle, pitch
            put_back(moved)

    def lines(self):
        """The tracers of raycast shots the renderer draws (see tracers.py)."""
        return self.tracers.lines()

    def labels(self, hide=None, looking_from=None):
        """The other players' names over their heads: (x, y, z, name, team) each (with `looking_from`, an eye's x, y,
        z: not of those smoke hides from it)."""
        return self.game.labels(LOCAL_ID, hide, looking_from)

    def player_names(self):
        """Every player's name as shown (for the chat commands that take one)."""
        return [shown_name(state.name, pid) for pid, state in sorted(self.game.players.items())]

    def clouds(self):
        return self.game.clouds

    def round_view(self):
        return self.game.round.view() if self.game.round is not None else None

    def logic_view(self):
        return self.game.logic.view()

    def watchable(self):
        players = self.game.players
        ids = watchable_ids(self.level.settings, LOCAL_ID, self.me.team, {pid for pid, s in players.items() if s.alive},
                            {pid: s.team for pid, s in players.items()})
        return [(pid, players[pid].body, shown_name(players[pid].name, pid)) for pid in ids]

    def watch(self, pid):
        pass                                    # (everything about the others is here already)

    def watched(self, pid):
        return self.game.players.get(pid)

    def lighting(self):
        """The Lighting to draw this player's view with (None when the map has no lights and is fully lit)."""
        body = self.me.body
        return self.lights.prepare((body.x, body.y, body.eye_z), self.particles)

    def status(self):
        """Text for the window title about the connection (nothing when playing alone)."""
        return ""

    def close(self):
        pass


class HostSession(LocalSession):
    """Playing at the keyboard that runs the game: joiners' steps are carried out as they come and
    snapshots of the result go back out.

    Each joiner step arrives with its own dt and is run with that dt (game.move_player), the same
    numbers the joiner predicted it with, so the two agree. The host only lets a joiner use as much
    time as has really passed, so sending extra or long steps does not make them faster."""

    def __init__(self, game, host, atlas_png=None, name=""):
        super().__init__(game, name)
        self.host = host
        self.level_text = level_text(game.level)
        self.atlas = base64.b64encode(atlas_png).decode() if atlas_png else None    # the textures joiners draw with
        self.sound_files = encoded_sounds(game.level)   # the files of the map's own sounds, sent to joiners
        self.queue = {}                         # joiner -> deque of (seq, Inputs, dt) not yet carried out
        self.credit = {}                        # joiner -> seconds of steps they may still use
        self.acked = {}                         # joiner -> seq of the last step carried out
        self.owed = {}                          # joiner -> Events since the last snapshot sent to them
        self.since_snapshot = 0.0
        self.time = 0.0                         # game time, stamped on snapshots for interpolating
        self.fx_out = []                        # effects to tell joiners to play, until the next snapshot
        self.flashes_out = []                   # lights to tell joiners to flash, until the next snapshot
        self.tracers_out = []                   # tracers to tell joiners to draw, until the next snapshot
        self.sounds_out = []                    # sounds to tell joiners to play, until the next snapshot
        self.watching = {}                      # joiner -> the player they say they watch while out of the round
        self.map_number = 0                     # one more for each reload, stamped on what is sent about the map
        self.chat_credit = {}                   # joiner -> chat lines they may still send (see chat.CHAT_RATE)

    def step(self, wish, dt, elapsed=None):
        elapsed = dt if elapsed is None else elapsed
        for kind, peer, payload in self.host.poll():
            if kind == "connect":
                self.game.add_player(peer)
                self.queue[peer], self.credit[peer] = deque(maxlen=MAX_QUEUE), MAX_STEP_DT
                self.acked[peer], self.owed[peer] = 0, Events()
                self.chat_credit[peer] = float(CHAT_BURST)
                self.host.send(peer, {"type": "welcome", "id": peer, "level": self.level_text, "atlas": self.atlas,
                                      "sounds": self.sound_files, "map": self.map_number})
            elif kind == "disconnect":
                self.game.remove_player(peer)
                for table in (self.queue, self.credit, self.acked, self.owed, self.watching, self.chat_credit):
                    table.pop(peer, None)
            elif kind == "message" and payload.get("type") == "input" and peer in self.queue:
                self.accept(peer, payload)
            elif kind == "message" and payload.get("type") == "inputs" and peer in self.queue:
                steps = payload.get("steps")
                for step in steps[-REPEAT_STEPS:] if isinstance(steps, list) else []:
                    if isinstance(step, dict):
                        self.accept(peer, step)         # (the ones already had are ignored)
            elif kind == "message" and payload.get("type") == "hello" and peer in self.game.players:
                self.game.players[peer].name = clean_name(payload.get("name"))     # what they want to be called
            elif kind == "message" and payload.get("type") == "watch" and peer in self.queue:
                pid = payload.get("id")
                self.watching[peer] = pid if isinstance(pid, int) and not isinstance(pid, bool) else None
            elif kind == "message" and payload.get("type") == "chat" and peer in self.queue:
                if self.chat_credit[peer] >= 1.0:       # (more than that is dropped: no flooding the others)
                    self.chat_credit[peer] -= 1.0
                    self.speak(peer, payload.get("text"), payload.get("team_only") is True)
            elif kind == "message" and payload.get("type") == "command" and peer in self.queue:
                if self.chat_credit[peer] >= 1.0:
                    self.chat_credit[peer] -= 1.0
                    self.command(peer, payload.get("text"))
        for peer in self.chat_credit:
            self.chat_credit[peer] = min(float(CHAT_BURST), self.chat_credit[peer] + elapsed * CHAT_RATE)
        events = Events(fired=self.game.move_player(LOCAL_ID, wish, dt))
        for peer, queue in self.queue.items():
            self.credit[peer] = min(self.credit[peer] + elapsed, MAX_CREDIT)     # real time, not the capped dt
            while queue and self.credit[peer] > 0:
                seq, cmd, cmd_dt = queue.popleft()
                self.owed[peer].fired += self.game.move_player(peer, cmd, cmd_dt)
                self.credit[peer] -= cmd_dt
                self.acked[peer] = seq
        for pid, picked in self.game.advance_world(dt).items():
            (events if pid == LOCAL_ID else self.owed[pid]).picked += picked
        for pid, damage in self.game.take_hurts().items():
            if pid == LOCAL_ID or pid in self.owed:
                (events if pid == LOCAL_ID else self.owed[pid]).hurt += damage
        for pid, hits in self.game.take_dealt().items():
            if pid == LOCAL_ID or pid in self.owed:
                (events if pid == LOCAL_ID else self.owed[pid]).hits += hits
        effects, flashes, tracers = self.game.take_fx(), self.game.take_flashes(), self.game.take_tracers()
        self.fx_out += effects
        self.flashes_out += flashes
        self.tracers_out += tracers
        sounds = self.game.take_sounds()
        self.sounds_out += sounds
        self.heard += [sound[:5] for sound in sounds]
        self.animate(dt, effects, flashes, tracers)
        self.time += dt
        self.since_snapshot += elapsed
        if self.since_snapshot >= 1 / SNAPSHOT_RATE:
            self.since_snapshot = min(self.since_snapshot - 1 / SNAPSHOT_RATE, 1 / SNAPSHOT_RATE)
            self.send_snapshots()
        return events

    def reload(self, level, world, character_tile=None, atlas_png=None, lobby=False):
        """Carry on in a new map and send it (with the textures, if they changed) to every joiner, who
        switch to it between two snapshots."""
        super().reload(level, world, character_tile, atlas_png, lobby)
        self.level_text = level_text(level)
        if atlas_png:
            self.atlas = base64.b64encode(atlas_png).decode()
        self.sound_files = encoded_sounds(level)
        self.fx_out, self.flashes_out, self.tracers_out, self.sounds_out = [], [], [], []
        self.map_number += 1
        self.host.broadcast({"type": "reload", "level": self.level_text, "atlas": self.atlas,
                             "sounds": self.sound_files, "map": self.map_number})

    def tell(self, pid, line):
        if pid == LOCAL_ID:
            self.chat.add(line)
        elif pid in self.queue:
            self.host.send(pid, line.to_dict())

    def backlog(self):
        """Seconds of joiner steps waiting their turn, for the worst joiner (0 when keeping up)."""
        return max((sum(step[2] for step in queue) for queue in self.queue.values()), default=0.0)

    def accept(self, peer, message):
        """Queue one step from a joiner. Anything that is not a well formed, newer step is ignored."""
        seq, dt = message.get("seq"), message.get("dt")
        if (not isinstance(seq, int) or isinstance(seq, bool) or seq <= self.last_seq(peer)
                or not isinstance(dt, (int, float)) or isinstance(dt, bool)):
            return
        self.queue[peer].append((seq, Inputs.from_dict(message), max(0.0, min(float(dt), MAX_STEP_DT))))

    def last_seq(self, peer):
        queue = self.queue[peer]
        return queue[-1][0] if queue else self.acked[peer]

    def send_snapshots(self):
        players = {str(pid): body_fields(state.body) + [round(state.hit, 3), held_name(state), round(state.kick, 3),
                                                        held_powered(state), held_look(state)]
                   for pid, state in self.game.players.items()}     # (+ the red flash left, the gun in hand, its kick,
                                                                    # whether it is punched, its mo-powa level's look)
        fx = [list(e) for e in self.fx_out[-MAX_FX:]]
        flashes = [list(f) for f in self.flashes_out[-MAX_FX:]]
        tracers = [[round(v, 3) for v in t] for t in self.tracers_out[-MAX_FX:]]
        common = {
            "type": "state", "map": self.map_number, "time": self.time, "players": players,
            "bullets": [[b.x, b.y, b.z, b.vx, b.vy, b.vz, b.size, b.tile, b.ident, b.trail, b.light,
                         list(b.trail_offset) if b.trail_offset else None]
                        for b in self.game.projectiles.bullets],
            "clouds": [cloud.to_list() for cloud in self.game.clouds],
            "items": "".join("1" if item.present else "0" for item in self.game.items.items),
            "boxes": self.game.items.box_states(),
            "names": {str(pid): [state.name, state.team] for pid, state in self.game.players.items()},
        }
        if self.game.round is not None:
            common["round"] = self.game.round.view().to_dict()
        common["logic"] = self.game.logic.view().to_dict()
        for peer, owed in self.owed.items():
            sounds = [[name, round(x, 3), round(y, 3), round(z, 3), reach]     # (not what they play for themselves)
                      for name, x, y, z, reach, owner, predicted in self.sounds_out
                      if not (predicted and owner == peer)][-MAX_SOUNDS:]
            if fx or flashes or tracers or sounds or owed.fired or owed.picked or owed.hurt or owed.hits:
                self.host.send(peer, {"type": "events", "map": self.map_number, "fx": fx, "flashes": flashes,
                                      "tracers": tracers, "sounds": sounds, "fired": owed.fired,
                                      "picked": owed.picked, "hurt": owed.hurt, "hits": owed.hits[-MAX_FX:]})
            state = self.game.players[peer]
            message = dict(common, you=private_fields(state, self.acked[peer]))
            if self.game.round is not None and not state.alive:
                allowed = self.allowed_to_watch(peer)
                if not allowed:                 # nobody to watch: they are told nothing of where the others are
                    message["players"] = {str(peer): players[str(peer)]}
                watching = self.watching.get(peer)
                if watching in allowed:
                    message["watched"] = dict(watched_fields(self.game.players[watching]), id=watching)
            self.host.send(peer, message, reliable=False)
            self.owed[peer] = Events()
        self.fx_out, self.flashes_out, self.tracers_out, self.sounds_out = [], [], [], []

    def allowed_to_watch(self, peer):
        """The players a joiner out of the round may watch, by the map's death camera settings."""
        players = self.game.players
        return watchable_ids(self.level.settings, peer, players[peer].team,
                             {pid for pid, s in players.items() if s.alive}, {pid: s.team for pid, s in players.items()})

    def status(self):
        return f" - hosting {len(self.queue)} joined, backlog {self.backlog() * 1000:.0f} ms"

    def close(self):
        self.host.close()


class ClientSession:
    """Joined to a host: sends our steps and draws the host's snapshots.

    Our own movement is predicted: each step is run on our body at once (the same game.move_body the
    host uses) and kept until the host says it has carried it out. A snapshot then resets the body to
    the host's and replays the steps it has not caught up with yet, so we move without waiting for the
    round trip and still end up where the host says.

    Other players are drawn a little in the past (INTERP_DELAY), between the two snapshots either side
    of that moment, so their movement is smooth although it only arrives 30 times a second. Bullets
    come with their velocity and are carried on from the last snapshot.

    `make_world(level)` builds the World to draw (it needs the textures, which only main.py has).
    The host sends its textures with the map: `use_atlas(png_bytes)` is called with them before the world is
    built, and returns the tile where the character pictures start (it must raise ValueError for a picture
    it cannot use). Without it, or with a host that sent none, we draw with the textures we already have."""

    def __init__(self, client, make_world, character_tile=None, use_atlas=None, name=""):
        self.client = client
        self.make_world = make_world
        self.use_atlas = use_atlas
        self.character_tile = character_tile
        self.id = None
        self.loads = 0                          # maps loaded so far: the first, then one for each reload
        self.level = self.world = self.items = None
        self.me = PlayerState(Player(0.0, 0.0, 0.0))
        self.pending = []                       # (seq, Inputs, dt, speed) sent and not yet carried out by the host
        self.seq = 0
        self.recent = deque(maxlen=REPEAT_STEPS)    # the last steps as sent, sent again with each new one
        self.acked = 0                          # the last of our steps the host has said it carried out
        self.map_number = None                  # the number the host gave the map we are on
        self.snapshot_time = None               # game time of the newest snapshot applied (older ones are dropped)
        self.history = {}                       # other player id -> [(game time, x, y, z, angle)], oldest first
        self.hits = {}                          # other player id -> (game time, red flash it had left then)
        self.held = {}                          # other player id -> the name of the gun in their hands ("" for none)
        self.kicks = {}                         # other player id -> (game time, kick of that gun it had left then)
        self.powered = set()                    # other player ids whose gun in hand is punched (mo-powa)
        self.looks = {}                         # other player id -> (tint, glow name) of that gun's mo-powa level
        self.strides = Strides()                # how far each other player has walked as shown (their walking pictures)
        self.name = clean_name(name)            # what we want to be called (told to the host on joining)
        self.names = {}                         # player id -> (name, team), from the snapshots
        self.game_time = None                   # our estimate of the host's game time
        self.bullets = []                       # as sent: [x, y, z, vx, vy, vz, size, tile, id, trail, light]
        self.smoke = []                         # the clouds the host last sent (throwables.Cloud), aged since
        self.lights = None                      # looks only, like the particles
        self.particles = None                   # looks only; worked out here from what the host says happens
        self.tracers = Tracers()                # likewise
        self.heard = []                         # sounds to play (the host's, and our own shots and steps), until
                                                # take_sounds()
        self.sound_files = {}                   # sound files the host sent, until take_sound_files()
        self.shots = ShotGuess()                # our own shots, heard as we fire them
        self.stride = 0.0                       # cells we walked since our last footstep
        self.bullet_age = 0.0                   # seconds since the snapshot they came in
        self.ended = None
        self.owed = Events()
        self.ready = False                      # the host has sent the map and a first snapshot
        self.sent_at = {}                       # seq -> when it was sent, until the host acknowledges it
        self.ping = 0.0                         # seconds from sending a step to hearing the host has run it
        self.round = None                       # the last RoundView / HillView the host sent (None in other modes)
        self.logic = LogicView()                # ... and what it sent of the map's triggers (doors, counters...)
        self.watching = None                    # who we last told the host we watch
        self.watched_state = None               # (id, PlayerState) of who we watch, from the last snapshot
        self.chat = ChatLog()                   # the chat lines the host has sent us
        self.before = []                        # our body and where it was before the last step (see view)
        self.blend = 1.0

    def step(self, wish, dt, elapsed=None):
        elapsed = dt if elapsed is None else elapsed
        for kind, _, payload in self.client.poll():
            if kind == "disconnect":
                self.ended = payload or "disconnected"
            elif kind == "message":
                self.receive(payload)
        dt = max(0.0, min(dt, MAX_STEP_DT))
        if self.ready and not self.ended:
            wish = Inputs.from_dict(wish.to_dict())     # exactly what the host will read it as
            self.seq += 1
            self.recent.append(dict(wish.to_dict(), seq=self.seq, dt=dt))
            steps = [step for step in self.recent if step["seq"] > self.acked]
            self.client.send(net.HOST_ID, {"type": "inputs", "steps": steps}, reliable=False)
            ours, speed = self.predicted(wish), speed_of(self.round, self.id)
            self.pending.append((self.seq, ours, dt, speed))
            self.sent_at[self.seq] = time.monotonic()
            body = self.me.body
            was = (body.x, body.y, body.on_ground, body.vz)
            move_body(self.world.for_team(self.me.team), body, ours, dt, speed)
            self.hear_ourselves(ours, dt, was)
        if self.items:
            self.items.clock += dt              # (only the bobbing: the host decides what is picked up)
        if self.game_time is not None:
            self.game_time += elapsed
        self.bullet_age = min(self.bullet_age + elapsed, MAX_EXTRAPOLATION)
        self.smoke = age_clouds(self.smoke, elapsed)
        self.me.blind = max(0.0, self.me.blind - elapsed)
        if self.particles is not None:
            bullets = [(b[8], b[9], *position, b[3], b[4], b[5], self.bullet_offset(b)) for b, position in self.bullets_now()]
            viewer = (self.me.body.x, self.me.body.y)
            keys = follow(self.particles, bullets, dt=dt)
            keys += emitters_in_view(self.particles, self.items, viewer, dt)
            keys += damaged_in_view(self.particles, self.level, self.world, self.items, self.logic.damaged,
                                    self.logic.damaged_items, viewer, dt)     # (what the host says is struck)
            keys += attach_effects(self.particles, self.smoke, dt)
            self.particles.keep(keys)
            self.particles.update(dt)
            lit = follow_lights(self.lights, [(b[8], b[10], *position) for b, position in self.bullets_now()])
            self.lights.keep(lit + item_lights(self.lights, self.items, viewer))
            self.lights.update(dt)
        self.tracers.update(dt)
        events, self.owed = self.owed, Events()
        return events

    def hear_ourselves(self, wish, dt, was):
        """Play our own footsteps and shots at once, as we move and fire, rather than when the host says they
        happened (it does not send them back to us: see sound.PREDICTED). `was` is (x, y, on_ground, vz) of our body
        before this step moved it."""
        body = self.me.body
        self.stride, steps = steps_taken(self.stride, was, body, wish.sprint)
        for name, reach in steps:
            self.heard.append((name, body.x, body.y, body.z + 0.05, reach))
        rate = max(1.0, self.me.stats.perks.get("double_tap", 1.0))
        gun = self.shots.step(self.seq, wish, dt, self.me.inventory if self.me.alive else None, rate, self.acked)
        if gun is not None:
            name, reach = fire_sound(gun)
            self.heard.append((name, *eye(body), reach))

    def take_sounds(self):
        out, self.heard = self.heard, []
        return out

    def take_sound_files(self):
        out, self.sound_files = self.sound_files, {}
        return out

    def say(self, text, team_only=False):
        """Send a chat line to the host, which tells it to whoever hears it (us too: it shows when it comes back). A
        command goes to the host to run, not to be said; the host answers us alone."""
        text = clean_chat(text)
        if text and self.id is not None and not self.ended:
            if is_command(text):
                self.client.send(net.HOST_ID, {"type": "command", "text": text})
            else:
                self.client.send(net.HOST_ID, {"type": "chat", "text": text, "team_only": bool(team_only)})

    def predicted(self, wish):
        """The step as the host will run it: in bomb defusal, without moving while frozen, out of the round, planting
        or defusing; in King of the Hill, not while waiting to respawn (looking around is always ours)."""
        if self.round is None or self.round.may_move(self.id, self.me.body, wish.use, self.level):
            restrict = getattr(self.round, "restrict", None)    # (zombies: a downed player only crawls)
            return wish if restrict is None else restrict(self.id, wish, self.level)
        return Inputs(turn=wish.turn, tilt=wish.tilt, crouch=wish.crouch)

    def round_view(self):
        return self.round

    def watchable(self):
        if self.game_time is None or self.level is None:
            return []
        alive = self.round.alive if self.round is not None else set(self.history)
        teams = {pid: team for pid, (_, team) in self.names.items()}
        out = []
        for pid in watchable_ids(self.level.settings, self.id, self.me.team, alive, teams):
            if pid in self.history:             # (the host only sends who we may watch)
                body = sample_body(*interpolate(self.history[pid], self.game_time - INTERP_DELAY))
                out.append((pid, body, shown_name(self.names.get(pid, ("", 0))[0], pid)))
        return out

    def watch(self, pid):
        if pid != self.watching and self.ready and not self.ended:
            self.watching = pid
            self.client.send(net.HOST_ID, {"type": "watch", "id": pid})

    def watched(self, pid):
        if self.watched_state is not None and self.watched_state[0] == pid:
            return self.watched_state[1]
        return None

    def out_of_round(self, pid):
        return self.round is not None and pid not in self.round.alive

    @staticmethod
    def bullet_offset(bullet):
        """The trail offset a bullet came with (three numbers), or None for the effect's own."""
        offset = bullet[11] if len(bullet) > 11 else None
        if isinstance(offset, list) and len(offset) == 3 and all(isinstance(v, (int, float)) for v in offset):
            return tuple(offset)
        return None

    def bullets_now(self):
        """[(bullet, (x, y, z))]: each bullet carried on from the last snapshot by the time since."""
        age = self.bullet_age
        return [(b, (b[0] + b[3] * age, b[1] + b[4] * age, b[2] + b[5] * age)) for b in self.bullets]

    def receive(self, message):
        kind = message.get("type")
        if kind == "welcome":
            self.id = message.get("id")
            self.load(message)
            self.client.send(net.HOST_ID, {"type": "hello", "name": self.name})
        elif kind == "reload" and self.level is not None:
            self.load(message)
        elif kind == "state" and self.level is not None and self.current(message):
            self.apply_snapshot(message)
        elif kind == "events" and self.level is not None and message.get("map", 0) == self.map_number:
            self.apply_events(message)
        elif kind == "chat":
            line = ChatLine.from_dict(message)
            if line is not None:
                self.chat.add(line)

    def current(self, message):
        """Whether a snapshot is of the map we are on and newer than the last one (they can come late or out of
        order, or be left over from the map before a reload)."""
        t = message.get("time")
        if message.get("map", 0) != self.map_number or not isinstance(t, (int, float)) or isinstance(t, bool):
            return False
        if self.snapshot_time is not None and t <= self.snapshot_time:
            return False
        self.snapshot_time = t
        return True

    def load(self, message):
        """Switch to the map (and textures) in a welcome or reload message. A reload drops what we knew
        about the old game: the others' positions, the bullets and the clock."""
        try:
            level = parse_level(json.loads(message["level"]), "the host's map")
            if self.use_atlas and message.get("atlas"):
                self.character_tile = self.use_atlas(base64.b64decode(message["atlas"]))
            world = self.make_world(level)
        except (ValueError, KeyError, TypeError) as e:      # a broken map or picture from the host
            self.ended = f"the host sent a game that cannot be loaded ({e})"
            return
        self.level, self.world = level, world
        self.items = Entities(level, world)
        self.particles = ParticleSystem(level.effects, world)
        self.lights = LightSystem(level, world)
        self.tracers.clear()
        self.heard = []
        self.sound_files.update(decoded_sounds(message.get("sounds")))
        self.shots = ShotGuess()
        self.loads += 1
        self.history, self.bullets, self.smoke, self.game_time = {}, [], [], None
        self.map_number, self.snapshot_time = message.get("map", 0), None
        self.watching = self.watched_state = None
        self.ready = False                      # until the first snapshot of the new map

    def apply_snapshot(self, message):
        players = {int(pid): fields for pid, fields in message["players"].items()}
        mine = message["you"]
        if self.id not in players:
            return
        body = body_from(mine["body"])          # where the host has us, then what it has not caught up with
        self.acked = max(self.acked, mine["ack"])
        if mine["ack"] in self.sent_at:
            self.ping = time.monotonic() - self.sent_at[mine["ack"]]
        self.sent_at = {seq: t for seq, t in self.sent_at.items() if seq > mine["ack"]}
        self.pending = [step for step in self.pending if step[0] > mine["ack"]]
        for _, wish, dt, speed in self.pending:
            move_body(self.world.for_team(self.me.team), body, wish, dt, speed)
        self.me.body = body
        money = mine.get("money", 0.0)
        self.me.stats = PlayerStats(mine["score"], mine["health"], mine["max_health"],
                                    float(money) if isinstance(money, (int, float)) else 0.0, perks_from(mine))
        self.me.inventory = inventory_from(mine, self.level)
        blind = mine.get("blind", 0.0)
        self.me.blind = float(blind) if type(blind) in (int, float) else 0.0
        now = message["time"]
        self.game_time = now if self.game_time is None else self.game_time + (now - self.game_time) * CLOCK_BLEND
        for pid in list(self.history):
            if pid not in players:
                del self.history[pid]
        for pid, fields in players.items():
            if pid != self.id:
                samples = self.history.setdefault(pid, [])
                crouched = fields[BODY_FIELDS.index("crouched")] if len(fields) > BODY_FIELDS.index("crouched") else False
                pitch = fields[BODY_FIELDS.index("pitch")]
                samples.append((now, fields[0], fields[1], fields[2], fields[3], 1.0 if crouched else 0.0,
                                float(pitch) if isinstance(pitch, (int, float)) else 0.0))
                del samples[:-MAX_SAMPLES]
                hit = fields[len(BODY_FIELDS)] if len(fields) > len(BODY_FIELDS) else 0.0
                self.hits[pid] = (now, float(hit) if isinstance(hit, (int, float)) else 0.0)
                held = fields[len(BODY_FIELDS) + 1] if len(fields) > len(BODY_FIELDS) + 1 else ""
                self.held[pid] = held if isinstance(held, str) else ""
                kick = fields[len(BODY_FIELDS) + 2] if len(fields) > len(BODY_FIELDS) + 2 else 0.0
                if isinstance(kick, (int, float)) and not isinstance(kick, bool) and kick > 0.0:
                    self.kicks[pid] = (now, float(kick))
                powered = fields[len(BODY_FIELDS) + 3] if len(fields) > len(BODY_FIELDS) + 3 else False
                if powered is True:
                    self.powered.add(pid)
                else:
                    self.powered.discard(pid)
                self.looks[pid] = look_from(fields[len(BODY_FIELDS) + 4] if len(fields) > len(BODY_FIELDS) + 4
                                            else None)
        self.bullets, self.bullet_age = message["bullets"], 0.0
        clouds = message.get("clouds")
        self.smoke = [c for c in (Cloud.from_list(d) for d in (clouds if isinstance(clouds, list) else [])[:MAX_CLOUDS])
                      if c is not None]
        for item, present in zip(self.items.items, message["items"]):
            item.present = present == "1"
        self.items.set_box_states(message.get("boxes"))
        names = message.get("names")
        if isinstance(names, dict):
            self.names = {}
            for pid, entry in names.items():
                if str(pid).isdigit() and isinstance(entry, list) and len(entry) == 2 and isinstance(entry[1], int):
                    self.names[int(pid)] = (clean_name(entry[0]), entry[1])
            self.me.name, self.me.team = self.names.get(self.id, (self.name, NO_TEAM))
        if "round" in message:
            teams = {pid: team for pid, (_, team) in self.names.items()}
            data = message["round"]
            kinds = {HillView.mode: HillView, RespawnView.mode: RespawnView, ZombieView.mode: ZombieView,
                     GunGameView.mode: GunGameView, LobbyView.mode: LobbyView}
            kind = kinds.get(data.get("mode"), RoundView) if isinstance(data, dict) else RoundView
            self.round = kind.from_dict(data, teams)
            self.me.alive = self.round is None or self.id in self.round.alive
            if isinstance(self.round, ZombieView):
                apply_boards(self.world, self.level, self.round.boards)     # (the boards the host says are left)
        else:
            self.round, self.me.alive = None, True
        self.logic = LogicView.from_dict(message.get("logic", {})) if isinstance(message.get("logic"), dict) \
            else LogicView()
        apply_doors(self.world, self.level, self.logic.doors)               # (which doors the host says are open)
        apply_removed(self.world, self.level, self.logic.removed_names(self.level),      # (and which targets are gone)
                      self.logic.removed_cells())
        self.watched_state = watched_from(message.get("watched"), self.level, self.names)
        self.ready = True

    def apply_events(self, message):
        """What happened once since the last events message: effects and lights to play, and our shots, pickups
        and damage (handed out by the next step)."""
        for event in message.get("fx", [])[:MAX_FX]:
            if (isinstance(event, list) and len(event) in (7, 10) and isinstance(event[0], str)
                    and all(isinstance(v, (int, float)) for v in event[1:])):
                self.particles.play(event[0], *event[1:4], tuple(event[4:7]), tuple(event[7:10]) if len(event) == 10 else None)
        for flash in message.get("flashes", [])[:MAX_FX]:
            if (isinstance(flash, list) and len(flash) == 4 and isinstance(flash[0], str)
                    and all(isinstance(v, (int, float)) for v in flash[1:])):
                self.lights.flash(*flash)
        tracers = message.get("tracers", [])
        for tracer in tracers[:MAX_FX] if isinstance(tracers, list) else []:
            if valid_event(tracer):
                self.tracers.add(tracer)
        sounds = message.get("sounds", [])
        self.heard += [tuple(s) for s in (sounds[:MAX_FX] if isinstance(sounds, list) else []) if valid_sound(s)]
        fired, picked, hurt = message.get("fired", 0), message.get("picked", []), message.get("hurt", 0.0)
        self.owed.fired += fired if isinstance(fired, int) and not isinstance(fired, bool) else 0
        self.owed.picked += [text for text in picked if isinstance(text, str)] if isinstance(picked, list) else []
        self.owed.hurt += float(hurt) if isinstance(hurt, (int, float)) and not isinstance(hurt, bool) else 0.0
        hits = message.get("hits", [])
        self.owed.hits += [[zone, killed] for zone, killed in
                           (h for h in (hits[:MAX_FX] if isinstance(hits, list) else [])
                            if isinstance(h, list) and len(h) == 2)
                           if zone in HIT_ZONES and isinstance(killed, bool)]

    def sprites(self, hide=None, particles=True, enemies=True):
        if self.items is None:
            return []
        sprites = self.items.sprites(self.me.body.angle)
        for bullet, (x, y, z) in self.bullets_now():
            sprites.append((x, y, z - bullet[6] / 2, bullet[6], bullet[7], 0.0, 1.0, 1.0 if bullet[10] else 0.0))
        sprites += interact_sprites(self.level, self.world, self.logic.used)
        if isinstance(self.round, RoundView):
            bomb = bomb_sprite(self.round.bomb, BOMB_TILE, self.game_time or 0.0)
            if bomb:
                sprites.append(bomb)
        elif isinstance(self.round, HillView):
            marker = hill_sprite(self.round, self.game_time or 0.0)
            if marker:
                sprites.append(marker)
        elif isinstance(self.round, ZombieView):
            if enemies:
                sprites += enemy_sprites(self.level, self.round.enemies, self.character_tile, self.me.body.angle)
            sprites += drop_sprites(self.level, self.round.drops, self.game_time or 0.0)
        if self.character_tile is not None and self.game_time is not None:
            for pid, samples in self.history.items():
                if self.out_of_round(pid) or pid == hide:
                    continue
                shown_at = self.game_time - INTERP_DELAY
                x, y, z, *angle = interpolate(samples, shown_at)
                body = sample_body(x, y, z, *angle)
                tile = character_tile_for(self.character_tile, pid, self.me.body.angle, angle[0] if angle else None,
                                          self.strides.pose(pid, x, y, shown_at, body.crouched), body.pitch)
                since, hit = self.hits.get(pid, (shown_at, 0.0))
                sprite = character_sprite(body, self.character_tile, pid, hit=hit - max(0.0, shown_at - since))
                sprites.append(sprite[:4] + (tile,) + sprite[5:])
                gun = next((g for g in self.level.guns if g.name == self.held.get(pid)), None)
                powered = gun is not None and pid in self.powered
                since, kick = self.kicks.get(pid, (shown_at, 0.0))
                tint, glow = self.looks.get(pid, (None, "")) if powered else (None, "")
                sprites += held_gun_sprites(body, gun.powered() if powered else gun, self.me.body.angle,
                                            kick - max(0.0, shown_at - since), powered,
                                            self.level.own_glow(glow) if glow else self.level.glow_of(gun, powered),
                                            shown_at, tint)
        sprites += cloud_sprites(self.smoke, self.game_time or 0.0)
        if self.particles is not None and particles:
            sprites += self.particles.sprites()
        return sprites

    def logic_view(self):
        return self.logic

    def particle_sprites(self):
        if self.particles is None or self.items is None:
            return None
        return self.particles.sprite_arrays(self.blend)

    def enemy_arrays(self):
        if self.items is None or not isinstance(self.round, ZombieView):
            return None
        return enemy_arrays(self.level, self.round.enemies, self.character_tile, self.me.body.angle)

    def remember(self):
        """Note where our body is, just before a step (see LocalSession.view)."""
        self.before = remembered([(self.me.body, True)])

    @contextmanager
    def view(self, blend=1.0, step=0.0, turn=0.0, tilt=0.0):
        """As LocalSession.view: our body between the last two steps, and the others, the bullets and the clouds
        (drawn from the host's snapshots at our game time) as far behind now as that."""
        moved = between(self.before, blend)
        body = self.me.body
        angle, pitch = body.angle, body.pitch
        body.angle += turn
        look(body, tilt)
        behind = (1.0 - blend) * step
        game_time, bullet_age = self.game_time, self.bullet_age
        if game_time is not None:
            self.game_time = game_time - behind
        self.bullet_age = max(0.0, bullet_age - behind)
        self.blend = blend
        try:
            yield
        finally:
            self.blend = 1.0
            self.game_time, self.bullet_age = game_time, bullet_age
            body.angle, body.pitch = angle, pitch
            put_back(moved)

    def lines(self):
        """The tracers of raycast shots the renderer draws (see tracers.py)."""
        return self.tracers.lines()

    def labels(self, hide=None, looking_from=None):
        """The other players' names over their heads: (x, y, z, name, team) each, where they are drawn (with
        `looking_from`, an eye's x, y, z: not of those smoke hides from it)."""
        if self.game_time is None:
            return []
        out = []
        for pid, samples in self.history.items():
            if self.out_of_round(pid) or pid == hide:
                continue
            body = sample_body(*interpolate(samples, self.game_time - INTERP_DELAY))
            if looking_from is not None and smoke_between(self.smoke, looking_from, eye(body)):
                continue
            name, team = self.names.get(pid, ("", NO_TEAM))
            out.append((body.x, body.y, body.z + body.height, shown_name(name, pid), team))
        return out

    def player_names(self):
        """Every player's name as shown (for the chat commands that take one)."""
        return [shown_name(name, pid) for pid, (name, _) in sorted(self.names.items())]

    def clouds(self):
        return self.smoke

    def lighting(self):
        """The Lighting to draw our view with (None until the map is known, or when it has no lights and is fully lit)."""
        if self.lights is None:
            return None
        body = self.me.body
        return self.lights.prepare((body.x, body.y, body.eye_z), self.particles)

    def status(self):
        return f" - ping {self.ping * 1000:.0f} ms, {len(self.pending)} steps unconfirmed"

    def close(self):
        self.client.close()


class ShotGuess:
    """Guesses when our own gun fires, so a joiner hears its shots as it pulls the trigger. It follows
    Inventory.update, with the gun, rounds and reload the host last told us of, less the rounds guessed fired in our
    steps the host has not carried out yet. A wrong guess (the host disagrees) only costs a sound."""

    def __init__(self):
        self.cooldown = {}                      # gun name -> seconds until it can fire again
        self.trigger_was_down = False
        self.guessed = deque()                  # seqs of our steps we guessed a round was fired in

    def step(self, seq, wish, dt, inventory, rate=1.0, acked=0):
        """Our step `seq`: the Gun it fires, or None. `inventory` is ours as the host last sent it (None while we
        are out), `acked` the last of our steps the host has carried out."""
        while self.guessed and self.guessed[0] <= acked:
            self.guessed.popleft()
        for name, left in self.cooldown.items():
            self.cooldown[name] = max(0.0, left - dt)
        was_down, self.trigger_was_down = self.trigger_was_down, wish.fire
        state = inventory.current() if inventory is not None else None
        if state is None or state.reloading or wish.reload:
            return None
        gun = state.gun
        if not (wish.fire and (gun.mode == "auto" or not was_down)) or self.cooldown.get(gun.name, 0.0) > 0.0:
            return None
        if not gun.melee and state.mag - len(self.guessed) <= 0:
            return None                         # (out of rounds: the host starts a reload instead)
        self.cooldown[gun.name] = 1.0 / (gun.fire_rate * rate)
        self.guessed.append(seq)
        return gun


def encoded_sounds(level):
    """{file name: base64} of the files of the sounds a map names that are not stock ones (see sound.py)."""
    return {stem: base64.b64encode(data).decode() for stem, data in sound_files(level_sounds(level)).items()}


def decoded_sounds(files):
    """The sound files a host sent ({file name: bytes}); anything not a sound file's name and base64 is left out."""
    out = {}
    if not isinstance(files, dict):
        return out
    for stem, text in list(files.items())[:MAX_FILES]:
        if not (isinstance(stem, str) and VARIANT.fullmatch(stem) and isinstance(text, str)):
            continue
        if len(text) > MAX_FILE * 4 // 3 + 4:
            continue
        try:
            out[stem] = base64.b64decode(text, validate=True)
        except ValueError:
            continue
    return out


def interpolate(samples, t):
    """(x, y, z[, angle]) at game time t from [(time, x, y, z[, angle]), ...] oldest first: on the line
    between the two samples either side of t, and the nearest sample if t is outside them (no guessing
    ahead). An angle takes the short way round."""
    if t <= samples[0][0]:
        return tuple(samples[0][1:])
    for (t0, *a), (t1, *b) in zip(samples, samples[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / (t1 - t0) if t1 > t0 else 1.0
            if len(a) > 3:
                b[3] = a[3] + (b[3] - a[3] + math.pi) % math.tau - math.pi
            return tuple(p + (q - p) * f for p, q in zip(a, b))
    return tuple(samples[-1][1:])


# ------------------------------------------------------------------ what goes in a snapshot

BODY_FIELDS = ("x", "y", "z", "angle", "pitch", "span", "vx", "vy", "vz", "on_ground", "crouched", "view_h")


def sample_body(x, y, z, angle=0.0, crouched=0.0, pitch=0.0):
    """Another player's body as a joiner sees it, from an interpolated (x, y, z[, angle[, crouched[, pitch]]]) sample
    (crouched is blended between 0 and 1 across a change: past halfway counts)."""
    return Player(x, y, z, angle, pitch=pitch, crouched=crouched > 0.5,
                  view_h=CROUCH_HEIGHT if crouched > 0.5 else PLAYER_HEIGHT)


def held_name(state):
    """The name of the gun in a player's hands, as the others are told it ("" for none)."""
    current = state.inventory.current()
    return current.gun.name if current is not None else ""


def held_powered(state):
    """Whether the gun in a player's hands is punched (mo-powa), as the others are told it."""
    current = state.inventory.current()
    return current is not None and current.powered


def held_look(state):
    """The look of the mo-powa level of the gun in a player's hands, as the others are told it: [r, g, b, glow name]
    of a gun taken up beyond the first level, else None (the purple and its own mo-powa glow)."""
    current = state.inventory.current()
    if current is None or not current.powered or current.powa_tint is None:
        return None
    return [*current.powa_tint, current.powa_glow]


def look_from(look):
    """(tint, glow name) of a held_look from the network ((None, "") for none or junk)."""
    if (isinstance(look, list) and len(look) == 4 and all(type(c) in (int, float) for c in look[:3])
            and isinstance(look[3], str)):
        return tuple(max(0, min(255, int(c))) for c in look[:3]), look[3][:MAX_NAME]
    return None, ""


def body_fields(body):
    return [getattr(body, name) for name in BODY_FIELDS]


def body_from(fields):
    return Player(**dict(zip(BODY_FIELDS, fields)))


def private_fields(state, ack):
    """What one player is told about themselves: their body, stats, inventory and the last of their steps
    the host has carried out (what just happened to them goes in the "events" message)."""
    inventory = state.inventory
    return {
        "body": body_fields(state.body),
        "score": state.stats.score, "health": state.stats.health, "max_health": state.stats.max_health,
        "money": state.stats.money, "perks": dict(state.stats.perks),
        "items": dict(inventory.items), "ammo": dict(inventory.ammo), "equipped": inventory.equipped,
        "guns": [gun_fields(g) for g in inventory.guns],
        "throwables": dict(inventory.throwables), "throwable": inventory.selected_throwable(),
        "blind": round(state.blind, 3),
        "ack": ack,
    }


def watched_fields(state):
    """What a player out of the round is told about the player they watch, for their HUD: stats and inventory."""
    inventory = state.inventory
    return {
        "score": state.stats.score, "health": state.stats.health, "max_health": state.stats.max_health,
        "money": state.stats.money, "perks": dict(state.stats.perks),
        "items": dict(inventory.items), "ammo": dict(inventory.ammo), "equipped": inventory.equipped,
        "guns": [gun_fields(g) for g in inventory.guns],
        "throwables": dict(inventory.throwables), "throwable": inventory.selected_throwable(),
    }


def gun_fields(g):
    """What a player is told of one of their guns (GunState): its name, rounds and reload, and its mo-powa (the
    boosts and look of the levels it was taken up)."""
    fields = {"name": g.gun.name, "mag": g.mag, "reload_left": g.reload_left, "powered": g.powered}
    if g.powa_boosts:
        fields.update(boosts=list(g.powa_boosts), tint=list(g.powa_tint or ()), glow=g.powa_glow)
    return fields


def powa_from(g):
    """(boosts, tint, glow name) of a gun's mo-powa levels as gun_fields tells them (nothing for junk)."""
    boosts = g.get("boosts", [])
    if not isinstance(boosts, list) or not all(type(b) in (int, float) for b in boosts):
        return (), None, ""
    tint = g.get("tint")
    tint = tuple(max(0, min(255, int(c))) for c in tint) if (
        isinstance(tint, list) and len(tint) == 3 and all(type(c) in (int, float) for c in tint)) else None
    glow = g.get("glow", "")
    return (tuple(max(POWA_BOOST[0], min(POWA_BOOST[1], float(b))) for b in boosts[:MAX_REPEAT_LEVEL - 1]), tint,
            glow[:MAX_NAME] if isinstance(glow, str) else "")


def watched_from(fields, level, names):
    """(id, PlayerState) of the watched player from a snapshot's "watched" (see watched_fields), or None for none or
    junk. Their body is not in it: it is drawn from the positions everyone is sent."""
    if not isinstance(fields, dict):
        return None
    try:
        pid = fields["id"]
        numbers = [fields[key] for key in ("score", "health", "max_health", "money")]
        if not isinstance(pid, int) or not all(isinstance(v, (int, float)) for v in numbers):
            return None
        name, team = names.get(pid, ("", NO_TEAM))
        return pid, PlayerState(None, PlayerStats(*(float(v) for v in numbers), perks_from(fields)),
                                inventory_from(fields, level),
                                name=name, team=team)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def perks_from(fields):
    """The perks in what a player is told about themselves or the player they watch ({} for none or junk)."""
    perks = fields.get("perks")
    return {name: float(v) for name, v in perks.items() if name in PERKS and isinstance(v, (int, float))
            and not isinstance(v, bool)} if isinstance(perks, dict) else {}


def inventory_from(fields, level):
    """A copy of the player's inventory to show on the HUD, with the guns' definitions from the map."""
    inventory = Inventory(items=dict(fields["items"]), ammo=dict(fields["ammo"]), equipped=fields["equipped"])
    known = {gun.name: gun for gun in level.guns}
    for g in fields["guns"]:
        if g["name"] in known:
            powered = g.get("powered") is True
            boosts, tint, glow = powa_from(g) if powered else ((), None, "")
            gun = known[g["name"]]
            inventory.guns.append(GunState(gun.powered(boosts) if powered else gun, mag=g["mag"],
                                           reload_left=g["reload_left"], powered=powered, powa_boosts=boosts,
                                           powa_tint=tint, powa_glow=glow,
                                           glow=(level.own_glow(glow) if glow else level.glow_of(gun, powered)),
                                           inventory=inventory))
    if inventory.equipped is not None and not 0 <= inventory.equipped < len(inventory.guns):
        inventory.equipped = None
    carried = fields.get("throwables")
    inventory.throwables = {}
    for name, count in carried.items() if isinstance(carried, dict) else ():
        if isinstance(name, str) and type(count) in (int, float) and count > 0:
            inventory.throwables[name[:MAX_NAME]] = int(count)
    chosen = fields.get("throwable")
    inventory.throwable = chosen[:MAX_NAME] if isinstance(chosen, str) else ""
    return inventory


def remembered(things):
    """[(thing, snaps, x, y, z, view_h)] of each (thing, snaps) of `things` (see LocalSession.moving)."""
    return [(thing, snaps, thing.x, thing.y, thing.z, getattr(thing, "view_h", None)) for thing, snaps in things]


def between(before, blend):
    """Move each thing remembered in `before` to `blend` of the way from where it was then to where it is now (a body
    that went further than SNAP stays where it is). Returns what put_back needs to put them back."""
    moved = []
    if blend >= 1.0:
        return moved
    for thing, snaps, x, y, z, view_h in before:
        nx, ny, nz = thing.x, thing.y, thing.z
        if snaps and (nx - x) ** 2 + (ny - y) ** 2 + (nz - z) ** 2 > SNAP * SNAP:
            continue
        now_h = getattr(thing, "view_h", None)
        moved.append((thing, nx, ny, nz, now_h))
        thing.x, thing.y, thing.z = x + (nx - x) * blend, y + (ny - y) * blend, z + (nz - z) * blend
        if view_h is not None and now_h is not None:
            thing.view_h = view_h + (now_h - view_h) * blend
    return moved


def put_back(moved):
    """Undo between."""
    for thing, x, y, z, view_h in moved:
        thing.x, thing.y, thing.z = x, y, z
        if view_h is not None:
            thing.view_h = view_h
