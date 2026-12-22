# mag-room

## Missing work

- No meshes, textures, lightmaps or audio from the source build. Rooms are drawn
  from collision shapes with simple baked shading.
- No avatar animation.
- No VR or touch controls.
- Trees have trunks only.
- The Kart Track has no karts.
- Ball and star spawn positions are not exported from the source build.
- The two template scenes in the source build are not ported.
- Online play uses HTTP polling, and the server trusts client movement.
- Browser tests are not in the repository; browser checks so far were headless.
- Frame rate on large outdoor maps has not been optimised or measured on a GPU.

The 2017 Rec Room activities, ported to [Magnolia](https://github.com/SpcFORK/magnolia).
This is a fan recreation, not affiliated with Rec Room Inc. / Against Gravity.

The room layouts and rules follow
[vrchat-rec-rooms](https://github.com/SpcFORK/vrchat-rec-rooms)
(branch `arena/752ec7ec-vrchat-rec-rooms`). All visuals and sounds are drawn or
synthesised by this code; no original meshes, textures or audio are included.
`data/levels` holds collision boxes, terrain heights and gameplay markers
derived from the original build.

## Rooms

Locker Room (hub), Dorm, Dodgeball, Paddleball, Shield Soccer, Paintball
(River, Homestead, Quarry), Disc Golf, Disc Golf Mini, 3D Charades, Epic Quest,
Event Room and the Kart Track prototype.

## Run it

Magnolia must be built from
[PR #8](https://github.com/SpcFORK/magnolia/pull/8), branch
`arena/13fb0762-magnolia` (tested at `c9b221f`). At the time of writing, `main`
could not load the standard library.

```sh
git clone -b arena/13fb0762-magnolia https://github.com/SpcFORK/magnolia
(cd magnolia && go build -o magnolia .)

export MAGNOLIA=$PWD/magnolia/magnolia
cd mag-room
./scripts/build.sh              # writes web/app.js
$MAGNOLIA server.oak 8080       # then open http://localhost:8080
```

Solo play runs entirely in the browser, with bots. Tick **Online** to share
rooms through the server.

## Controls

| Input | Action |
|---|---|
| WASD, Shift, Space | move, sprint, jump |
| mouse (click to capture, or drag) / left and right arrows | look |
| left click | throw, shoot, swing or draw (hold to charge a throw) |
| E / right click | interact |
| Enter, J, T, M, B, X | start, join, switch team, mode, bots, stop |
| G, K | charades: got it, skip |
| R, Q | respawn, menu |

## Layout

- `src/sim.oak`, `src/games/` – game rules, shared by browser and server
- `src/world.oak`, `src/geo.oak` – collision, movement, pathing
- `src/client/` – WebGL renderer, input, HUD
- `server.oak` – static files and `POST /api/sync`
- `tools/` – level extraction (`terrain_dump.py` needs UnityPy; the rest is Magnolia)
- `test/sim.test.oak` – headless bot matches on the real level data

```sh
$MAGNOLIA test/sim.test.oak               # all rooms, about 40 s
$MAGNOLIA test/sim.test.oak dodgeball     # one room
```

## Recent engine changes

- Locker Room portals are kept out of the view straight ahead of spawn.
- The game keeps normal speed at low frame rates (down to about 4 fps).
- Mouse movement spikes are capped, and the first movement after a pointer lock
  change is ignored.
- Other players and balls are smoothed between server updates.
- Switching rooms or closing the page removes the player at once.
- `POST /api/sync` returns a private `token`. A client must send it back with its
  `pid` to control that player, or to leave with `leave: true`.
