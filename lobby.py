"""The lobby: waiting in another map until everyone is ready, then starting the game on the real one. No pygame.

A map can name a lobby map (MapSettings.lobby_map, a map file in the same folder). Hosting that map starts everyone
in the lobby map instead, with a LobbyRound standing in for Game.round (like bomb.Round and koth.HillRound). Each
player marks themselves ready, or not ready again, with the ready key (F): one press of it is Inputs.ready for one
step. Once every player has been ready for READY_TIME seconds in a row the lobby is over (LobbyRound.finished) and
main.py moves everyone to the map that named it. Anyone joining, or unreadying, stops the countdown; it starts over
when everyone is ready again. Players knocked out in the lobby come straight back.

What players are shown is a LobbyView: the host makes one with LobbyRound.view() and sends it to joiners as a dict
(LobbyView.to_dict / from_dict).
"""
from dataclasses import dataclass, field

READY_TIME = 10.0               # seconds everyone has to stay ready before the game starts


@dataclass
class LobbyView:
    """Who is ready and how long until the game starts. Made by the host (LobbyRound.view) and sent to joiners."""
    mode = "lobby"
    alive: set = field(default_factory=set)         # ids of every player (nobody waits to come back in the lobby)
    teams: dict = field(default_factory=dict)       # player id -> team
    ready: set = field(default_factory=set)         # ids of the players who are ready
    countdown: float = -1.0                         # seconds until the game starts; -1 while someone is not ready
    can_buy: bool = True

    def may_move(self, pid, body, use, level):
        """Whether a player may move this step: always, in the lobby."""
        return True

    def to_dict(self):
        return {"mode": self.mode, "alive": sorted(self.alive), "ready": sorted(self.ready),
                "countdown": round(self.countdown, 2)}

    @classmethod
    def from_dict(cls, data, teams=None):
        """The view in a snapshot; None if it is not one (it came off the network)."""
        try:
            return cls({int(p) for p in data["alive"]}, dict(teams or {}), {int(p) for p in data["ready"]},
                       float(data["countdown"]))
        except (KeyError, IndexError, TypeError, ValueError):
            return None


class LobbyRound:
    """The players waiting in the lobby map (see the module's description)."""

    def __init__(self, game):
        self.game = game
        self.ready = set()                      # ids of the players who are ready
        self.countdown = None                   # seconds until the game starts, while everyone is ready
        self.finished = False                   # everyone stayed ready for READY_TIME: start the game

    def view(self):
        players = self.game.players
        return LobbyView(set(players), {pid: s.team for pid, s in players.items()}, set(self.ready),
                         -1.0 if self.countdown is None else max(0.0, self.countdown))

    def can_buy(self):
        return True

    def sprites(self, clock):
        return []

    def update(self, dt):
        players = self.game.players
        if self.finished or not players or not all(pid in self.ready for pid in players):
            if not self.finished:
                self.countdown = None
            return
        self.countdown = READY_TIME if self.countdown is None else self.countdown - dt
        if self.countdown <= 0.0:
            self.finished = True

    def act(self, pid, wish, dt):
        """A press of the ready key marks the player ready, or not ready again. They move as they like."""
        if wish.ready and not self.finished:
            if pid in self.ready:
                self.ready.discard(pid)
            else:
                self.ready.add(pid)
        return wish

    def killed(self, pid):
        """Knocked out in the lobby: straight back at the next spawner."""
        self.game.respawn(self.game.players[pid])       # in place: sessions hold on to this PlayerState

    def joined(self, pid):
        pass                                    # (not ready: the countdown stops until they are)

    def left(self, pid):
        self.ready.discard(pid)

    def after_leaving(self):
        pass
