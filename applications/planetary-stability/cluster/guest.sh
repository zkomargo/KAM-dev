#!/bin/bash
# guest.sh : work for this run on one whole node of a Slurm job that belongs to another run of the same user.
# job.sh uses it too, with SS9_OWN set, on each node of a job with several nodes.
# The other run starts it on each node with SS9_RUN set, and MIN = minutes that are left. It needs SLURM_JOB_ID, SLURM_PROCID and
# SLURM_CPUS_ON_NODE. SS9_GUEST_CLEAN may name leftovers of the other run in /tmp, as a pattern for `find -name`. Only those that
# are newer than the start of the job are removed.
set -uo pipefail
. ${SS9_RUN:?folder of env.sh}/env.sh; umask 077
began=$SECONDS job=$SLURM_JOB_ID me=${SLURM_JOB_ID}n${SLURM_PROCID:-0} cores=$SLURM_CPUS_ON_NODE    # several nodes of a job need different names
# Above the limit of whole nodes the first nodes of this job are given back.
own=$(squeue -h -u $USER -n ss9-node -t RUNNING -o %D | awk '{s+=$1} END {print s+0}'); others=1; declare -F guests > /dev/null && others=$(guests)
[[ $own$others =~ ^[0-9]+$ && -n $others ]] || own=0 others=1                    # no count: start
if [ -z "${SS9_OWN:-}" ] && [ ${SLURM_PROCID:-0} -lt $((own+others-SS9_MAX_WHOLE)) ]; then say "guest $me: $own nodes and $others guests, given back"; exit 0; fi
if [ -n "${SS9_GUEST_CLEAN:-}" ]; then
  start=$(squeue -h -j $job -o %S) && [ -n "$start" ] &&
    find /tmp -maxdepth 1 -user $USER -name "$SS9_GUEST_CLEAN" ! -name 'sjsu-plan-*' -newermt "$start" -exec rm -rf {} + 2>/dev/null
fi
T=/tmp/ss9-$me; mkdir $T || exit 1; trap 'rm -rf "${T:?}"' EXIT
total=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo) fit=0 bind=
jobs=$cores; fit=$(( (total-24000)/SS9_WORKER_MB )); [ $jobs -le $fit ] || jobs=$fit
[ $cores -ge 64 ] && grep -q avx512ifma /proc/cpuinfo && jobs=$((cores-1)) bind="taskset -c 1-$((cores-1))"
say "whole node: guest $me starts on $(uname -n) with $jobs workers for $((MIN-4)) minutes"
state() { echo "$(date +%T) files $(cut -f1 /proc/sys/fs/file-nr) free $(free -m | awk '/Mem/ {print $7}') MB, waiting for a disk: $(ps -eo stat= | grep -c '^D')"; }
( while :; do for k in 1 2 3; do sleep 60; state >> $T/watch; done; tail -1 $T/watch; done ) & watch=$!
SLURM_JOB_ID=$me $bind python3 -I -B $SS9_RUN/share.py $SS9_KIT --jobs $jobs --minutes $((MIN-4-(SECONDS-began)/60)) --tmp $T/work \
  --preload "$SS9_PRELOAD" --idle 20 & run=$!
trap 'kill $run 2>/dev/null; wait $run; kill $watch 2>/dev/null; rm -rf "${T:?}"' TERM EXIT       # share.py saves unfinished work
wait $run; code=$?
[ -s $T/watch ] && echo "most open files $(sort -k3 -n $T/watch | tail -1 | cut -d' ' -f3), least free memory $(sort -k5 -n $T/watch | head -1 | cut -d' ' -f5) MB"
exit $code
