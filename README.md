# BOP

BOP: a raycaster shooter with stacked floors, ramps and a built-in map editor.

## Setup

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.13 and the dependencies into `.venv`:

    uv sync

## Run

    uv run python main.py            # the home screen: host or join a game, or change the settings
    uv run python main.py --map maps/map.json    # straight into a map, as the editor's Play does
    uv run python map_editor.py      # edit a map (F5 saves and plays)

The home screen's **Host game** picks a map from the `maps` folder, a password (needed) and the most players
to let in (2 to 16, the host included); **Join game** takes the host's IP address, its port (7777, unless the
host uses another) and its password. The map and the most players are remembered for next time (passwords
are not). Leaving a game from its menu, or the host ending it, goes back to the home screen.

## Particle effects

Design effects in the editor's Effects section (X): pick a particle picture from the atlas, choose a burst
or a stream, and shape how many, how long they live, speed, spread, gravity, drag, size and fade while a
live side view plays them. Effects are saved in the map and used by name:

An effect can start its particles away from the point it is played at (**Start offset X / Y** and **Start height**)
and send them in a fixed **Direction** instead of the automatic one (up from an item, along the aim from a gun,
back along the path from a bullet). Offsets and a custom direction are along the map's axes (x east, y south,
z up), or with **Heading** axes, x ahead and y to the right of the automatic direction. A gun, an ammo type or an
item that uses an effect can also **override** the start offset for itself (its *Start offset* row), always along
the heading (map axes for an item).

- a gun's **Bullets ahead / right / up** say where its bullets come from (and where its muzzle effect and flash start);
  rather than typing numbers, drag the orange disc (bullets) and the cyan diamond (muzzle effect) on the gun
  preview picture itself (sideways and up), and use the Depth slider to move the picked one in and out of the screen;
  the wheel scrolls the Guns section if it does not all fit;
- a gun's **Muzzle effect** plays where it fires (the Guns section shows it live: tick *Fire continuously* to see the
  gun fire, reload, and play its effects and lights on repeat);
- an ammo type's **Trail effect** follows its bullets through the air;
- an item's **Emits** sends the effect up from the item. Set its Mode to *Scenery* (it cannot be picked
  up) and Sprite to *Hidden* to see only the particles.

Effects only change how things look. Each player's machine works the particles out itself; when you host,
joiners are only told "play this effect here" (for shots), and bullet trails and item emitters are drawn
from what they already see. Particles need small pictures in `assets/textures.png` (a soft dot with
transparent edges works best).

### Glow effects

The Effects section also lists the map's **glow effects**, under the particle effects ("+ Add glow"). A glow is a
soft halo of one color round a picture, which also lights the picture so it shows in the dark. Give one to:

- a **gun** as its **Glow** (Guns section): the gun always has it, in the hands (yours and other players'), lying
  in the map and over a mystery box;
- an **item** or prefab as its **Glow** (Items section). An item that gives a gun has the gun's glow unless it picks
  its own;
- a **gun** as its **Mo-powa glow**, for once the mo-powa-baby o punch has punched it (a punched gun whose Mo-powa
  glow is None keeps its own Glow).

The card beside the list shows a gun of the map glowing with it.

| Setting | |
|---|---|
| Red, Green, Blue | its color |
| Strength | how solid the halo is where it is thickest (0 to 1) |
| Size | how far the halo reaches round the picture, as a share of the picture's height |
| Lights itself | how bright the glowing picture stays however dark it is around it (0 to 1) |
| Pulses, Pulse fades | pulses a second (0 is steady), and how far each pulse dims the halo (0 to 1) |

Renaming a glow keeps the guns and items that use it pointing at it; deleting it leaves them without a glow.
Importing a gun or prefab from another map brings its glows too.

## Lighting

Design lights in the editor's Lights section (L): a color, brightness, reach, flicker and flash length, with a
preview from above. The first row, **Map ambient light**, sets how bright the map is without lights (1 is
fully lit, as maps always were; lower makes it dark so lights show). Lights are saved in the map and used by
name:

- a gun's **Muzzle light** flashes where it fires, and an ammo type's **Bullet light** travels with its bullets;
- an effect's **Particle light** makes every particle glow (nearby ones merge into one light, and the particles
  are drawn at full brightness);
- an item's **Light** lights up around it; with Mode *Scenery* and Sprite *Hidden* an item is just a light placed
  in the map;
- **Glowing wall tile** (on a light) makes every wall made from that atlas tile light the open cells beside it.

Walls stop light (a lit room does not light the room behind its wall), but lights do not tell floors above and
below apart. Only the 12 strongest lights near the camera are used for a picture, and lighting adds a few
milliseconds to a frame. Like particles, lights are only for looks and are worked out on each player's machine.

## Sound

The game plays a sound when a gun fires (`shot`) or a melee weapon swings (`swing`), a bullet or swing strikes a wall
(`impact`) or a player or enemy (`hit`), ammo explodes (`explosion`), a gun starts reloading (`reload`), an item is
picked up or bought (`pickup`), something is bought from the buy menu (`buy`) and a player is hurt (`hurt`).
Throwables have their own sounds (see Throwables).
Footsteps (`step`, every 1.5 cells walked; further when sprinting, not at all crouched) and landing from a jump or a
fall (`land`) are off for now: set `FOOTSTEPS = True` in `sound.py` to hear them.

Each is heard from where it happened: quieter with distance (to nothing at its reach, 40 cells for a shot, 60 for an
explosion), louder in the ear on its side, and muffled through walls, floors and ceilings. Out of a round, you hear
what the player you watch hears. **Settings** in the Esc menu has a **Volume** and an **Effects** slider, kept between
runs. Like particles and lights, sounds are worked out on each player's machine; a host tells joiners what to play,
except their own shots and footsteps, which a joiner plays itself the moment it fires or steps (it does not wait for
the host to say so).

**A gun's or ammo type's own sounds**: in the editor's Guns section a gun has **Fire sound** (**Swing sound** for a
melee weapon) and **Reload sound**, and an ammo type **Player hit sound**, **World hit sound** and (when it explodes)
**Explosion sound**. Each lists every sound in `assets/sounds/`; *(stock ...)* plays the stock one, and picking a sound
plays it. When you host, joiners are sent the files of the sounds your map names that are not stock ones, as they are
sent its textures.

