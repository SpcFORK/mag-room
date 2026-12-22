#!/bin/sh
# Build a standalone native executable embedding the interpreter, server,
# browser bundle, level data and real Unity-derived geometry/audio packs.
# Set MAGNOLIA to the interpreter if it is not on PATH.
set -e
cd "$(dirname "$0")/.."
M="${MAGNOLIA:-magnolia}"

"$M" build --web --entry src/client/main.oak --output web/app.js </dev/null

# Stage only text resources: assets/audio/*.mp3 are binary and are embedded as
# base64 inside assets/audio.json, which the browser decodes with Web Audio.
rm -rf dist/vfs
mkdir -p dist/vfs/src/games dist/vfs/web dist/vfs/data/levels dist/vfs/assets
# An __oak_entry__ manifest turns the pack into an embedded-source executable:
# imports resolve from the read-only VFS and ___packed_vfs() serves the assets.
printf 'server.oak' > dist/vfs/__oak_entry__
sed 's|fn readPack(path) fs.readFile(path)|fn readPack(path) ___packed_vfs().readFile(path)|' server.oak > dist/vfs/server.oak
cp src/*.oak dist/vfs/src/
cp src/games/*.oak dist/vfs/src/games/
cp web/index.html web/app.js web/style.css web/pack.js dist/vfs/web/
cp data/levels/*.json dist/vfs/data/levels/
cp assets/*.json dist/vfs/assets/

"$M" pack --entry server.oak --output dist/mag-room.new \
  --includeVFS '__oak_entry__:dist/vfs/__oak_entry__,server.oak:dist/vfs/server.oak,src:dist/vfs/src,web:dist/vfs/web,data/levels:dist/vfs/data/levels,assets:dist/vfs/assets' </dev/null
chmod +x dist/mag-room.new
mv -f dist/mag-room.new dist/mag-room
ls -lh dist/mag-room
