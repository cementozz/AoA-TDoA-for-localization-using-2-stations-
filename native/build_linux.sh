#!/bin/sh
# Build the native RSPduo stream-callback library on Linux / Raspberry Pi OS (64-bit).
#   cd native && sh build_linux.sh
set -e
cd "$(dirname "$0")"
gcc -O2 -shared -fPIC -o rspduo_ring.so rspduo_ring.c
echo "built $(pwd)/rspduo_ring.so"