The sounds are `assets/sounds/<name>.wav`, made by `python make_sounds.py` from the sfxr settings beside them
(`<name>.json`). To change one, or make a new one for a gun, design it at [sfxr.me](https://sfxr.me) (jsfxr), copy it
as JSON, paste it into `<name>.json` and run `python make_sounds.py` again: it renders the `.json` files newer than
their `.wav` (`--force` renders all of them). A name is letters, digits and `_`. A `.wav` made any other way can be
dropped in too (mono, 16 bit, 44100 Hz is best); keep it newer than its `.json`, or delete the `.json`, so it is not
rendered over. A sound can have variants, `<name>-2.wav`, `<name>-3.wav`...: one of them is picked at random each time
it plays (make_sounds.py renders four footsteps and two landings this way). A sound with no `.wav` is not played.

## Multiplayer

One player hosts with a password and the others join with it. The host runs the game and sends its map
(guns, items, effects, lights and all) and its textures (`textures.png` and any other texture sheets the map
uses) to every joiner as they join, so joiners need no map or textures of their own, only the same code.

To publish an update, save the map (from the editor) or one of its texture sheets on the host's machine. The host
notices within a second, loads them and sends them to everyone playing, who switch over without
rejoining. A reload starts everyone over at the map's start with full health and no guns (scores are
kept), because the new map may not have the old guns. A map or picture that cannot be read is reported on
screen and the game carries on with the old one. This works when playing alone too.

The host can also move everyone to another map while playing: Esc opens the menu, and **Host settings >
Change map** lists the maps in the current map's folder. Everyone switches over the same way, without
rejoining, and the host's live reload then follows the new map.

**Lobby**: a map's **Lobby map** setting (Map settings, any other map in the same folder) makes a hosted game start
everyone in that map instead, and so does the host changing to the map with Change map. Each player presses `F` when
they are ready (and again to unready); the top of the screen shows how many are ready. Once everyone has been ready for
10 seconds in a row the game starts: everyone moves to the map the same way as a Change map. Someone joining, or
unreadying, stops the countdown until all are ready again. Players knocked out in the lobby come straight back. Playing
alone, and the editor's Play, go straight to the map.

**Chat**: `Y` opens a line to everyone and `U` one to your team only (on maps whose mode has no teams it goes to everyone
too). Type, then Enter sends it and Esc forgets it; you stand still while typing. Lines show at the left for 10 seconds,
the name in its team's color and `(Team)` before a team line; all the recent ones show again while typing. Lines go
through the host, which decides who hears them.

A line starting with `/` is a **command** (pressing `/` opens the chat with one started, no need for `Y` first): it is
never said to anyone, and the game answers you alone (dimmer, with no name). While typing one, what it can go on to be
is listed under the line; `Tab` completes it, and pressing it again steps through the options.

| Command | |
|---|---|
| `/help [command]` | the commands' names; with one (`/help tp`), how it is typed and what it does |
| `/give <gun>` | one of the map's guns or melee weapons, as if picked up (any case; the start of a name that only one gun has is enough) |
| `/give <throwable> [how many]` | that many more of one of the map's throwables, even past its **Most carried** (up to 99); with no number, as many as its Most carried lets you hold |
| `/give money <amount>` | that much more money (a minus takes it away; never below 0 or over the most a player may have) |
| `/give score <amount>` | that much more score |
| `/give health <amount>` | that much more health, up to your most (taking it away leaves at least 1; not while out of the round) |
| `/give ammo [amount]` | that many more spare rounds for the gun in your hands; with no amount, every gun you carry full (magazines and spares) |
| `/give ... [players]` | any `/give` may end with players' names (as shown over their heads, any case; the start of a name only one player's has is enough), to give it to each of them instead of you: `/give money 500 Ann Big Bob` |
| `/heal` | full health (in zombies, a downed player gets up) |
| `/god` | nothing hurts you; again turns it off |
| `/speed <times>` | walk that many times as fast as usual, 0.1 to 5 (`/speed 1` is back to usual; `/speed` alone says what it is) |
| `/pos` | where you are: x, y, floor (counting from 0) and which way you face |
| `/tp <x> <y> [floor]` | move to that spot, as `/pos` writes it (without a floor, the one you are on); not into a wall or off the map |
| `/tp forward <cells>` | move that far the way you face, on your floor (below 0: backward); not into a wall or off the map |
| `/round <number>` | zombies: start that round at once (the enemies of the one under way are gone); `/round` alone says which it is |
| `/spawn [count] <enemy>` | zombies: that many of the map's enemies of that kind (1 without a count, at most 50), a little in front of you (at an enemy spawn point if there is no room); between rounds they wait for the round to start |
| `/powerup <power-up>` | zombies: as if that power-up was picked up: `max_ammo`, `insta_kill`, `double_points`, `nuke` or `carpenter` |

Commands are for the host and playing alone: the host turns down a joiner's.

In the game, Esc opens a menu: **Resume**, **Settings** (mouse sensitivity, volume, fullscreen and vsync, kept between runs in
`%LOCALAPPDATA%\raycast-game\game.json`; the map editor's 3D view turns by the same sensitivity),
**Host settings** (for the host) and **Leave game** (back to the home screen; **Exit game** when the game was
started straight into a map). Playing alone, the menu pauses the game; in a hosted game
it carries on for everyone else.
The game runs in steps of a sixtieth of a second whatever the frame rate, and each picture is drawn between the
last two steps (turned by the mouse at once), so it plays the same at any frame rate and moves smoothly at all of them.
With vsync on, frames wait for the screen's refresh (no tearing, a little more lag) instead of the frame cap.
F3 shows how long each part of a frame takes (the game, the picture's parts, the HUD, putting it on the screen and
the wait for the next frame), on average and at worst over the last 120 frames.

From the command line, without the home screen:

    uv run python main.py --host SECRET                      # host (listens on 0.0.0.0:7777)
    uv run python main.py --join 127.0.0.1 SECRET            # join (use the host's address)

Add `--port N` to either to use another port (and `--bind 127.0.0.1` to the host to accept only this
machine). Over the internet the host needs the port forwarded, or a VPN such as Tailscale.

## Build an exe (Windows)

GitHub: **Actions > Build > Run workflow** (choose the branch or tag; it runs the tests first unless you untick that). It
builds for Windows and Linux at once (Linux below). When it finishes, download the `BOP-windows-<version>-<run>`
artifact from the run's page: unzip it and run `BOP.exe` (the game) or `BOPEditor.exe` (the map editor; its Play
button starts the game next to it). The flags work as on the command line, e.g. `BOP.exe --host SECRET`.

