"""Numbers shared by the game, the physics and the map checks.

World units: one grid cell is 1 x 1. Default rooms are 1.0 tall (floor 0, ceiling 1.0),
which matches how walls looked before heights existed.
"""
GAME_NAME = "BOP"               # the game's name: window titles, the home screen's fallback title
TILE = 32                       # texture size in pixels
ATLAS_COLUMNS = 16              # tiles in one row of the texture atlas (assets/textures.png is 512 pixels wide)
SHEET_TILES = 256               # tiles in one texture sheet (16 x 16), so in each sheet's slot of the atlas (sheets.py)
MAX_SHEETS = 16                 # texture sheets a map can be drawn with, the main one included
MAX_TILE = MAX_SHEETS * SHEET_TILES - 1     # the highest atlas tile index (0-based) anything can name

# view
WIDTH, HEIGHT = 640, 360        # internal render resolution (16:9)
FOV_DEG = 66.0
MAX_DEPTH = 100.0               # farthest a ray looks: rays stop at the first wall, so this only costs on long open sight lines
FPS_CAP = 144                   # the game never runs faster than this many frames a second
FOG_DIST = 12.0                 # distance at which surfaces reach minimum brightness

# player
EYE_HEIGHT = 0.5                # eye above the feet
PLAYER_HEIGHT = 0.8             # needs this much space between floor and ceiling
PLAYER_RADIUS = 0.2             # how close the camera may get to a wall
STEP_HEIGHT = 0.3               # tallest ledge you can walk up (stairs of 0.25 are fine)
MOVE_SPEED = 3.0                # cells per second
SPRINT_MULTIPLIER = 1.6         # holding Shift with a movement key: MOVE_SPEED * this
CROUCH_HEIGHT = 0.55            # how tall a crouching player is (holding Ctrl); the eye stays as far under the head
CROUCH_MULTIPLIER = 0.5         # walking speed while crouched: MOVE_SPEED * this (no sprinting)
CROUCH_VIEW_SPEED = 2.0         # cells / second the view moves down or up as the player crouches or stands
CROUCH_SPREAD = 0.6             # a gun's spread while crouched on the ground: its spread * this
HEAD_ZONE = 0.67                # a hit this share of the way up a body or higher is to the head (the character
LEGS_ZONE = 0.28                # pictures' head is their top third), one below this share to the legs (see
                                # projectiles.hit_zone; only maps with hit zones on use them)
TURN_SPEED = 2.0                # radians per second (keyboard turning)
MOUSE_SENSITIVITY = 0.0025      # radians of turning per screen pixel the mouse moves
MAX_PITCH_DEG = 90.0            # how far up or down you can look (90 = straight up / down)
GRAVITY = 9.0
JUMP_SPEED = 2.6                # peak jump height = JUMP_SPEED^2 / (2 * GRAVITY), about 0.37
