"""Chat commands: a chat line starting with / is not said to anyone but run as a command. No pygame.

    /help [command]         the commands' names; with one, how it is typed and what it does
    /give <gun>             one of the map's guns (or melee weapons), as if picked up
    /give <throwable> [n]   that many more of a throwable, past what the map lets a player carry (with none, up to it)
    /give ammo [amount]     that many spare rounds for the gun in hand; with no amount, every gun's ammo full
    /give money <amount>    that much more money (up to the most a player may have)
    /give score <amount>    that much more score
    /give health <amount>   that much more health (up to the player's most; taking it away leaves at least 1)
                            any /give may end with players' names: they get it instead of whoever typed it
    /heal                   full health (in zombies, a downed player gets up)
    /god                    nothing hurts the player; again, it does
    /speed <times>          walk that many times as fast as usual (1 is usual)
    /pos                    where the player is, as /tp takes it
    /tp <x> <y> [floor]     move to that spot (floors count from 0; without one, the floor they are on)
    /tp forward <cells>     move that far the way the player faces, on their floor (below 0: backward)
    /round <number>         zombies: start that round at once
    /spawn [count] <enemy>  zombies: that many enemies of that kind (1 without a count) in front of the player
    /powerup <power-up>     zombies: as if a power-up was picked up (max_ammo, insta_kill, ...)

Commands change the game, so they run where it is: on the host (run_command), which answers the player with lines
only they are shown (chat.ChatLine with system set). Playing alone and hosting, the player may use them; the host
turns down a joiner's, so nobody cheats in someone else's game.

While a command is typed, suggestions(text, level) lists what it may go on to be, for the HUD to show under the line
and Tab to complete it to (chat.ChatInput.complete).
"""
import math
import re

from game import shown_name
from mapfile import MAX_CARRY, MAX_MONEY,POWER_UP_LABELS, POWER_UPS
from physics import can_stand, spawn_at
from zombies import ZombieRound, enemy_kinds

COMMANDS = {                            # name -> (how it is typed, what it does)
    "help": ("/help [command]", "names the commands, or says what one does"),
    "give": ("/give <gun | throwable | ammo | money | score | health> [amount] [players]",
             "gives you (or the players named) a gun, that many of a throwable (none: as many as can be carried), "
             "or that much of the rest"),
    "heal": ("/heal", "full health"),
    "god": ("/god", "nothing hurts you (again: it does)"),
    "speed": ("/speed <times>", "walk that many times as fast (1 is usual)"),
    "pos": ("/pos", "where you are"),
    "tp": ("/tp <x> <y> [floor] | /tp forward <cells>",
           "move there (floors count from 0), or that far the way you face"),
    "round": ("/round <number>", "zombies: start that round now"),
    "spawn": ("/spawn [count] <enemy>", "zombies: enemies in front of you"),
    "powerup": ("/powerup <power-up>", "zombies: as if picked up"),
}
NO_ARGUMENTS = ("heal", "god", "pos")
AMOUNTS = ("money", "score", "health")  # /give takes an amount after these
MAX_AMOUNT = 1e9                        # the most money, score, health or ammo one /give hands out (or takes away)
SPEEDS = (0.1, 5.0)                     # the slowest and fastest /speed
MAX_ROUND = 1000
MAX_SPAWN = 1000                        # the most enemies one /spawn brings in
SPAWN_AHEAD = (2.0, 1.5, 1.0)           # how far in front of the player /spawn tries to put them, cells (nearer if
                                        # something is in the way; at the enemy spawn points if all are)


def is_command(text):
    return isinstance(text, str) and text.lstrip().startswith("/")


def split(text):
    """(command name in lower case, the rest of the line) of a command line."""
    name, _, rest = text.strip()[1:].partition(" ")
    return name.lower(), rest.strip()


def number(word):
    """`word` as a finite number, else None."""
    try:
        value = float(word)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def by_name(things, name, name_of=lambda thing: thing.name):
    """The one of `things` called `name` (any case), else the only one whose name starts with it, else None."""
    name = name.strip().lower()
    if not name:
        return None
    exact = [thing for thing in things if name_of(thing).lower() == name]
    if exact:
        return exact[0]
    starting = [thing for thing in things if name_of(thing).lower().startswith(name)]
    return starting[0] if len(starting) == 1 else None


