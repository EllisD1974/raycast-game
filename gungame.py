"""Gun Game: everyone against everyone, each climbing the map's ladder of guns. No pygame.

Every player starts with the first gun of the ladder (MapSettings.gun_list, in order) in their hands, besides the
map's starting loadout (a knife, say). Each opponent they knock out takes their ladder gun away and hands them the
next one; the first to knock someone out while on the last gun wins. The winner is announced for round_end_time
(nobody else can shoot meanwhile), then a new game starts with everyone back on the first gun. A knocked-out player
waits the map's respawn_delay (0: back at once) and comes back on the gun they had. A ladder naming no gun the map
has is played as free for all, with nobody winning.

The host's Game owns a GunGameRound (game.round, as bomb defusal's Round). What players are shown is a GunGameView:
the host makes one with GunGameRound.view() and sends it to joiners as a dict (GunGameView.to_dict / from_dict).
"""
from dataclasses import dataclass, field, replace

NOTE_TIME = 3.0                 # seconds the leader changing is announced for


def ladder(level):
    """The map's gun list, leaving out the names of guns it does not have."""
    guns = {g.name for g in level.guns}
    return [name for name in level.settings.gun_list if name in guns]


def arm(inventory, level, name, old=None):
    """Hand `inventory` the gun `name` and put it in the player's hands, taking away the ladder gun `old` they had
    (unless it is also part of the map's starting loadout)."""
    start = {e.name for e in level.settings.start_items if e.kind == "gun"}
    if old and old != name and old not in start:
        state = inventory.find_gun(old)
        if state is not None:
            index = inventory.guns.index(state)
            del inventory.guns[index]
            if inventory.equipped is not None and inventory.equipped >= index:
                inventory.equipped = None if inventory.equipped == index else inventory.equipped - 1
    gun = next((g for g in level.guns if g.name == name), None)
    if gun is None:
        return
    state = inventory.give_gun(gun)
    state.mag = max(state.mag, gun.capacity)
    inventory.equipped = inventory.guns.index(state)


@dataclass
class GunGameView:
    """What players are shown of the game, and what decides what they may do. Made by the host (GunGameRound.view)
    and sent to joiners."""
    mode = "gungame"
    phase: str = "live"             # "live", or "over" (someone won: a new game starts after `clock`)
    clock: float = 0.0
    guns: list = field(default_factory=list)        # the ladder's gun names, in order
    rungs: dict = field(default_factory=dict)       # player id -> index of their gun in `guns`
    leader: str = ""                # the name of the player furthest up the ladder (the winner, when over)
    alive: set = field(default_factory=set)         # ids of the players not waiting to respawn
    teams: dict = field(default_factory=dict)       # player id -> team
    respawns: dict = field(default_factory=dict)    # player id -> seconds until they come back
    message: str = ""
    message_left: float = 0.0
    can_buy: bool = False           # (buying guns would skip the ladder)

    def may_move(self, pid, body, use, level):
        """Whether a player may move this step: anyone who is not waiting to respawn."""
        return pid in self.alive

    def to_dict(self):
        return {"mode": self.mode, "phase": self.phase, "clock": round(self.clock, 2), "guns": list(self.guns),
                "rungs": [[pid, rung] for pid, rung in sorted(self.rungs.items())], "leader": self.leader,
                "alive": sorted(self.alive),
                "respawns": [[pid, round(left, 2)] for pid, left in sorted(self.respawns.items())],
                "msg": self.message, "msg_left": round(self.message_left, 2)}

    @classmethod
    def from_dict(cls, data, teams=None):
        """The view in a snapshot; None if it is not one (it came off the network)."""
        try:
            return cls(str(data["phase"]), float(data["clock"]), [str(name) for name in data["guns"]][:256],
                       {int(pid): int(rung) for pid, rung in data["rungs"]}, str(data["leader"])[:40],
                       {int(p) for p in data["alive"]}, dict(teams or {}),
                       {int(pid): float(left) for pid, left in data["respawns"]},
                       str(data["msg"])[:80], float(data["msg_left"]))
        except (KeyError, IndexError, TypeError, ValueError):
            return None


