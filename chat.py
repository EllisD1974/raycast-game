"""In-game chat: lines the players type to each other, Y to everyone and U to their team only. No pygame.

A line goes to the host (a joiner sends {"type": "chat", "text", "team_only"}), which works out who hears it
(hearers): everyone, or with team_only just the sender's teammates. On a map whose mode has no teams a team line goes
to everyone, as there is no team to keep it to. The host sends each player who hears it (the sender too) a "chat"
message (ChatLine.to_dict), which they keep in their ChatLog for the HUD to show. Playing alone, a line is only shown
to its sender.

A line starting with / is a command instead (see commands.py): it is never said to anyone. The host runs it and
answers its sender alone with a system line (ChatLine.system), which has no name.

ChatInput is the line being typed, until Enter sends it or Esc forgets it; Tab completes a command to what
commands.suggestions lists for it.
"""
from collections import deque
from dataclasses import dataclass

from game import NO_TEAM, clean_name, same_team, shown_name

MAX_CHAT = 100                  # characters in one line
KEPT = 40                       # lines kept in a ChatLog (the oldest are forgotten)
SHOW_FOR = 10.0                 # seconds a line stays on screen (all the kept ones show while typing)
CHAT_BURST, CHAT_RATE = 5, 1.0  # a joiner may send this many lines at once, then this many a second


def clean_chat(text):
    """A chat line as it may be sent: printable characters only, trimmed, at most MAX_CHAT long ("" for anything that
    is not text)."""
    if not isinstance(text, str):
        return ""
    return "".join(c for c in text if c.isprintable()).strip()[:MAX_CHAT]


def hearers(teams, sender, team_only, has_teams):
    """The ids of the players who hear a line `sender` says: everyone in `teams` (id -> team), or with `team_only`, on
    a map that `has_teams`, those on the sender's team."""
    if not (team_only and has_teams):
        return set(teams)
    team = teams.get(sender)
    return {pid for pid, theirs in teams.items() if pid == sender or same_team(theirs, team)}


@dataclass
class ChatLine:
    """One line said: by whom (their id, name as shown and team), what, and whether only their team heard it."""
    sender: int
    name: str
    text: str
    team: int = NO_TEAM
    team_only: bool = False
    age: float = 0.0                            # seconds since it arrived
    system: bool = False                        # the game's answer to a command, not something a player said

    @classmethod
    def answer(cls, text):
        """A system line: what the game says back to a command."""
        return cls(-1, "", clean_chat(text) or "?", system=True)

    def to_dict(self):
        return {"type": "chat", "from": self.sender, "name": self.name, "text": self.text, "team": self.team,
                "team_only": self.team_only, "system": self.system}

    @classmethod
    def from_dict(cls, data):
        """The line in a "chat" message; None if it is not one (it came off the network)."""
        sender, team, text = data.get("from"), data.get("team"), clean_chat(data.get("text"))
        if not (type(sender) is int and type(team) is int and text):
            return None
        if data.get("system") is True:
            return cls.answer(text)
        return cls(sender, shown_name(clean_name(data.get("name")), sender), text, team,
                   data.get("team_only") is True)


class ChatLog:
    """The lines a player has been shown, newest last."""

    def __init__(self):
        self.lines = deque(maxlen=KEPT)

    def add(self, line):
        self.lines.append(line)

    def update(self, dt):
        for line in self.lines:
            line.age += dt

    def shown(self, everything=False):
        """The lines to show: the ones newer than SHOW_FOR, or with `everything` (while typing) all of them."""
        return [line for line in self.lines if everything or line.age < SHOW_FOR]


class ChatInput:
    """The line being typed: to everyone, or (team_only) to the player's team."""

    def __init__(self, team_only=False):
        self.team_only = team_only
        self.text = ""
        self.typed = None                       # while Tab steps through completions: the text they are for
        self.picked = None                      # and which of them is in the line now

    @property
    def base(self):
        """The text the suggestions are listed for: what was typed before Tab started stepping through them."""
        return self.text if self.typed is None else self.typed

    def type(self, text):
        """Add what was typed, leaving out what is not printable and what does not fit."""
        self.typed = self.picked = None
        for char in text:
            if char.isprintable() and len(self.text) < MAX_CHAT:
                self.text += char

    def erase(self):
        self.typed = self.picked = None
        self.text = self.text[:-1]

    def complete(self, options):
        """Tab: put the next of `options` (the whole lines the suggestions for `base` complete to) in the line. With
        only one, it is taken as typed, so the next Tab completes what comes after it."""
        if not options:
            return
        if len(options) == 1:
            self.text, self.typed, self.picked = options[0][:MAX_CHAT], None, None
            return
        self.typed = self.base
        self.picked = 0 if self.picked is None else (self.picked + 1) % len(options)
        self.text = options[self.picked][:MAX_CHAT]