def find_gun(level, name):
    """The map's gun called `name` (any case), else the only one whose name starts with it, else None."""
    return by_name(level.guns, name)


def power_up_named(name):
    """The power-up (one of POWER_UPS) called `name`: as it is kept ("max_ammo") or shown ("Max ammo"), any case,
    spaces and dashes for underscores; or the only one it starts. None for none."""
    key = re.sub(r"[\s-]+", "_", name.strip().lower())
    return by_name(POWER_UPS, key, str) or by_name(POWER_UPS, name, POWER_UP_LABELS.get)


# ------------------------------------------------------------------ what can be typed next

def give_options(level):
    """What /give can hand out on `level`: ammo, money, score, health and each of its guns and throwables by name."""
    if level is None:
        return ["ammo", *AMOUNTS]
    return ["ammo", *AMOUNTS, *(gun.name for gun in level.guns), *(t.name for t in level.throwables)]


def suggestions(text, level, players=()):
    """[(completion, label)] for a command line being typed: `completion` is the whole line Tab makes it (None for a
    hint that only shows what goes next), `label` what the HUD shows. [] for a line that is not a command. `players`
    are the players' names a /give may end with."""
    if not is_command(text):
        return []
    body = text.lstrip()[1:]
    if " " not in body:                     # still typing the command's name
        return [(f"/{name}" + ("" if name in NO_ARGUMENTS else " "), usage)
                for name, (usage, _) in COMMANDS.items() if name.startswith(body.lower())]
    name, rest = body.split(" ", 1)
    name, rest = name.lower(), rest.lstrip()
    if name == "give":
        return give_suggestions(rest, level, players)
    if name == "help":
        return [(f"/help {other}", usage) for other, (usage, _) in COMMANDS.items() if other.startswith(rest.lower())]
    if name == "spawn":
        count = re.match(r"\d+\s+", rest)
        count = count.group(0) if count else ""
        typed = rest[len(count):].lower()
        kinds = [kind.name for kind in enemy_kinds(level)] if level is not None else []
        return ([(f"/spawn {count}{kind}", kind) for kind in kinds if kind.lower().startswith(typed)]
                or [(None, COMMANDS["spawn"][0])])
    if name == "tp" and "forward".startswith(rest.lower()) and rest:
        return [("/tp forward ", "/tp forward <cells>")]
    if name == "tp" and rest.lower().startswith("forward"):
        return [(None, "/tp forward <cells>")]
    if name == "powerup":
        return ([(f"/powerup {kind}", f"{kind}  ({POWER_UP_LABELS[kind]})") for kind in POWER_UPS
                 if kind.startswith(rest.lower())] or [(None, COMMANDS["powerup"][0])])
    if name in COMMANDS and name not in NO_ARGUMENTS:
        return [(None, COMMANDS[name][0])]
    return []


def give_suggestions(rest, level, players=()):
    low = rest.lower()
    labels = {"ammo": "ammo [amount]", **{kind: f"{kind} <amount>" for kind in AMOUNTS}}
    named = [option for option in give_options(level) if low.startswith(option.lower() + " ")]
    if not named:
        return [(f"/give {option}" + (" " if option in labels else ""), labels.get(option, option))
                for option in give_options(level) if option.lower().startswith(low)]
    option = max(named, key=len)            # (what is being given: the longest name the line starts with)
    head, tail = rest[:len(option)], rest[len(option):].lstrip()
    gun = level is not None and option in (g.name for g in level.guns)
    if option in AMOUNTS:
        hint = f"/give {option} <amount> [players]"
    elif option == "ammo":
        hint = "/give ammo [amount] [players]  (no amount: every gun full)"
    elif gun:
        hint = f"/give {option} [players]"
    else:
        hint = f"/give {option} [how many] [players]  (none: as many as can be carried)"
    amount = re.match(r"(\S+)\s+", tail)
    if amount and not gun and number(amount.group(1)) is not None:
        head, tail = f"{head} {amount.group(1)}", tail[amount.end():]
    elif option in AMOUNTS:
        return [(None, hint)]               # (the amount comes before any players)
    done, partial = names_typed(tail, players)
    start = f"/give {head} " + "".join(f"{name} " for name in done)
    return [(None, hint)] + [(f"{start}{name} ", name) for name in players
                             if name.lower().startswith(partial.lower()) and name not in done]


