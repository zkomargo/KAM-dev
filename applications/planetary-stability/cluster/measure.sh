#!/bin/bash
# measure.sh : the cost measurement of formal/README.md in a fresh pilot kit, on the node type where this job runs.
set -euo pipefail
. ${SS9_RUN:?}/env.sh; umask 077
W=$SS9_HOME/measure/$(uname -n)-$SLURM_JOB_ID; mkdir -p $W; export TMPDIR=/tmp/ss9-$SLURM_JOB_ID; mkdir $TMPDIR; trap 'rm -rf $TMPDIR' EXIT
(cd $SS9_HOME && sha256sum -c pilot.tar.gz.sha256); tar -xzf $SS9_HOME/pilot.tar.gz -C $W
cd $SS9_APP
python3 -B cost/calibrate.py measure $W/records --kit $W/ss9-million
python3 -B cost/calibrate.py read $W/records --workers 128 --margin 0 --ready 250000 > $W/estimate.json
python3 - $W/estimate.json <<'P' | { read -r line; say "measured on $(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2-): $line"; }
import json, sys
r = json.load(open(sys.argv[1]))
print(r["measured_cpu_seconds"], "projected", round(r["projection"]["cpu_hours"]), "CPU h, matching", r["matching_out_of_25"])
P
