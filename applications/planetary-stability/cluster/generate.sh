#!/bin/bash
# generate.sh MINUTES : the one serial generator of checkpoints, `./run prepare 1000000`, under a lease.
# A second copy waits until the first one stops, so a new job takes over without a gap.
set -uo pipefail
. ${SS9_RUN:?}/env.sh
KIT=$SS9_KIT L=$KIT/work/generator-lease end=$((SECONDS+60*$1)); umask 077
[ -e $KIT/work/inputs/to1000000/record.json ] && exit 0
mkdir -p $KIT/work/inputs
while ! mkdir $L 2>/dev/null; do
  [ $((end-SECONDS)) -gt 600 ] || exit 0
  if [ $(( $(date +%s)-$(stat -c %Y $L 2>/dev/null || date +%s) )) -gt 600 ]; then
    mv $L $L.old-$SLURM_JOB_ID 2>/dev/null && { say "generator lease of $(cat $L.old-$SLURM_JOB_ID/owner) was silent, taken by $SLURM_JOB_ID"; rm -rf $L.old-$SLURM_JOB_ID; }
  fi
  sleep 20
done
echo "job $SLURM_JOB_ID on $(uname -n)" > $L/owner
rm -rf $KIT/work/inputs/.partial-*       # left by a generator that was stopped in the middle of an interval
last() { ls $KIT/work/inputs | sed -n 's/^to//p' | sort -n | tail -1; }
( while sleep 60; do touch $L || exit; done ) & beat=$!
trap 'kill $beat 2>/dev/null; rm -rf $L' EXIT
say "generator starts in job $SLURM_JOB_ID on $(uname -n) at year $(last)"
for try in 1 2 3; do
  left=$((end-SECONDS)); [ $left -gt 300 ] || break
  (cd $KIT && TMPDIR=/tmp timeout -k 20 $left taskset -c 0 ./run prepare 1000000) >> $SS9_LOGS/generator-$SLURM_JOB_ID.log 2>&1; r=$?
  [ $r = 0 ] && { say "GENERATOR COMPLETE through year $(last)"; exit 0; }
  [ $r = 124 ] && break
  say "generator stopped with status $r at year $(last), try $try"; sleep 60
done
say "generator of job $SLURM_JOB_ID ends at year $(last)"