def names_typed(text, players):
    """([the players' names typed in full, each followed by a space], what is typed after them) of the end of a
    /give line."""
    done = []
    while True:
        text = text.lstrip()
        name = next((name for name in sorted(players, key=len, reverse=True)
                     if text.lower().startswith(name.lower() + " ")), None)
        if name is None:
            return done, text
        done.append(name)
        text = text[len(name):]


# ------------------------------------------------------------------ running them

def run_command(game, pid, text):
    """Run a command line for player `pid` of `game` (a game.Game); returns what to tell them (a line, or a list of
    them)."""
    name, rest = split(text)
    state = game.players.get(pid)
    if state is None:
        return "You are not in the game"
    if name in COMMANDS:
        return RUN[name](game, pid, state, rest)
    if not name:
        return command_help(game, pid, state, "")
    return f"No command /{name} (/help lists them)"


def command_help(game, pid, state, rest):
    """Every command's name, or with one named (with or without its /), how it is typed and what it does."""
    if not rest:
        return [" ".join(f"/{name}" for name in COMMANDS), "/help <command> says what one does"]
    name = rest.lstrip("/").split()[0].lower()
    if name not in COMMANDS:
        return f"No command /{name} (/help lists them)"
    usage, what = COMMANDS[name]
    return [usage, what[0].upper() + what[1:]]


def command_give(game, pid, state, rest):
    """/give <what> [amount] [players]: `what` is ammo, money, score, health or one of the map's guns or throwables
    (whose names may have spaces: the longest start of the line naming one that the rest makes sense after). The
    players named get it (as shown, any case, or the start of only one's name), else whoever typed it."""
    words = rest.split()
    if not words:
        return f"Usage: {COMMANDS['give'][0]}"
    first = words[0].lower()
    if first == "ammo" or first in AMOUNTS:
        found = [(first, None, 1)]
    else:
        found = []
        for end in range(len(words), 0, -1):
            name = " ".join(words[:end])
            gun, thrown = find_gun(game.level, name), by_name(game.level.throwables, name)
            if gun is not None:
                found.append(("gun", gun, end))
            elif thrown is not None:
                found.append(("throwable", thrown, end))
    if not found:
        return f"This map has no gun or throwable called {rest}"
    trouble = None                          # (what was wrong with the longest name, if none of them works)
    for kind, thing, end in found:
        after, amount = words[end:], None
        if kind != "gun" and after and number(after[0]) is not None:
            amount, after = after[0], after[1:]
        if kind in AMOUNTS and amount is None:
            trouble = trouble or f"Usage: /give {kind} <amount> [players]"
            continue
        targets = players_named(game, after) if after else [pid]
        if targets is None:
            trouble = trouble or f"No player called {' '.join(after)}"
            continue
        said = [give_one(game.players[target], Who(game, target, pid), kind, thing, amount) for target in targets]
        return said[0] if len(said) == 1 else said
    return trouble


def players_named(game, words):
    """The ids of the players `words` names one after another (names may have spaces), each once; None unless they
    all name one."""
    if not words:
        return []
    shown = [(pid, shown_name(state.name, pid)) for pid, state in game.players.items()]
    for end in range(len(words), 0, -1):    # (the longest name first)
        found = by_name(shown, " ".join(words[:end]), lambda entry: entry[1])
        after = players_named(game, words[end:]) if found is not None else None
        if after is not None:
            return [found[0]] + [pid for pid in after if pid != found[0]]
    return None


class Who:
    """How a /give's answer speaks of the player given to: as "you" to whoever typed it, else by name."""

    def __init__(self, game, target, typer):
        mine, name = target == typer, shown_name(game.players[target].name, target)
        self.name = "you" if mine else name
        self.has = "You have" if mine else f"{name} has"
        self.is_ = "You are" if mine else f"{name} is"
        self.their = "your" if mine else f"{name}'s"
        self.can = "you can" if mine else "they can"


