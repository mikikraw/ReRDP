#!/usr/bin/env bash
# Rebuild the experimental NVIDIA library that ships in src/rerdp/data/nvidia (x86_64, glibc 2.34 or newer).
set -eu
cd "$(dirname "$0")/../src/rerdp/data/nvidia"
gcc -O2 -Wall -Wextra -Werror -shared -fPIC -Wl,-z,relro,-z,now -s -o fast-present.so fast-present.c
