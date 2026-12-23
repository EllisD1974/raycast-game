"""Items in the world while the game runs: touching them, picking them up, bringing them back.

The map stores Entity records (mapfile.py). Entities turns those into running items for one World:
it knows which are present, when the ones that respawn come back, and applies what a pickup gives
the player (PlayerStats). No pygame: main.py draws the sprites and the HUD.
"""
import math
import random
from dataclasses import dataclass, field

from constants import PLAYER_HEIGHT
from mapfile import EFFECT_LABELS, MAX_MONEY, MAX_REPEAT_LEVEL, PERKS, wall_facing
from mopowa import glow_sprites, picture_color

TOUCH_RADIUS = 0.45             # how close (in cells, on the map) the player must get to an item
BUY_REACH = 1.0                 # how close they must be to buy one that is for sale (it may hang on a wall)
MAX_HEALTH = 100.0
BOX_GUN_SIZE = PLAYER_HEIGHT    # a mystery box's gun is drawn at the scale of the players (its Held (side) picture)
BOX_RISE = 0.15                 # how far above the box's top the middle of its gun rises while it spins
BOX_FLIPS = 12.0                # pictures a second a spinning box goes through at first (slowing to a fifth of it)


@dataclass
class PlayerStats:
    """What pickups change. (Position and movement live in physics.Player.)"""
    score: float = 0
    health: float = MAX_HEALTH
    max_health: float = MAX_HEALTH
    money: float = 0
    perks: dict = field(default_factory=dict)       # perk (mapfile.PERKS) -> its amount (see give_perk)


@dataclass
class Item:
    """One running entity: the map record plus whether it is there right now."""
    entity: object
    z: float                    # height of the sprite's bottom
    present: bool = True
    back_at: float = None       # clock time a respawning item comes back
    touching: set = field(default_factory=set)   # who is on it (a persistent item waits for them to step off)
    box_gun: str = ""           # a mystery box: the gun it chose ("" while it is not spinning or showing one)
    box_owner: object = None    # ... who paid for the spin (only they may take the gun)
    box_ready_at: float = 0.0   # ... clock time it stops spinning and shows box_gun
    box_gone_at: float = 0.0    # ... clock time box_gun is gone if nobody took it

    def box_ready(self, clock):
        """A mystery box showing the gun it chose, waiting for it to be taken."""
        return bool(self.box_gun) and clock >= self.box_ready_at


def describe(entity):
    """Short text for the HUD when the item is picked up."""
    amount = f"{entity.amount:g}"
    if entity.effect == "score":
        return f"+{amount} score"
    if entity.effect == "health":
        return f"+{amount} health"
    if entity.effect == "money":
        return f"+${amount}"
    if entity.effect == "item":
        return f"+{amount} {entity.item or 'Item'}"
    if entity.effect == "gun":
        return f"Picked up {entity.gun or 'a gun'}"
    if entity.effect == "ammo":
        return f"+{amount} {entity.ammo or 'Bullet'} ammo"
    if entity.effect == "throwable":
        return f"+{amount} {entity.item or 'throwable'}"
    if entity.effect == "counter":
        return f"{entity.counter or 'Counter'} {entity.amount:+g}"
    if entity.effect == "next_round":
        return "Next round!"
    return "Picked up"


def offer_text(entity):
    """What an item for sale gives, for "E: buy ..." beside it."""
    amount = f"{entity.amount:g}"
    return {"score": f"{amount} score", "health": f"{amount} health", "money": f"${amount}", "item": f"{amount} {entity.item or 'Item'}",
            "gun": entity.gun or "a gun", "ammo": f"{amount} {entity.ammo or 'Bullet'} ammo",
            "throwable": f"{amount} {entity.item or 'throwable'}",
            "next_round": "the next round"}.get(entity.effect, "it")


def give_perk(stats, perk, amount):
    """`stats` get `perk` (one of mapfile.PERKS): juggernaut raises their max health (and health) by `amount`;
    quick_revive keeps `amount`, how many times as fast they revive others (see zombies.ZombieRound.revive_step) and
    gets them up by themselves (see zombies.ZombieRound.killed and game.Game.hurt); double_tap keeps `amount`, how
    many times as fast their guns fire, and fast_hands how many times as fast they reload (see
    game.Game.move_player)."""
    if perk in stats.perks:
        return
    stats.perks[perk] = amount
    if perk == "juggernaut":
        stats.max_health += amount
        stats.health += amount