def give_one(state, who, kind, thing, word):
    """Give a player (`state`, spoken of as `who`) what a /give names: a `kind`, the gun or throwable `thing` for those,
    `word` its amount (None for none). Returns what to tell whoever typed it."""
    if kind == "ammo":
        return give_ammo(state, word, who)
    if kind == "gun":
        state.inventory.give_gun(thing)
        return f"Gave {who.name} the {thing.name}"
    if kind == "throwable":
        carried = state.inventory.throwables
        if word is None:                    # (as many as the map lets a player carry)
            full = not state.inventory.add_throwable(thing, thing.max_carry)
            return f"{who.has} {carried.get(thing.name, 0)} {thing.name}" + (
                f" (the most {who.can} carry)" if full else "")
        wanted = carried.get(thing.name, 0) + max(0, int(min(number(word), MAX_AMOUNT)))
        if wanted:                          # (that many, past the map's most carried: up to MAX_CARRY)
            carried[thing.name] = min(wanted, MAX_CARRY)
        return f"{who.has} {carried.get(thing.name, 0)} {thing.name}" + (
            f" ({MAX_CARRY} is the most anyone can carry)" if wanted > MAX_CARRY else "")
    amount = max(-MAX_AMOUNT, min(MAX_AMOUNT, number(word)))
    if kind == "money":
        state.stats.money = max(0.0, min(MAX_MONEY, state.stats.money + amount))
        return f"{who.has} ${state.stats.money:g}"
    if kind == "health":
        if not state.alive:
            return f"{who.is_} out of the round"
        stats = state.stats                 # (taking it all away would knock them out without the game knowing)
        stats.health = max(min(1.0, stats.health), min(stats.max_health, stats.health + amount))
        return f"{who.has} {stats.health:g} health"
    state.stats.score += amount
    return f"{who.has} {state.stats.score:g} pts"


def give_ammo(state, word, who):
    """/give ammo: with no amount every gun carried is full (magazines and spare rounds, Inventory.refill); with one,
    that many more spare rounds for the gun in hand."""
    inventory = state.inventory
    if word is None:
        if not inventory.guns:
            return f"{who.has} no guns"
        inventory.refill()
        return f"Full ammo for every gun of {who.their}" if who.name != "you" else "Full ammo for every gun"
    amount = number(word)
    if amount is None or amount < 1:
        return "Usage: /give ammo [amount] [players]  (a number of rounds, 1 or more)"
    held = inventory.current()
    if held is None or held.gun.melee:
        return f"Nothing in {who.their} hands takes ammo"
    inventory.add_ammo(held.gun.ammo, int(min(amount, MAX_AMOUNT)))
    return f"{held.reserve} spare rounds for {who.their} {held.gun.name}"


def command_heal(game, pid, state, rest):
    if not state.alive:
        return "You are out of the round"
    if isinstance(game.round, ZombieRound) and pid in game.round.downed:
        game.round.revive(pid)              # (back up, as a teammate's revive does)
    state.stats.health = state.stats.max_health
    return f"You have {state.stats.health:g} health"


def command_god(game, pid, state, rest):
    state.god = not state.god
    return "God mode on: nothing hurts you" if state.god else "God mode off"


def command_speed(game, pid, state, rest):
    if not rest:
        return f"You walk at {state.speed:g}x (/speed <times> changes it)"
    times = number(rest)
    if times is None or times <= 0:
        return f"Usage: {COMMANDS['speed'][0]}  (1 is usual)"
    state.speed = max(SPEEDS[0], min(SPEEDS[1], times))
    return f"You walk at {state.speed:g}x"


def command_pos(game, pid, state, rest):
    body = state.body
    return f"x {body.x:.2f}  y {body.y:.2f}  floor {body.span}  facing {math.degrees(body.angle) % 360:.0f} degrees"


def command_tp(game, pid, state, rest):
    words = rest.split()
    body = state.body
    if words and words[0].lower() == "forward":
        cells = number(words[1]) if len(words) == 2 else None
        if cells is None:
            return "Usage: /tp forward <cells>"
        x, y = body.x + math.cos(body.angle) * cells, body.y + math.sin(body.angle) * cells
        return teleport(game, state, x, y, body.span, f"{x:.2f}", f"{y:.2f}")
    spot = [number(word) for word in words]
    if len(words) not in (2, 3) or None in spot or (len(spot) == 3 and spot[2] != int(spot[2])):
        return f"Usage: {COMMANDS['tp'][0]}"
    return teleport(game, state, spot[0], spot[1], int(spot[2]) if len(spot) == 3 else body.span,
                    f"{spot[0]:g}", f"{spot[1]:g}")


