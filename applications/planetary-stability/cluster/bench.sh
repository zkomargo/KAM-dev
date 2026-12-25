#!/bin/bash
# bench.sh : speed of the serial generator: compiler settings, vector and scalar path. Every end state is compared with the published digest.
set -euo pipefail
. ${SS9_RUN:?}/env.sh
echo "$(uname -n) $(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2) ifma: $(grep -m1 -o avx512ifma /proc/cpuinfo || echo no) load $(cut -d' ' -f1 /proc/loadavg)"
W=$(mktemp -d /tmp/ss9-bench-XXXX); trap 'rm -rf $W' EXIT
cp -r $SS9_APP $W/app; rm -rf $W/app/formal/build; cd $W/app
python3 -B formal/million/producer.py && echo producer ok
python3 -B million/checkpoints.py $W/in
want() { python3 -B -c "import sys; sys.path.insert(0,'million'); import checkpoints as c; print(c.checkpoint('$1',$2))"; }
base="-std=c++20 -O3 -ffp-contract=off -Wno-unused-function -fno-math-errno -fwrapv -mprefer-vector-width=512 -DSTATE_DEG=66 -DFRAME_DEG=36"
one() { # LABEL BINARY SIDE YEAR
  mkdir -p $W/o; rm -f $W/o/*
  /usr/bin/time -f "%U %e" -o $W/t "$2" inputs/frame.txt 250 25 250 $W/o $W/in/$3/t$4.bin > $W/log 2> $W/err || { echo "$1 failed"; tail -3 $W/err; return; }
  got=$(sha256sum < $W/o/t$(($4+250)).bin | cut -c1-64)
  echo "$1 year $4: CPU $(cut -d' ' -f1 $W/t) s, wall $(cut -d' ' -f2 $W/t) s, digest $([ $got = $(want $3 $(($4+250))) ] && echo agrees || echo DIFFERS)"
}
for kind in adaptive fixed; do
  y=249750 side=later; [ $kind = fixed ] && y=0 side=early
  n=0
  for f in "-march=x86-64 -mtune=generic" "-march=x86-64-v3" "-march=x86-64-v3 -funroll-loops" "-march=native"; do
    n=$((n+1)); (cd formal/build/million/$kind && g++ $f $base driver.cpp -o $W/$kind$n)
    one "$kind [$f]" $W/$kind$n $side $y
    [ $n = 1 ] && SS9_FORCE_SCALAR=1 one "$kind [$f, scalar path]" $W/$kind$n $side $y
  done
done
true