def lose_perks(stats):
    """`stats` lose every perk they have (going down): juggernaut's extra health goes with it."""
    stats.max_health = max(1.0, stats.max_health - stats.perks.get("juggernaut", 0.0))
    stats.health = min(stats.health, stats.max_health)
    stats.perks.clear()


def perk_line(entity, stats=None):
    """(the HUD's line beside a perk dispenser, its price): what it gives, or that the player has it already (then
    at an infinite price, so the line is dim)."""
    name = EFFECT_LABELS[entity.effect]
    if stats is not None and entity.effect in stats.perks:
        return f"You have {name}", math.inf
    return f"E: buy {name}" + (f" for ${entity.price:g}" if entity.price > 0 else ""), entity.price


def punch_level(entity, state):
    """The level the mo-powa-baby o punch would take the gun of GunState `state` to, or None if it cannot go up."""
    level = state.powa_level + 1
    most = MAX_REPEAT_LEVEL if entity.punch_repeat and entity.punch_levels else 1 + len(entity.punch_levels)
    return level if level <= most else None


def punch_step(entity, level):
    """The mapfile.PunchLevel that takes a gun to `level` (2 and up): its own, or past the last, the last (when it
    repeats)."""
    return entity.punch_levels[min(level, len(entity.punch_levels) + 1) - 2]


def punch_price(entity, level):
    """What the mo-powa-baby o punch costs to take a gun to `level`: its price, then each level's own."""
    return entity.price if level <= 1 else punch_step(entity, level).price


def punch_line(entity, inventory=None):
    """(the HUD's line beside the mo-powa-baby o punch, its price): what it would punch, or why it cannot (then at an
    infinite price, so the line is dim)."""
    state = inventory.current() if inventory is not None else None
    if state is None:
        return "Mo-powa-baby o punch: hold a gun to punch", math.inf
    level = punch_level(entity, state)
    if level is None:
        return f"Your {state.gun.name} already has {'all the ' if state.powa_level > 1 else ''}mo-powa", math.inf
    cost = punch_price(entity, level)
    price = f" for ${cost:g}" if cost > 0 else ""
    if entity.punch_levels:
        return f"E: mo-powa level {level} for your {state.gun.name}{price}", cost
    return f"E: mo-powa-baby o punch your {state.gun.name}{price}", cost


