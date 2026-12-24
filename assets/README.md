# Assets

What the game draws and plays, and the scripts that make them.

| File | What it is | Made by |
| --- | --- | --- |
| `textures.png` | The main texture sheet (walls, floors, items, particles) | by hand |
| `sheets/`, `texture_sheets.json` | The global texture sheets every map can use, and the list of them | by hand; `make_held.py` paints the held guns into `sheets/weapons.png` |
| `character.png` | Other players, drawn by hand: the colors `character3d` is baked in, and the players' look only if `character3d.png` is missing | `make_character.py`, then by hand |
| `zombie.png` | The default enemy sprite sheet, drawn by hand | by hand (`make_character.py` fills in missing rows) |
| `baked/character3d.png` + `.json` | Other players, baked from a 3D model: how the game draws them | `bake_sprites.py` |
| `baked/zombie3d.png` + `.json` | A zombie baked from a 3D model, for any enemy kind | `bake_sprites.py` |
| `sounds/` | The sound effects (`.wav`) and the sfxr settings they come from (`.json`) | `make_sounds.py` |

`baked/` holds only the sheets `bake_sprites.py` makes; everything in it is replaced on the next bake. Any other `.png`
here or in `baked/` laid out as a sprite sheet (below) is an enemy sprite sheet too, known by its file name without the
folder: it is listed under **Sprite sheet** in an enemy kind's settings (Map settings in the editor).

## Sprite sheets

A sprite sheet is a grid of 32 x 32 pictures of one character. Each **row** is one picture of the character, from
several **views** across: how it looks from the front, turned, in profile, from the back and so on. The game picks the
column from which way the character faces you, and the row from what it is doing.

### Hand-drawn sheets (`character.png`, `zombie.png`)

5 views across (front, turned a bit, profile facing left, turned away, back; the other three are these mirrored) and
6 rows down:

| Row | Picture |
| --- | --- |
| 1 | standing |
| 2 | crouching |
| 3 | walking: stepping with the viewer's left foot |
| 4 | walking: stepping with the viewer's right foot |
| 5 | attacking: winding up |
| 6 | attacking: striking |

Keep the figure's feet on the bottom edge and the background transparent. Paint anything that should take a player's
shirt color in pure magenta `(255, 0, 255)`. Darker shades of it (same red and blue, no green) take the same shade of
the shirt. A sheet with only some of the rows still works: the game makes the rest from its standing row (the walking
legs and attacking arms are moved and redrawn). To have those rows written into the file so you can touch them up:

    python make_character.py                      character.png
    python make_character.py assets/zombie.png    any other sheet laid out like it

These only add the rows a sheet is missing; they never change rows it has.

### Sheets with a layout file (`character3d.png`, `zombie3d.png`)

A sheet with a `.json` of the same name beside it is laid out as that says, so it can have all 8 views (none mirrored)
and as many pictures of each action as it likes. For example, `zombie3d.json`:

```json
{"views": 8, "standing": [0], "crouching": [1], "walking": [2, 3, 4, 5, 6, 7, 8, 9],
 "windup": [10, 11, 12], "strike": [13, 14, 15]}
```

- `views`: 5 (mirrored like the hand-drawn sheets) or 8 (front, then turning to face the viewer's left, back, right).
- One entry per action, listing its rows in the order they play. An action that is left out shows the standing rows,
  and `standing` is row 0 unless the file says otherwise.
- `looks` (optional): the angles, in degrees up (negative is down), that the sheet is drawn looking at. The sheet then
  has all its rows again for each angle, in that order, and the action entries count rows within one set.
  `character3d.json` has `"looks": [-60, -30, 0, 30, 60]`: its 10 rows looking 60 degrees down, then 10 rows looking
  30 degrees down, and so on (50 rows). Another player is drawn from the set nearest the angle they are looking at, so
  someone looking straight up shows the 60 degrees up set. Enemies always use the set looking ahead.

### How long each picture shows

The sheet only says which pictures there are. How long each one shows is up to the game, so a sheet with 8 pictures of
walking shows them over the same walk as one with 2:

| Action | When | Through its pictures over |
| --- | --- | --- |
| standing | not moving | (one picture) |
| crouching | holding Ctrl | (one picture) |
| walking | moving along the ground | every 1.2 cells walked (one step with each foot), so faster when sprinting (`character.WALK_CYCLE`) |
| windup | an enemy getting ready to attack | that attack's **windup** time (in its enemy kind's settings) |
| strike | right after an attack lands or misses | 0.25 seconds (`zombies.STRIKE_SHOWN`) |

Looking up and down is not an action. It picks the set of rows (`looks`, above), so a player looking down while
walking still walks.

## Sprites baked from 3D models

`character3d` and `zombie3d` come from 3D models: rigs of boxes posed and animated in code and drawn to look like the
hand-drawn sheets. Everything is drawn in pixels at the sheet's own size: square-on with no perspective, flat lighting
in a few steps, an outline around the figure and between its parts, and colors taken from `character.png` and
`zombie.png`.

**To change a model or its animation**, edit `bake_sprites.py` (the model is plain data and short functions, nothing
needs installing):

- `BONES`: the skeleton (each bone's parent and pivot) and the boxes on each bone, sized in sheet pixels.
- The pose functions (`walking`, `windup`, `strike`, `person_walking`, ...): each takes how far through the action it
  is (0 to 1) and gives each bone's turn.
- `MODELS`: each model's colors (which hand-drawn sheet they are taken from), its actions with how many pictures each
  is baked into, and the angles it is baked looking at. The player's are `(-60, -30, 0, 30, 60)`. Add angles for
  smoother steps; each one adds a full set of rows.
- `HEAD_LOOK`, `TORSO_LOOK`: how much of the angle looked at the head tilts and the body leans.

Then bake the sheets again (it takes a couple of seconds and rewrites both `.png` and `.json` in `baked/`):

    python bake_sprites.py                 all of them
    python bake_sprites.py zombie3d        just one

Don't edit the baked `.png` by hand: the next bake replaces it.

**To look at a model in 3D**, open it in Blender (4.4 or later):

    "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" --python blender_model.py
    "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" --python blender_model.py -- --model character3d

Blender opens with the model in a new scene. Press Space to play: the timeline plays each action in turn, with markers
naming them (for the player, then "looking", from all the way down to all the way up). Numpad 1 is the front view and numpad 0 is the camera the sheet is drawn from. The player's shirt shows as
the magenta the game recolors. Add `-- --save name.blend` to keep a copy. Blender only shows the model: changes made
there are not read back, so change `bake_sprites.py` and run the script again. It also leaves out what only the bake
draws: the outline, the steps of shading and the mottled skin.

**To use them in the game:**

- **Enemies**: in the editor's Map settings, set an enemy kind's **Sprite sheet** to `zombie3d`.
- **Players**: other players are always drawn from `character3d`. A rebaked sheet shows the next time the game
  starts.

**To add another baked enemy**, add a model to `MODELS` in `bake_sprites.py` (its own bones, or the same ones with its own
poses) and bake it. Its sheet then appears under Sprite sheet with the others.