The version comes from the git tag: built from a tag such as `v0.8b`, the programs are version `0.8b`; built from
anything else, they are the next dev version (`0.9b-dev`). It shows on the home screen and in the window titles.

From the command line (with the GitHub CLI, `gh auth login` once), the files are saved in `dist/ci/`:

    uv run ci-build                                         # runs the workflow on main, waits, downloads both
    uv run ci-download                                      # downloads both from the latest successful run

To build on your own machine (for testing: always the dev version, the latest tag one minor version on):

    uv run build                                            # makes dist/BOP/
    ISCC packaging\installer.iss /DAppVersion=0.8b-dev      # then dist/BOPSetup.exe (Inno Setup 6)

The first start compiles the renderer (about 20 seconds, behind a "Preparing..." screen); it is cached in
`%LOCALAPPDATA%\raycast-game\numba-cache`, so later starts take a second or two. Maps are read from and saved to the
`maps` folder next to the programs.

## Build for Linux

GitHub: the same **Build** workflow also makes `BOP-linux-<version>-<run>`: a tarball holding
`BOP/` with the programs `BOP` and `BOPEditor`. It is built inside Valve's Steam Linux Runtime 3.0
("sniper") SDK image, so it runs under Steam's Linux runtime and on any distro at least as new as Debian 11.

On a Linux machine (or WSL) the same commands as above make it (PyInstaller cannot build for Linux from Windows):

    uv run build                                            # makes dist/BOP/
    tar -czf BOP-linux.tar.gz -C dist BOP                   # a tarball keeps the programs executable

The renderer is cached in `~/.cache/raycast-game/numba-cache` and the settings are in `~/.config/raycast-game`.

## Test

    uv run pytest

## Items

Maps can hold items: flat sprites that always face the player. Touching one picks it up. In the
editor use the Entity tool (N); each item has a mode and an effect:

| Mode | When touched |
|---|---|
| Pick up once | gives its effect and disappears for good |
| Respawns | gives its effect, disappears, and comes back after a set time |
| Stays | gives its effect and stays; it counts again only after you step away and return |

Effects are none, score, health or money, picked from a drop-down list. Score, health and money show in the
corner of the game view (money on any map with an item that gives it). A **Money** item gives its Money ($)
amount (100 to start), up to the most a player can hold.

In Zombies an item can also be **Next round**: picking it up (or buying it) skips to the next round. The round
under way ends at once, its enemies gone, and counts as survived (round money paid, the downed and the out back),
then the usual break before the next one; between rounds it skips the round about to start. A trigger can do the
same with its **Skip to the next round** action.

An item with a **Price** above 0 is for sale: touching it does nothing, and standing by it (within a cell) and
pressing **E** buys it for that much money, once per press. "E: buy ... for $..." shows while you are close enough
(dimmed while you cannot afford it). Its mode still applies: Pick up once is gone once bought, Respawns comes back,
and Stays can be bought again and again (a wall gun).

Items can also move. An item has a list of animations (none by default); add one from the
Details pane's "+ Add animation" list and each one has its own settings:

| Animation | Settings |
|---|---|
| Float | speed (bobs per second) and height (how far it rises) |
| Rotate | speed (turns per second) |

Add both for an item that floats and spins.

An item's **Color** recolors its picture: **Original**, **Hue shift** or **RGB tint**, as a particle effect's Color
(an item that gives a gun has the gun's colors unless it sets its own), and its **Glow** gives it a glow effect (see
Glow effects).
`maps/tests/items.json` is a small example.

## Railings (thin walls)

The editor's **Rail tool (A)** draws thin walls, such as railings, fences or low glass screens, along the lines
between cells. Drag from one point where cell corners meet to another to lay a straight line of pieces (along x or
y, whichever the drag is longer along) on the floor being edited; right-drag, or right-click a piece, takes pieces
off; clicking a piece picks its type. Each piece is a flat picture a cell wide, drawn from both sides.

Pieces belong to a **railing type**, picked and set up in the Details pane while the Rail tool is on (**+ New railing
type** adds one; types can be imported from other maps):

| Setting | |
|---|---|
| Height | how tall it stands above the floor (the picture is stretched to fill it) |
| Bullets | *Stopped by it* (the default) or *Pass through it* |
| Left end, Right end | the pictures of the pieces at a railing's ends |
| Middle 1, 2... | the pictures of the pieces between them; with more than one, each piece picks one by where it is (always the same one), for variety |

Pieces of a type that touch end to end on a floor, round corners and at junctions too, are one railing: seen from
either side, its left end shows the left picture, its right end the right one, and the rest the middle ones. Click a
picture row, then an atlas tile, to set it (transparent pixels show through).

Players and enemies cannot walk through a railing (one no taller than a step is stepped over), and enemies find
their way round it. Bullets and melee swings stop at it unless its type lets them through. Thrown things and
explosions are not stopped by railings.

## Targets and triggers (every mode)