class GunGameRound:
    """Gun Game in a Game (game.round, in place of bomb defusal's Round), which calls:

        act(pid, wish, dt)      for each player step: the Inputs the player may use (none while waiting to respawn;
                                only the winner can shoot until the next game)
        update(dt)              once per step of the world: respawning, and the next game after a win
        scored(attacker, pid)   when `attacker` knocked out the opponent `pid`: the attacker's next gun, or the win
        killed(pid)             when a player is knocked out: they come back after the respawn delay
        joined(pid), left(pid)  when a player comes or goes
        can_buy()               whether the buy menu is open (never)"""

    def __init__(self, game):
        self.game = game
        self.rungs = {}                         # player id -> index of their gun on the ladder
        self.waiting = {}                       # player id -> seconds until they respawn
        self.message, self.message_left = "", 0.0
        self.new_game()

    @property
    def settings(self):
        return self.game.level.settings

    def say(self, text, seconds=NOTE_TIME):
        self.message, self.message_left = text, seconds

    def note(self, pid, text):
        """A message for one player (shown like a pickup)."""
        self.game.notes.setdefault(pid, []).append(text)

    def name(self, pid):
        from game import shown_name                     # (game imports this module)
        state = self.game.players.get(pid)
        return shown_name(state.name if state is not None else "", pid)

    def leader(self):
        """The id of the player furthest up the ladder (the lowest id among those level with them), or None."""
        if not self.rungs:
            return None
        return min(self.rungs, key=lambda pid: (-self.rungs[pid], pid))

    def view(self):
        players = self.game.players
        leader = self.winner if self.phase == "over" else self.leader()
        return GunGameView(self.phase, self.clock, ladder(self.game.level), dict(self.rungs),
                           self.name(leader) if leader is not None else "",
                           {pid for pid, s in players.items() if s.alive}, {pid: s.team for pid, s in players.items()},
                           dict(self.waiting), self.message, self.message_left)

    def can_buy(self):
        return False

    def sprites(self, clock):
        return []

    def gun_of(self, pid):
        """The ladder gun a player holds now (None when the ladder is empty)."""
        guns = ladder(self.game.level)
        return guns[min(self.rungs.get(pid, 0), len(guns) - 1)] if guns else None

    def equip(self, pid, old=None):
        """Hand a player their ladder gun (taking `old`, the one they climbed from, away)."""
        name = self.gun_of(pid)
        if name is not None:
            arm(self.game.players[pid].inventory, self.game.level, name, old)

    # ------------------------------------------------------------------ games

    def new_game(self):
        """Everyone back on the first gun, in at the next spawn point with what a new player carries."""
        game = self.game
        self.phase, self.clock, self.winner = "live", 0.0, None
        self.waiting = {}
        game.spawns.restart()
        for pid, state in sorted(game.players.items()):
            self.rungs[pid] = 0
            game.respawn(state)
            state.alive = True
            self.equip(pid)

    def scored(self, attacker, pid):
        """`attacker` knocked out the opponent `pid`: on the last gun, they win; else they move to the next one."""
        guns = ladder(self.game.level)
        if self.phase != "live" or not guns or attacker not in self.rungs:
            return
        rung = self.rungs[attacker]
        if rung >= len(guns) - 1:
            self.winner = attacker
            self.phase, self.clock = "over", self.settings.round_end_time
            self.say(f"{self.name(attacker)} wins the game!", self.settings.round_end_time)
            return
        was_leader = self.leader()
        self.rungs[attacker] = rung + 1
        self.equip(attacker, guns[rung])
        last = " (the last one: one more kill wins)" if rung + 1 == len(guns) - 1 else ""
        self.note(attacker, f"Gun {rung + 2} of {len(guns)}: {guns[rung + 1]}{last}")
        if self.leader() == attacker and was_leader != attacker:
            self.say(f"{self.name(attacker)} takes the lead")

    def update(self, dt):
        self.message_left = max(0.0, self.message_left - dt)
        game = self.game
        for pid in sorted(self.waiting):
            self.waiting[pid] -= dt
            if self.waiting[pid] <= 0:
                del self.waiting[pid]
                if pid in game.players:
                    self.back_in(pid)
        if self.phase == "over":
            self.clock -= dt
            if self.clock <= 0:
                self.new_game()

    # ------------------------------------------------------------------ players

    def back_in(self, pid):
        state = self.game.players[pid]
        self.game.respawn(state)
        state.alive = True
        self.equip(pid)

    def act(self, pid, wish, dt):
        """The Inputs a player may use this step: only looking around while waiting to respawn, and no shooting for
        anyone but the winner until the next game."""
        from game import Inputs                         # (game imports this module)
        if not self.game.players[pid].alive:
            return Inputs(turn=wish.turn, tilt=wish.tilt)
        if self.phase == "over" and pid != self.winner and (wish.fire or wish.throw):
            return replace(wish, fire=False, throw=False)
        return wish

    def killed(self, pid):
        """A player was knocked out: they wait the map's respawn delay (out of the game meanwhile), then come back on
        the gun they had."""
        if self.settings.respawn_delay <= 0:
            self.back_in(pid)
            return
        self.game.players[pid].alive = False
        self.waiting[pid] = self.settings.respawn_delay

    def joined(self, pid):
        self.rungs[pid] = 0
        self.game.players[pid].alive = True
        self.equip(pid)
        guns = ladder(self.game.level)
        if guns:
            self.note(pid, f"Gun Game: each kill moves you to the next of {len(guns)} guns - a kill with the last wins")

    def left(self, pid):
        self.waiting.pop(pid, None)
        self.rungs.pop(pid, None)

    def after_leaving(self):
        pass
