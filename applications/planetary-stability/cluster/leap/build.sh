#!/bin/bash
# build.sh ENGINE OUTPUT : compile leap.cpp with the generated sources of an engine and the options of its generator.
# The teams of leap work on different steps at once, so the degrees pe and me become variables of each thread, in a copy.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
copy=$(mktemp -d); trap 'rm -rf "${copy:?}"' EXIT
cp "$1"/formal/build/million/adaptive/*.h* "$copy"
sed -i.old 's/^inline int pe=P,me=M;/inline thread_local int pe=P,me=M;/' "$copy/fixed.hpp"
[ "$(grep -c '^inline thread_local int pe=P,me=M;' "$copy/fixed.hpp")" = 1 ] || { echo "unexpected sources in $1"; exit 1; }
g++ -std=c++20 -O3 -march=x86-64 -mtune=generic -ffp-contract=off -Wall -Wextra -Wno-unused-function -Wno-psabi -fno-math-errno -fwrapv \
  -mprefer-vector-width=512 -DSTATE_DEG=66 -DFRAME_DEG=36 -pthread -I "$copy" "$here/leap.cpp" -o "$2"