def teleport(game, state, x, y, floor, shown_x, shown_y):
    """Move the player to (x, y) on `floor` (standing on its floor there), or say why not (`shown_x`, `shown_y`: the
    spot as the answer writes it)."""
    world, body = game.world.for_team(state.team), state.body
    if not (0 <= x < world.width and 0 <= y < world.height):
        return f"That is off the map (it is {world.width} by {world.height})"
    if not 0 <= floor < world.floors:
        return f"This map's floors are 0 to {world.floors - 1}"
    there = spawn_at(world, x, y, floor, body.angle)
    if not can_stand(world, there.x, there.y, there.z, there.span, height=body.height):
        return f"Something is in the way at x {shown_x} y {shown_y}"
    body.x, body.y, body.z, body.span = there.x, there.y, there.z, there.span
    body.vx = body.vy = body.vz = 0.0
    body.on_ground = True
    return f"Moved to x {shown_x}  y {shown_y}  floor {there.span}"


def zombie_round(game):
    """The zombies round being played, else None."""
    return game.round if isinstance(game.round, ZombieRound) else None


def command_round(game, pid, state, rest):
    round_ = zombie_round(game)
    if round_ is None:
        return "Rounds are only in zombies"
    if not rest:
        return f"Round {round_.number} (/round <number> starts another)"
    wanted = number(rest)
    if wanted is None or wanted != int(wanted) or not 1 <= wanted <= MAX_ROUND:
        return f"Usage: {COMMANDS['round'][0]}  (1 to {MAX_ROUND})"
    if round_.phase == "over":
        return "The game is over: a new one starts in a moment"
    round_.go_to_round(int(wanted))
    return f"Round {round_.number} started"


def command_spawn(game, pid, state, rest):
    round_ = zombie_round(game)
    if round_ is None:
        return "Enemies are only in zombies"
    count, name = 1, rest
    first, _, after = rest.partition(" ")
    if first.isdigit():
        count, name = int(first), after.strip()
    kinds = enemy_kinds(game.level)
    kind = by_name(kinds, name)
    if kind is None or count < 1:
        known = ", ".join(k.name for k in kinds)
        return f"Usage: {COMMANDS['spawn'][0]}  (enemies here: {known})"
    if round_.phase == "over":
        return "The game is over: a new one starts in a moment"
    count = min(count, MAX_SPAWN)
    x, y, span, angle = spawn_spot(game, state, kind) or (None,) * 4
    if x is None:
        return "There is no room in front of you, and no enemy spawn point"
    for _ in range(count):
        round_.add_enemy(kinds.index(kind), x, y, span, angle)
    waiting = " (they wait for the round to start)" if round_.phase != "live" else ""
    return f"Spawned {count} {kind.name}{waiting}"


def spawn_spot(game, state, kind):
    """(x, y, floor, angle) for /spawn to put enemies of `kind`: a little in front of the player facing them, nearer
    if something is in the way, else the first enemy spawn point in use; None if there is neither."""
    world, body = game.world, state.body
    for ahead in SPAWN_AHEAD:
        x, y = body.x + math.cos(body.angle) * ahead, body.y + math.sin(body.angle) * ahead
        if not (0 <= x < world.width and 0 <= y < world.height):
            continue
        there = spawn_at(world, x, y, body.span, body.angle + math.pi)
        if abs(there.z - body.z) <= 1.0 and can_stand(world, there.x, there.y, there.z, there.span, height=kind.height):
            return there.x, there.y, there.span, there.angle
    places = game.round.spawners()
    return (places[0].x, places[0].y, places[0].span, places[0].angle) if places else None


def command_powerup(game, pid, state, rest):
    round_ = zombie_round(game)
    if round_ is None:
        return "Power-ups are only in zombies"
    kind = power_up_named(rest)
    if kind is None:
        return f"Usage: {COMMANDS['powerup'][0]}  ({', '.join(POWER_UPS)})"
    round_.power_up(kind)
    return f"Power-up: {POWER_UP_LABELS[kind]}"


RUN = {"help": command_help, "give": command_give, "heal": command_heal, "god": command_god, "speed": command_speed,
       "pos": command_pos, "tp": command_tp, "round": command_round, "spawn": command_spawn, "powerup": command_powerup}