Triggers (the editor's **Triggers** section, Y), counters, interact points (Q), doors (D), targets (W) and
shootable items work in every game mode, not only Zombies: the host sends joiners which doors are open, the counters,
the interact points used up and the targets removed or damaged. The game starting fires *the game starts*; modes
with rounds (Zombies, Bomb defusal, King of the Hill) also fire *a round starts*. A few actions only mean something
in Zombies and are only offered there: **Send enemies now**, **Skip to the next round** and **Win the game** (in other
modes a win is shown as news), and the condition **Round at least** is offered in the modes with rounds.


A target is a group of cells that can be shot as one. Pick the editor's **Target tool (W)** and drag across cells
(walls, doors, any cells) to make one on the floor being edited; with a target selected, dragging adds more cells
to it (any shape), right-dragging takes cells off, and Esc lets go of it so the next drag makes a new one. A bullet
or a melee swing striking anything solid in one of its cells (a wall, a closed door, the floor or ceiling there)
strikes the whole target:

- every strike takes the shot's damage off the target's **Health** and fires the trigger event **"<name> is shot"**
  (`shot:<name>`);
- when the health runs out the target is **destroyed**, firing **"<name> is destroyed"** (`destroyed:<name>`) once.
  A destroyed target is not struck again until a trigger repairs it or a new game starts. A health of 0 makes a
  target that is never destroyed (only shot).

The Details pane's **+ Trigger when it is shot / destroyed** buttons add a trigger waiting for it, in the Triggers
section (Y), to give it its actions. Triggers can also test a target (**Target destroyed**, **Target not
destroyed**, **Target's health below**) and change one (**Damage a target**, **Repair a target**: a repair of 0 gives
all its health back; **Remove a target**). A target's **Only hurt by** rows limit it to some weapons (guns or melee
weapons): a strike of any other, or a thrown thing, does nothing to it, not even firing its shot event. With none
listed, any weapon strikes it. Shootable items have the same rows. A target's **While damaged** effects (particle effects, such as smoke and sparks:
add as many rows as you like) play from the middle of its cells from the first strike that counts until it is
destroyed (or removed, or repaired whole); a shootable item's play from each copy once that copy is hit, until it is
destroyed: smoke from an exploding barrel that has been shot. With **Each hit: Adds more**, every strike that counts
plays them once more on top of the others (up to 16 at once), each a little way from the last, so a barrel smokes
harder the more it is shot. Removing a target takes the walls in its cells out of the map (on its
floor, or every floor) for everyone, as the editor's eraser would: players walk and shoot through, enemies find their
way through, and the target is struck no more. Its walls come back when a new game starts. Give a target's destroyed
trigger **Remove a target** to have it fall apart when it runs out of health.