class Entities:
    def __init__(self, level, world):
        self.clock = 0.0
        self.items = []
        self.picked = []                                    # (who, Entity) picked up or bought, until taken
        self.guns = {g.name: g for g in level.guns}          # what a "gun" or "ammo" pickup refers to
        self.throwables = {t.name: t for t in level.throwables}     # ... and a "throwable" one
        self.random = random.Random()                        # what a mystery box chooses
        self.glow_for = lambda gun: level.glow_of(gun, True)  # the glow a gun has once punched
        self.own_glow = level.own_glow                         # ... and the one a punch level names
        self.item_glow = level.item_glow                     # the glow an item in the map has
        self.item_color = level.item_color                   # ... and what its picture's colors come from
        self.gun_glow = level.glow_of                        # ... and a gun's own (over a mystery box)
        for e in level.entities:
            cx, cy = math.floor(e.x), math.floor(e.y)
            if e.span >= world.floors or not (0 <= cx < world.width and 0 <= cy < world.height):
                continue
            wall_top = level.wall_top_at(cx, cy, e.span)
            if wall_top is not None:                    # standing on top of a wall
                self.items.append(Item(e, wall_top + e.lift + e.elevation))
            elif world.span_on[e.span, cy, cx]:
                self.items.append(Item(e, world.floor_of(e.span, e.x, e.y) + e.lift + e.elevation))

    def sprites(self, viewer_angle=None):
        """(x, y, z, size, tile, spin, alpha, glow) of every item that is there, for the renderer. Animations are
        applied here: a float adds a bob to the height, a rotate sets the spin angle in radians. An item hung on
        a wall also carries the way it faces (and None for its colors), so it is drawn flat against the wall, and
        one whose picture is several atlas tiles carries (across, down) after that. An item is drawn in its own
        colors (Level.item_color), and one with a glow effect (Level.item_glow) is lit by it, with its halo behind it
        as seen from `viewer_angle`."""
        out = []
        for item in self.items:
            if not item.present or not item.entity.shown:
                continue
            e = item.entity
            z, spin = item.z, 0.0
            # (a phase from the position keeps neighboring items from moving in lockstep)
            phase = (e.x * 7.13 + e.y * 3.71) % 1.0
            for a in e.animations:
                t = (self.clock * a.speed + phase) * math.tau
                if a.kind == "float":
                    z += a.amount * (1.0 + math.sin(t))     # 0 .. 2*amount above its rest height
                elif a.kind == "rotate":
                    spin += t
            sprite = (e.x, e.y, z, e.size, e.tile, spin, 1.0, 1.0 if e.light else 0.0)   # (an item with a light glows)
            if e.wall or (e.tiles_across, e.tiles_down) != (1, 1):
                sprite += (None, wall_facing(e.wall) if e.wall else None)
            if (e.tiles_across, e.tiles_down) != (1, 1):
                sprite += ((e.tiles_across, e.tiles_down),)
            glow, color = self.item_glow(e), picture_color(self.item_color(e))
            if glow is not None or color is not None:
                out += glow_sprites(sprite, glow, viewer_angle, self.clock, color)
            else:
                out.append(sprite)
        for item in self.items:
            if item.present and item.box_gun:
                out += self.box_sprite(item, viewer_angle)
        return out

    def box_choices(self, entity):
        """The names of the guns a mystery box can give, as far as the map has them."""
        return [name for name in (entity.box_guns or self.guns) if name in self.guns]

    def box_sprite(self, item, viewer_angle=None):
        """[] or [sprite] of the gun above a mystery box: while it spins the pictures of the guns it can give, one
        after another and slowing down, rising out of the box; then the gun it chose, bobbing until it is taken."""
        e = item.entity
        spin_time = max(e.box_spin, 1e-6)
        elapsed = spin_time - max(0.0, item.box_ready_at - self.clock)
        if item.box_ready(self.clock):
            name = item.box_gun
            rise = BOX_RISE * (1.0 + 0.3 * math.sin(self.clock * math.tau * 0.5))
        else:
            choices = self.box_choices(e) or [item.box_gun]
            flips = BOX_FLIPS * (elapsed - 0.4 * elapsed * elapsed / spin_time)    # (12 a second down to 2.4)
            name = choices[int(flips) % len(choices)]
            rise = BOX_RISE * min(1.0, elapsed / spin_time)
        gun = self.guns.get(name)
        if gun is None:
            return []
        tile = gun.held_tile if gun.held_tile >= 0 else gun.tile
        top = item.z + e.size
        sprite = (e.x, e.y, top + rise - BOX_GUN_SIZE / 2, BOX_GUN_SIZE, tile, 0.0, 1.0, 1.0)
        glow, color = self.gun_glow(gun), picture_color(gun)
        if glow is None and color is None:
            return [sprite]
        return glow_sprites(sprite, glow, viewer_angle, self.clock, color)

    @staticmethod
    def _touched(item, player, reach=TOUCH_RADIUS):
        e = item.entity
        if math.hypot(player.x - e.x, player.y - e.y) > reach:
            return False
        top = player.z + getattr(player, "height", PLAYER_HEIGHT)
        return player.z < item.z + e.size and top > item.z      # the heights overlap

    def usable(self, item, who=None):
        """Whether `who` can use `item` with the use key: buy it (for sale), pick it up (Entity.use_key), spin it (a mystery box that is not
        spinning or showing a gun) or take the gun it shows (theirs, after they paid for the spin)."""
        e = item.entity
        if not item.present or e.mode == "scenery":
            return False
        if e.effect == "box":
            return not item.box_gun or (item.box_ready(self.clock) and item.box_owner == who)
        return e.price > 0 or e.use_key or e.effect == "punch" or e.effect in PERKS

    def offer(self, player, who=None):
        """The nearest item `player` (`who`) stands close enough to use with the use key (see usable), or None."""
        near = [item for item in self.items if self.usable(item, who) and self._touched(item, player, BUY_REACH)]
        return min(near, key=lambda i: math.hypot(player.x - i.entity.x, player.y - i.entity.y), default=None)

    def offer_line(self, item, inventory=None, stats=None):
        """(what pressing the use key by `item` does, what it costs) for the HUD: "E: take Shotgun", "E: buy ..."
        (`inventory` and `stats`: the player's, for what the mo-powa-baby o punch would punch and the perks they
        have)."""
        e = item.entity
        if e.effect == "punch":
            return punch_line(e, inventory)
        if e.effect in PERKS:
            return perk_line(e, stats)
        if e.effect == "box" and item.box_gun:
            return f"E: take {item.box_gun}", 0.0
        if e.effect == "box":
            return "E: spin the mystery box" + (f" for ${e.price:g}" if e.price > 0 else ""), e.price
        if e.price <= 0:
            return f"E: pick up {offer_text(e)}", 0.0
        return f"E: buy {offer_text(e)} for ${e.price:g}", e.price

    def buy(self, player, stats, inventory=None, who=None):
        """`player` (`who`) pressed the use key: buy the item for sale beside them if they have the money, spin the
        mystery box beside them or take the gun it shows them. Returns the message to show them (None when there
        is nothing to use there)."""
        item = self.offer(player, who)
        if item is None:
            return None
        e = item.entity
        if e.effect == "box":
            return self._use_box(item, stats, inventory, who)
        if e.effect == "punch":
            return self._use_punch(item, stats, inventory, who)
        if e.effect in PERKS:
            return self._use_perk(item, stats, who)
        if stats.money < e.price:
            return f"Not enough money for {offer_text(e)} (${e.price:g})"
        stats.money -= e.price
        self._apply(e, stats, inventory, self.guns, self.throwables)
        self.picked.append((who, e))
        if e.mode == "once":
            item.present = False
        elif e.mode == "respawn":
            item.present, item.back_at = False, self.clock + e.respawn
        return f"Bought {offer_text(e)} for ${e.price:g}" if e.price > 0 else describe(e)

    def _use_box(self, item, stats, inventory, who):
        """The use key by a mystery box: take the gun it shows, or pay for a spin and choose the gun."""
        e = item.entity
        if item.box_gun:
            gun = self.guns.get(item.box_gun)
            item.box_gun, item.box_owner = "", None
            if gun is None or inventory is None:
                return None
            state = inventory.give_gun(gun)
            inventory.equipped = inventory.guns.index(state)        # (in their hands at once)
            return f"Took {gun.name}"
        choices = self.box_choices(e)
        if not choices:
            return "The mystery box has no guns to give"
        if stats.money < e.price:
            return f"Not enough money to spin the mystery box (${e.price:g})"
        stats.money -= e.price
        new = [name for name in choices if inventory is None or inventory.find_gun(name) is None]
        item.box_gun, item.box_owner = self.random.choice(new or choices), who
        item.box_ready_at = self.clock + e.box_spin
        item.box_gone_at = item.box_ready_at + e.box_wait
        self.picked.append((who, e))
        return "Spinning the mystery box" + (f" for ${e.price:g}" if e.price > 0 else "")

    def _use_punch(self, item, stats, inventory, who):
        """The use key by the mo-powa-baby o punch: pay and punch the gun in the player's hands."""
        e = item.entity
        state = inventory.current() if inventory is not None else None
        if state is None:
            return "Hold the gun to punch with mo-powa"
        level = punch_level(e, state)
        base = self.guns.get(state.gun.name)
        if level is None or (level > 1 and base is None):
            return f"Your {state.gun.name} already has {'all the ' if state.powa_level > 1 else ''}mo-powa, baby"
        cost = punch_price(e, level)
        if stats.money < cost:
            return f"Not enough money for the mo-powa-baby o punch (${cost:g})"
        stats.money -= cost
        if level == 1:
            inventory.punch(self.glow_for(state.gun))
        else:
            step = punch_step(e, level)
            inventory.punch(self.own_glow(step.glow) if step.glow else None, base, step)
        self.picked.append((who, e))
        paid = f" for ${cost:g}" if cost > 0 else ""
        if e.punch_levels:
            return f"Mo-powa, baby! Your {state.gun.name} is at level {level}" + paid
        return f"Mo-powa, baby! Your {state.gun.name} is punched" + paid

    def _use_perk(self, item, stats, who):
        """The use key by a perk dispenser: pay and get its perk, unless the player has it already."""
        e = item.entity
        name = EFFECT_LABELS[e.effect]
        if e.effect in stats.perks:
            return f"You already have {name}"
        if stats.money < e.price:
            return f"Not enough money for {name} (${e.price:g})"
        stats.money -= e.price
        give_perk(stats, e.effect, e.amount)
        self.picked.append((who, e))
        return f"Got {name}" + (f" for ${e.price:g}" if e.price > 0 else "")

    def box_states(self):
        """{item index: [gun, seconds until it stops spinning, seconds until the gun is gone, owner]} of the mystery
        boxes spinning or showing a gun, for a host to send its joiners (whose clocks are not its own)."""
        return {str(i): [item.box_gun, round(max(0.0, item.box_ready_at - self.clock), 3),
                         round(max(0.0, item.box_gone_at - self.clock), 3), item.box_owner]
                for i, item in enumerate(self.items) if item.box_gun}

    def set_box_states(self, states):
        """A joiner: the mystery boxes as the host's box_states() says they are (any box left out is idle)."""
        states = states if isinstance(states, dict) else {}
        for i, item in enumerate(self.items):
            entry = states.get(str(i))
            if (isinstance(entry, list) and len(entry) == 4 and isinstance(entry[0], str)
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in entry[1:3])):
                item.box_gun, item.box_owner = entry[0], entry[3]
                item.box_ready_at, item.box_gone_at = self.clock + entry[1], self.clock + entry[2]
            else:
                item.box_gun, item.box_owner = "", None

    def advance(self, dt):
        """Move the clock on dt seconds, bring back the respawning items whose time is up and take away the guns
        mystery boxes showed that nobody took in time."""
        self.clock += dt
        for item in self.items:
            if not item.present and item.back_at is not None and self.clock >= item.back_at:
                item.present, item.back_at = True, None
            if item.box_gun and self.clock >= item.box_gone_at:
                item.box_gun, item.box_owner = "", None

    def touch(self, player, stats, inventory=None, who=None):
        """Pick up what `player` touches. `who` tells players apart (a persistent item counts again for
        each of them separately once they step away and return). Returns the messages of the pickups
        made. Pickups that go in the inventory (an item, a gun, ammo) need `inventory`; without one
        they are still picked up but give nothing."""
        messages = []
        for item in self.items:
            if (not item.present or item.entity.mode == "scenery" or item.entity.price > 0 or item.entity.use_key
                    or item.entity.effect in ("box", "punch") or item.entity.effect in PERKS):
                continue                        # (one for sale or picked up with E, a box or a punch is used with
                                                # the use key: see buy)
            e = item.entity
            touching = self._touched(item, player)
            if touching and who not in item.touching:
                self._apply(e, stats, inventory, self.guns, self.throwables)
                messages.append(describe(e))
                self.picked.append((who, e))
                if e.mode == "once":
                    item.present = False
                elif e.mode == "respawn":
                    item.present, item.back_at = False, self.clock + e.respawn
            if touching:
                item.touching.add(who)
            else:
                item.touching.discard(who)
        return messages

    def update(self, player, stats, dt, inventory=None):
        """Advance dt seconds and pick up what the one player touches: advance() then touch()."""
        self.advance(dt)
        return self.touch(player, stats, inventory)

    @staticmethod
    def _apply(entity, stats, inventory=None, guns=None, throwables=None):
        if entity.effect == "score":
            stats.score += entity.amount
        elif entity.effect == "health":
            stats.health = max(0.0, min(stats.max_health, stats.health + entity.amount))
        elif entity.effect == "money":
            stats.money = max(0.0, min(MAX_MONEY, stats.money + entity.amount))
        elif inventory is None:
            return
        elif entity.effect == "item":
            inventory.add_item(entity.item, entity.amount)
        elif entity.effect == "gun" and guns and entity.gun in guns:
            inventory.give_gun(guns[entity.gun])
        elif entity.effect == "ammo":
            inventory.add_ammo(entity.ammo, entity.amount)
        elif entity.effect == "throwable" and throwables and entity.item in throwables:
            inventory.add_throwable(throwables[entity.item], int(entity.amount))
