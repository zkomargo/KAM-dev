#!/bin/bash
# ready.sh : test the production kit on a compute node, plan stages 0 to 4, submit the first jobs (SS9_THEN), then test the pilot kit.
set -euo pipefail
. ${SS9_RUN:?}/env.sh; umask 077
say "tests start on $(uname -n)"
export TMPDIR=/tmp/ss9-$SLURM_JOB_ID; mkdir $TMPDIR; trap 'rm -rf $TMPDIR' EXIT
cd $SS9_KIT
./run check; ./run jobs | cmp - $SS9_APP/cost/calendar/calendar.jsonl && echo "same calendar as in the repository"
./run smoke; ./run smoke --compact
for s in 0 1 2 3 4; do ./run plan $s; done; ./run work 4 0 1999 --compact --dry-run
say "PRODUCTION KIT READY: checks and smoke tests passed, stages 0 to 4 planned"
[ -z "${SS9_THEN:-}" ] || bash -c "$SS9_THEN"
cd $SS9_HOME/pilot/ss9-million
./run check; ./run smoke; SS9_FORCE_SCALAR=1 ./run smoke; ./run smoke --compact; ./run implication
say "pilot kit: check, smoke, scalar smoke, compact smoke and implication passed"