Triggers (any of them, not only a target's) can also arm players, the one who set the trigger off or everyone:
**Give a gun** / **Take a gun** (one of the map's guns), **Give throwables** / **Take throwables** (that many, up to
the most that can be carried; 0 gives as many as fit, or takes them all), **Give ammo** (that many spare rounds of an
ammo type, or of every gun's type; 0 fills those guns, magazine and spare rounds) and **Give health** (a minus takes
it away, never below 1). The condition **The player carries a gun** tests for one. Renaming a gun, throwable or ammo
type keeps the triggers naming it right.

**Make an explosion** sets off a blast like an exploding bullet's, at an interact point, in the middle of a target's
cells, or at the player who set the trigger off (**At**): its **Damage at the center** fades to nothing at its
**Radius**, it throws what it reaches (**Knockback**), walls shield from it, and **Hurts** says who it hurts
(everyone in reach, only enemies, only players, or nobody, for one that only looks). It plays any number of
particle **Effects** and **Lights** and its **Sound** (the stock explosion unless picked). It is nobody's blast, so
enemies it kills earn no one money.

**Shootable items.** An item or prefab can be a target itself: set its **Can be shot** (under *Target*, in the
Details pane) and its **Health**. Every copy of the prefab placed in the map can then be shot (bullets and swings
strike its picture, and stop there), each copy with its own health, and they all fire the prefab's events: **"<prefab>
is shot"** and **"<prefab> is destroyed"** (an item of no prefab is called "Item"), so one set of triggers covers
every copy. In those triggers, **At: the item shot** makes an effect, light or explosion play at the copy that was
hit, and **Remove the item shot** takes that copy out of the map (until a new game). For example, an exploding
barrel: a shootable Barrel prefab whose destroyed trigger is *Make an explosion* at the item shot, then *Remove the
item shot*.

## Prefabs

A prefab is an item you design once and reuse: its icon (the sprite the player sees in the world),
mode, effect, size and animations. Make them in the editor's **Prefabs** section (`P`): add a prefab,
click a tile in the atlas to set its icon, and set the rest in the Details pane. For example a "9mm
box" prefab with the Give ammo effect and a bullet icon, a "Heart" prefab that heals, or a "Pistol
pickup" that gives the pistol. They are saved in the map file.

To place them, choose the Entity tool (`N`): with nothing selected, the pane on the right lists
"Plain item" and your prefabs. Pick one and click cells. Items placed from a prefab stay linked to
it, so editing the prefab updates every copy in the map. Select a placed copy to switch it to another
prefab, or choose (none) to detach it, which keeps its settings so you can edit it on its own. A
plain item's pane also has "Save as a new prefab".

### Mystery box

A mystery box is a prefab (or a single item) with the **Mystery box** effect. Give it a box picture
as its icon and a Price ($0 makes it free). A picture painted over several atlas tiles works: set the
icon to its top left tile and **Tiles across** / **Tiles down** to how many tiles it covers (the stock
box at #35 and #36 is 2 across, 1 down); any item can do this. Its other settings are:

| Setting | |
|---|---|
| Box gun 1, 2... | the guns it can give: pick a gun on the empty last row to add one, (none) on a row to remove it. With none listed it gives any gun in the map |
| Spin time | seconds it spins before it shows the gun it chose |
| Gun waits | seconds that gun floats above the box waiting to be taken before it is gone |

Playing: press `E` by the box to pay and spin it. The pictures of its guns flash by above it, slowing
down, then it stops on one chosen at random (a gun you don't already carry if it has one). Only you,
the player who paid, can take it, with `E`, and it goes straight into your hands. Nobody can spin the
box again until the gun is taken or gone. A gun shows above the box as its Held (side) picture, or
its own picture if it has none.

### Mo-powa-baby o punch

A mo-powa-baby o punch is a prefab (or a single item) with the **Mo-powa-baby o punch** effect. Give it a
machine picture as its icon and a Price (it starts at $5000; $0 makes it free).

Playing: hold the gun you want punched and press `E` by it. It pays the price and the gun in your hands
gets mo-powa: its settings go up by the gun's Mo-powa settings (see Inventory and guns below), its magazine
fills, its spare rounds are topped up to its (boosted) Spare rounds, and it turns purple with a purple glow
around it, in your hands and in the other players' view. A gun can be punched once. It stays punched until
you lose it (dying in a mode that takes your guns, a new round of bomb defusal...).

**Levels** (off to start): turn them on and a punched gun can be punched again, once for each level listed on
the machine (two to start; **+ Add level** adds more, up to 10 in all, and a level's header button removes it).
The machine's Price is level 1's; with levels on it shows under its own **Level 1** header, above the
others. Each level beyond the first has its own:

| Setting | |
|---|---|
| Price ($) | what taking a gun up to it costs (to start: the machine's Price times the level number) |
| Boost (%) | how much its settings go up, on top of the level before (reload time and spread come down by as much). 50% to start |
| Tint red / green / blue | the color the gun turns toward instead of purple, in your hands and in the other players' view (orange, red, blue... to start) |
| Glow | the glow it has from this level: one of the map's, the built-in purple, or Keep the one before |

**After the last level** (once there are levels): **No more levels**, or **It repeats**: the last level then
covers every level after it too, up to level 99. Define levels 2 and 3, say, and a level 4 that repeats: a gun
taken past 4 is boosted by level 4's Boost again each time, costs its Price each time and keeps its look. Its
header reads "Level 4 and up".

Every level fills the gun's magazine and tops up its spare rounds. The HUD shows a gun's level beside its name
from level 2. Maps saved with the older single Most levels / Each level costs + settings get a level for each,
priced the same way.

### Perks: Juggernaut, Quick revive, Double tap and Fast hands

A perk dispenser is a prefab (or a single item) whose effect is a perk. Give it a picture as its icon and a
Price ($0 makes it free). Press `E` by it to pay and get the perk. A player has each perk at most once, and the
HUD lists the ones they have under their money. Going down (zombies) or being knocked out loses every perk.

| Effect | Setting | |
|---|---|---|
| **Juggernaut** | Max health + | how much it raises your max health (and your health with it). 150 to start, $2500 |
| **Quick revive** | Revive speed | in zombies you revive downed teammates this many times as fast (holding `E` beside them takes the map's revive time divided by it), and if you go down with nobody else standing you get back up by yourself after the map's revive time, with its revive health (nobody can revive you meanwhile). In other modes, the next time your health runs out you are back up at once, where you are, at half your max health. Either way the perk is lost. 2x to start, $1500 |
| **Double tap** | Fire rate | every gun (and melee weapon) you use fires this many times as fast. 1.5x to start, $2000 |
| **Fast hands** | Reload speed | every gun you use reloads this many times as fast (a reload takes the gun's reload time divided by it). 2x to start, $3000 |

## Inventory and guns

Some items are kept instead of used up. Give an item the **Inventory item** effect (a name and a
count) and picking it up adds it to the inventory, which is listed at the bottom left of the game
view. The effects **Give a gun** and **Give ammo** hand out the guns defined in the map's Guns
section (below); picking a gun up loads it with its starting spare ammunition and equips it.

Playing: left mouse button fires (hold for full auto), `R` reloads, `1`-`9` take out that gun
(press it again to put it away), and the mouse wheel steps through your guns. `Q` throws a throwable and `T` picks
which one (see Throwables).

The editor's **Guns** section (`G`, or the Guns button) lists the map's guns, then its ammo types and throwables (see
Throwables). Select one to edit it in the Details pane:

| Setting | |
|---|---|
| Name, Sprite, Sprite size | the picture drawn in your hands (click the Sprite row, then an atlas tile) |
| Fire mode | **Single shot**: one round per pull, reloads after every shot; **Semi-auto**: one round per pull; **Full auto**: fires while held |
| Shot type | **Single bullet**: one bullet per shot; **Multi bullet**: several bullets at once (a shotgun), each aimed a little differently by the spread; **Projectile**: reserved for rockets and the like, fires as a single bullet for now; **Melee (swing)**: a knife, bat or claws (see below) |
| Bullets / shot | how many bullets a multi shot sends (one round of ammunition either way) |
| Damage, Shots / second | per bullet, and shots per second |
| Ammo type | which kind of ammunition it uses (see below); guns using the same type share one pool of spare rounds |
| Rounds / mag, Spare rounds, Reload time | magazine size (not used by single shot), spare rounds of its ammo type given with the gun, seconds to reload |
| Blast damage x | (a gun whose ammo explodes) multiplies the explosion's Blast damage. 1 leaves it as the ammo says; the mo-powa punch boosts it like Damage, so a gun that does all its damage by exploding (Damage 0) still gets stronger with every level |
| Spread | random aim error in degrees |
| Reach, Swing arc | melee only: how far a swing reaches (cells from the eye to the target's body) and how wide it is (degrees across) |
| Held (side), Held (end on) | the gun in your hands as the other players see it (see below); *none* shows nothing |
| Color | the colors of all its pictures (in your hands, in other players' hands, lying in the map): **Original**, **Hue shift** (turned round the color wheel by up to 180 degrees either way) or **RGB tint** (multiplied by a color), as a particle effect's Color. A punched gun turns purple on top of it |
| Glow | a glow effect the gun always has (see Glow effects) |

At the bottom of a gun's pane, the **Mo-powa** section says what the mo-powa-baby o punch makes of it:

| Setting | |
|---|---|
| Boost | percent the punch raises Damage, Shots / second, Rounds / mag, Spare rounds, Reach and Blast damage x by (Reload time and Spread come down by as much: divided by 1 + boost / 100). 50% by default |
| Damage (boost), Shots / second (boost)... | what each of those becomes once punched. Each follows the Boost until you change it, when it reads *(set)* and keeps your value; **Reset to the boost** puts them all back on the Boost |
| Mo-powa sprite, Mo-powa held (side), Mo-powa held (end on) | pictures for the punched gun in place of its Sprite and Held pictures. *own, purple* (the default) shows its own picture turned purple; one you choose is shown as it is |
| Mo-powa glow | the glow effect round the punched gun (see Glow effects, under Particle effects): **Built-in purple** (the default), **None**, or one of the map's glow effects |

A **melee** weapon (Shot type *Melee (swing)*) fires no bullet. Each swing strikes the nearest player or enemy whose
body is within its Reach and Swing arc in front of you (up and down it reaches the whole body), as long as no wall
stands in between; with nobody there, it plays its wall-hit effects on a wall straight ahead within reach. It needs no
ammunition and never reloads (Rounds / mag, Spare rounds, Reload time and Spread are hidden). Fire mode still applies:
Semi-auto swings once per click, Full auto keeps swinging while held, both at Swings / second. The **Hits like ammo**
row borrows an ammo type's hit effects and lights, damage multiplier and explosion for its strikes, without using any
of its rounds; the Muzzle effect and light play with every swing. In your hands it sweeps across to the left instead of
kicking back.

The other players see the gun you have out in your hands. Its two **Held** pictures are atlas tiles drawn at the scale
of the character pictures (a 32 pixel tile is a whole player) with the grip at the tile's middle: the gun seen from the
side with its muzzle to the left, and seen along the barrel. The side picture is shown as you turn (mirrored when you
face the other way, narrower when you turn toward or away from the viewer), the end-on one when you face the viewer
or face away (then it is behind your body). Each shot kicks it back and up for a moment, and each swing of a melee
weapon jabs it forward. `python make_held.py` paints the stock guns' pictures into the global texture sheet
`weapons` (`assets/sheets/weapons.png`, rows 11 and 12, the same columns as their first-person pictures); repaint them
in any image editor, keeping the grip at the middle of the tile.

**Ammunition** is defined in the same section (the Ammunition list under the guns). An ammo type has
the bullet's sprite, size, speed and range and a damage multiplier (an armour-piercing round might be
x2). Give several guns the same ammo type and they draw on one shared pool of spare rounds, so a
pistol and an SMG can both use 9mm; each gun still has its own magazine. An item with the **Give
ammo** effect names an ammo type and adds rounds to that pool (even before you own a gun for it).
A gun with no ammo type fires a plain default bullet.

An ammo type can **explode** (set Explosion to "Explodes"): where it strikes it blows up, hurting and throwing
every player within the Blast radius, the one who fired it included. Damage and knockback are greatest at the
center and fade to nothing at the edge; a player the bullet hits directly takes its own damage plus the full
Blast damage, so a direct hit does the most. Knockback (cells per second, along the line from the blast to the
player) is multiplied by "Air knockback x" for a player who is in the air. Self damage x and Self knockback x
scale what the shooter takes from their own blast: a small damage multiplier with full knockback makes the
ammo rocket-jumpable. Walls, floors and glass shield: the share of a player's body in sight of the blast
scales both. The Explosion effect and light rows play at the blast, on top of the ordinary hit effects. Maps saved before ammo types existed
have one made for each gun from its old bullet settings, when they are loaded.

Bullets fly where you look (up and down included) and stop at walls, floors, ceilings and glass.
Nothing takes damage yet, so damage is stored on the bullet for when something can. `maps/tests/guns.json`
has three example guns and pickups.

## Throwables

Grenades, smokes, flashes, molotovs, snowballs: things players carry a number of and throw. They are not guns and
take no ammunition: how many you have is how many you can throw. The editor's **Guns** section (`G`) lists the map's
throwables under the guns and ammo types; select one to edit it in the Details pane. Beside the lists is a side
view of the selected one thrown level over flat ground, with the game's own flight: its arc, its bounces, where it goes
off and how far its blast or cloud reaches.

Playing: `Q` throws one of the chosen throwable from your eye, along your aim; `T` chooses the next one you carry. The
bottom of the screen shows what you carry and how many, the chosen one bright and marked Q.

Hand them out with an item whose effect is **Give throwables** (which one, and how many), the starting loadout or
the buy menu (Map settings), or `/give <name> [how many]`. Nobody carries more than its **Most carried**; what is
picked up past that is left.

| Setting | |
|---|---|
| Sprite (flying), Icon, Size | its picture flying through the air and the one on the HUD and in the buy menu (click the row, then an atlas tile), and how big it is |
| Most carried | the most of it a player can carry |
| Throw strength, Throw angle, Weight | how it is thrown: along the aim, tipped up by the angle, at the strength (cells a second) for a weight of 1. A heavier one leaves slower and falls faster, a lighter one goes further and flatter: it leaves at strength / √weight and falls at 12 × √weight. The pane shows both |
| Next throw after | seconds before another can be thrown |
| Hits a player, Hits a wall / floor | what it does hitting a player (or an enemy), and a wall, floor or ceiling: **Bounces off** or **Goes off** there and then. A snowball or molotov goes off on both, a grenade bounces off both |
| Bounciness | (when it bounces) share of its speed it keeps off a bounce; landing also slows it along the floor, and it rolls to a stop |
| Hit damage | damage to a player it hits, whether it bounces off them or goes off on them (each player once a throw); the thrower is never hit, teammates only with friendly fire on |
| Goes off after | seconds from the throw until it goes off wherever it is. *No timer* (0): it goes off once it lies still, unless hitting something sets it off first |
| Explosion, Blast radius, Blast damage, Knockback... | **Explodes**: going off it hurts and throws everyone in reach, as exploding ammo does (see Inventory and guns): the damage and knockback fade to nothing at the radius, walls shield, and the thrower takes Self damage x and Self knockback x of it |
| Cloud | **Smoke**: a cloud as tall as it is wide that hides what is in and behind it: you see a wall of smoke from outside and only smoke from inside, and the names of players behind it are not shown. It grows to its full size over a second and thins out over its last two. **Fire**: a low patch on the floor (under where it went off) that hurts everyone standing in it, players and enemies, twice a second; the thrower too, teammates only with friendly fire on, and a knock-out counts as the thrower's |
| Cloud radius, Cloud lasts, Fire damage | how far the cloud reaches (cells), how many seconds it lasts, and (fire) damage a second |
| Cloud puffs, Cloud red / green / blue | the atlas tile the cloud is drawn with (a soft round puff with see-through edges; smoke uses big, slowly turning ones, fire small flickering ones that light themselves) and the color they are tinted. *none* draws no puffs |
| Cloud effect | a particle effect played from the cloud for as long as it lasts (a stream, or a burst again every interval) |
| Flash (blinds), Flash reach | a flash: every player with nothing solid and no smoke between their eye and it, within its reach, has their screen whited out for up to that many seconds: all of it close up and looking straight at it, less further away and looking aside, little with their back to it. The white fades out over the last 1.5 seconds. The thrower is not spared |
| Trail effect, Light it carries | a particle effect that follows it through the air, and a light it carries |
| Going off effect, Going off light | effects played and lights flashed where it goes off (any number) |
| Throw, Bounce, Player hit and Going off sounds | the sounds as it is thrown (stock `swing`), bounces off a wall or floor (stock `impact`, quieter), hits a player (stock `hit`) and goes off (stock `explosion` when it explodes, else `impact`) |

Some starting points: a **frag** bounces off everything, goes off after 2 seconds and explodes; a **smoke** the
same with Explosion none and Cloud smoke (Cloud puffs a soft grey puff); a **flash** with Flash 4 seconds; a
**molotov** goes off on hitting anything, with Cloud fire; a **snowball** weighs 0.3, goes off on hitting anything,
does Hit damage and has a white Going off effect. Clouds and blindness come from the host like everything else:
joiners see the same smoke and fire, and are told what they carry and how long they are blinded. The **Import**
button brings throwables in from another map, with the effects and lights they use.

## Map settings and the buy menu

The editor's **Map settings** section (`J`) says how a map is played; the settings are saved in the map.

**Game rules**:

| Setting | |
| --- | --- |
| Game mode | **Free for all** (everyone against everyone), **Two teams** (players are split between team 1 and team 2 as they join; a teammate's name shows white), **Co-op** (everyone on one team), **Bomb defusal** (rounds, as in Counter-Strike: see below) or **King of the Hill** (a capture point, as in Team Fortress 2: see below), **Zombies** or **Gun Game** (a kill moves you to the next gun on a list: see below) |
| Friendly fire | whether bullets and blasts hurt teammates (your own blast always hurts you) |
| Lobby map | another map in this map's folder where everyone waits, when this map is hosted, until all are ready (see Multiplayer); **(none)** starts straight away |
| Max health | the health every player starts and comes back with |
| Start money | money a player has when they join |
| Score / kill, Money / kill | what knocking out an opponent earns |
| Players start with | what every player comes in (and back) with: any number of guns, throwables and inventory items (with a count) and ammo (spare rounds of an ammo type). Add entries with **+ Add to what players start with**, change each one's kind, name and amount, and remove it with its header's button. Guns come with their own spare rounds as a pickup gives them, and the first gun in the list is the one in their hands. Maps saved with the older single *Starting gun* get it as their one entry |

Score and money are kept when a player is knocked out. The HUD shows money on maps where it means something.

**Buy menu**: turn it on and players open it with `B` in the game. **Costs** is **Free** (everything is free),
**Money** or **Score**: an entry is only given to a player who has its price, which is then taken off. Add entries
with "+ Add to buy menu" (or the buy menu row's "+ Add" list of the map's guns). An entry gives **a gun**, some **throwables**, an
**inventory item** or **health** (ammo is not sold: guns come with their own, filled up again each bomb defusal
round), and has a price, an optional
button text and an icon (a gun shows its own picture when it has none); "Move up / down" orders the menu. Beside the
list is the menu as a player who just joined sees it. In the game, entries a player cannot afford are greyed out.
When you join someone, the host decides what each purchase gives, as with pickups.

## Bomb defusal

Counter-Strike's mode, played in rounds. Players are split into **Terrorists** (T, team 1) and **Counter-Terrorists**
(CT, team 2). One T carries the bomb; the Ts win the round by planting it in a bomb site and letting it explode, or
by eliminating the CTs. The CTs win by eliminating the Ts before the bomb is planted, by defusing it, or when the
round time runs out without a plant. A player knocked out stays out until the next round and watches a teammate
(click for the next one).

- **A round**: the **freeze time** (nobody can move; look around and buy), then the **round time** (the timer at the
  top). Once the bomb is planted the timer becomes the **bomb timer** (red). When the round is decided its result
  shows for the **round end pause**, then the next round starts: everyone back at their team's spawn points, those
  who lived keeping what they carry (with every gun's magazine full and its spare rounds back to what the gun comes
  with), the others coming back with what players start with.
- **The bomb**: hold `E` standing in a bomb site to plant it (you cannot move meanwhile; letting go starts over).
  `G` throws it the way you look; it also drops where its carrier is knocked out, and any T walking over it picks it up. A CT holds `E`
  at the planted bomb to defuse it, faster with a **Defuse kit** (an inventory item of that name: sell it in the buy
  menu). The explosion hurts everyone in its radius, most at the bomb, through walls.
- **Buying**: the buy menu is open during the freeze time and the buy time after it.
- **Money** (as in Counter-Strike): the winners get the round win money (more for a win by the bomb exploding or
  being defused); the losers get the loss money, plus the loss bonus for each round they lost in a row before it, up
  to a most. Ts get the plant money when they planted but lost, and the planter or defuser a bonus. Ts still alive
  when the time runs out get nothing.
- **A match** is the rounds in a match (24): the teams swap sides (and start over with the start money) after half
  of them, and the first team to win more than half wins the match; a new one starts after it.

All of these are **Map settings** with Bomb defusal chosen, with Counter-Strike's defaults: freeze 15 s, round
1:55, buy time 20 s, bomb 40 s, plant 3.2 s, defuse 10 s (5 s with a kit), pause 7 s, 24 rounds, bomb damage 500 over
27 cells, $3250 a round won ($3500 by the bomb), $1400 a round lost plus $500 a loss in a row up to $3400, $800 to
the Ts when they planted, $300 for planting or defusing, at most $16000. Choose the explosion's particle effect and
light there too.

In the editor, the **Sites** layer (`9`) marks where the bomb can be planted: paint bomb site **A** or **B** (`R`
switches) on each floor, and erase it the same way. The Spawn tool's **Team** button gives spawn points to the Ts or
the CTs (or anyone); a team without spawn points of its own uses the others. `maps/sand2.json` is set up for it:
both bomb sites, spawn points for each team, and a buy menu with a defuse kit. The bomb's picture is tile 26 of
`textures.png`.

## King of the Hill

Team Fortress 2's mode. Players are split into **RED** (team 1) and **BLU** (team 2), who fight over one capture point,
the hill. Each team has its own clock (3:00). Owning the point runs your own clock down while the other team's stands
still, and the first team whose clock reaches zero wins the round.

- **The point** is neutral and locked for the first 30 seconds of a round (the timer at the top says when it unlocks).
- **Capturing**: stand on the point with nobody from the other team on it. One player alone takes the **capture time**;
  more take less, as in Team Fortress 2 (two players are 1.5 times as fast, three 1.83 times, and so on). With players
  of both teams on it the point is **contested** and the capture stands still. The owners standing on their point push
  the other team's capture back, and on a neutral point a team first pushes back what the other team has captured.
  With nobody on it, capture progress drains away over the **capture decay** time (90 s for a whole capture).
- **Time added per capture**: each capture adds a few seconds (10 by default) to the capturing team's clock, never past
  its full time, so a team that loses the point late has to hold it a little longer when it takes it back. (Team
  Fortress 2 does not do this: set it to 0 for its rules.)
- **Overtime**: when the owners' clock runs out while the other team has capture progress or stands on the point, the
  round goes on until that progress has drained away (six times faster than usual) or the other team captures.
- **Respawning**: a knocked out player comes back at their team's spawn points after the **respawn time** (5 s),
  watching a teammate meanwhile (click for the next one).
- **Rounds**: the round's result shows for the round end pause, during which the losers cannot shoot. Then everyone
  starts the next round at their spawn points with what a new player carries. The first team to win the **rounds to
  win** (2) wins the match, and a new one starts.

The game shows both clocks at the top (the running one bright and outlined) either side of the point, which is drawn in
its owner's color and ringed by the capture progress; standing on the point shows a capture bar. A marker floats over
the point in the world, in its owner's color.

All of these are **Map settings** with King of the Hill chosen. In the editor, paint the point on the **Sites** layer
(`9`): `R` steps through bomb site A, B and **Hill** (green, marked H). The Spawn tool's **Team** button gives spawn points to
RED or BLU, and the buy menu works as in the other modes. The marker's pictures are tiles 27-29 of `textures.png`
(neutral, RED, BLU).

## Zombies power-ups

In Zombies, an enemy a player kills may drop a power-up (**Power-up drop chance**, 2% to start; 0 turns them off).
It floats where the enemy died for **Power-up lies for** seconds (30 to start), blinking in its last 5, and the first
player standing to walk into it picks it up for everyone. The big message names it.

| Power-up | |
|---|---|
| **Max ammo** | every player's guns get their spare rounds back (as many as the gun comes with; more are kept). Magazines stay as they are |
| **Insta-kill** | for **Insta-kill, 2x points** seconds (30 to start) any hit kills an enemy |
| **Double points** | for the same time hits, kills and rebuilding boards earn twice as much |
| **Nuke** | every enemy in the map dies, and every player gets $400 |
| **Carpenter** | every barricade is boarded up again, and every player gets $200. Never drops on a map without barricades |

Each has a picture in Map settings (click its row, then a tile in the atlas); set one to **never drops** to leave it
out. Insta-kill and double points show their time left under the round at the top of the screen.

## Gun Game

Everyone against everyone, climbing a ladder of guns. Every player starts holding the first gun on the map's **Gun Game
guns** list; each opponent they knock out takes that gun away and puts the next one in their hands, and the first to
knock someone out while holding the last gun wins. Killing yourself does not move you. The winner is announced for the
**winner shown for** time (nobody else can shoot meanwhile), then a new game starts with everyone back on the first gun.

- **The list**: in the Map settings with Gun Game chosen, add the map's guns in order with **+ Add a gun to the end**,
  change each rung's gun, and remove one with its header's button. A gun can be on it more than once.
- **Players start with** still applies: a knife there is kept the whole game, beside the ladder gun.
- **Respawn time** works as in free for all (0: straight back), and a player comes back on the gun they had.
- The buy menu stays closed, since buying guns would skip the ladder.

The game shows your place on the ladder at the top (red on the last gun), the next gun, and who is leading.

## Barriers (spawn protection)

A barrier lets one team through and stops everyone else, as Team Fortress 2's spawn room doors do: that team's players
walk through it and its bullets fly through it, while other teams' players, and their bullets, are stopped as by glass.
Blasts, the bomb and particles do not go through it at all, and a player on no team (free for all) is always stopped.
It is drawn as a see-through, striped field in the team's color (tiles 30 and 31 of `textures.png`).

In the editor, paint barriers on the **Sites** layer (`9`): `R` steps through bomb site A, B, the hill, then **barrier
team 1** (T, RED; marked |1) and **barrier team 2** (CT, BLU; marked |2). Put them across the doorways of a team's spawn
room. Barriers only work on the ground floor (floor 1); they fill its room from floor to ceiling.

## Layout

    main.py, map_editor.py, ...   game and editor source
    assets/                       textures.png (the main texture sheet), character.png (other players' pictures: make_character.py; the pictures of guns
                                  in their hands in sheets/weapons.png: make_held.py), texture_sheets.json (the global texture sheets:
                                  the main one and those in assets/sheets/), sounds/ (the sound effects: make_sounds.py), the enemies'
                                  sprite sheets (zombie.png), and baked/ (the sheets baked from 3D models: character3d, zombie3d:
                                  bake_sprites.py, seen in Blender with blender_model.py). assets/README.md explains the sprite sheets
    maps/                         map.json (default map) and the other maps the game lists; a map's own texture sheets are in
                                  its <name>_textures folder
    maps/tests/                   maps made for testing, which the game and editor do not list (items.json has
                                  pickups, guns.json guns, an inventory item and prefabs)
    tests/
