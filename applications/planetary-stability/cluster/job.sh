#!/bin/bash
# job.sh submit KIND PARTITION CORES MEMORY TIME LEAST [SBATCH OPTIONS] : queue a job of the run (also from inside another job).
# job.sh KIND PARTITION ... : the job itself. It queues its own successor.
#   KIND    node   a whole node: proof tasks, and the serial generator if the processor has AVX-512 IFMA
#           part   some cores of a shared node: proof tasks only
#   MEMORY  in MB for shared queues, 0 for a whole node
#   TIME, LEAST  longest and shortest time slot that is accepted
# The site is described by the file env.sh next to this script; see env.example.sh.
set -uo pipefail
HERE=${SS9_RUN:?folder of env.sh}; . $HERE/env.sh
only=no; [ "$1" = submit ] && { only=yes; shift; }
KIND=$1 P=$2 CORES=$3 MEM=$4 TIME=$5 LEAST=$6
KIT=$SS9_KIT; umask 077
cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2-)
minutes() { squeue -h -j $SLURM_JOB_ID -o %L | awk -F'[-:]' '{n=NF; m=$(n-1); h=(n>2?$(n-2):0); d=(n>3?$(n-3):0); print 1440*d+60*h+m}'; }
submit() { # extra sbatch options
  local mem=; [ $MEM = 0 ] || mem=--mem=${MEM}M
  sbatch --parsable $SS9_SBATCH $mem --job-name=ss9-$KIND --partition=$P --nodes=1 --ntasks=1 --cpus-per-task=$CORES \
    --time=$TIME --time-min=$LEAST --output=$SS9_LOGS/%x-%j.log "$@" $HERE/job.sh $KIND $P $CORES $MEM $TIME $LEAST; }
[ $only = no ] || { shift 6; submit "$@"; exit; }
[ "${SLURM_JOB_NAME:-}" = ss9-$KIND ] || { echo "run this as a Slurm job, see job.sh submit"; exit 2; }

proofs=yes; [ -e $HERE/STOP ] && proofs=no       # a STOP file halts the proof tasks, not the generator
[ $proofs = no ] && [ $KIND = part ] && { say "$SLURM_JOB_ID: STOP file, nothing done"; exit 0; }
[ -e $KIT/work/proofs/stage00/plan.json ] || { submit --begin=now+20minutes > /dev/null; echo "the kit is not ready yet"; exit 0; }
# Limits of the site and of this run count all jobs of the user.
nodes=$(squeue -h -u $USER -t RUNNING -o %D | awk '{s+=$1} END {print s+0}')
if [ $KIND = part ]; then mine=$(squeue -h -u $USER -t RUNNING -n ss9-node,ss9-part -o %C | awk '{s+=$1} END {print s+0}') most=$SS9_MAX_CORES
else mine=$(squeue -h -u $USER -t RUNNING -n ss9-node -o %D | awk '{s+=$1} END {print s+0}') most=$SS9_MAX_WHOLE; fi
if [ "$nodes" -gt $SS9_MAX_NODES ] || [ "$mine" -gt $most ]; then
  say "$SLURM_JOB_ID: $nodes nodes in use, this run has $mine of $most: giving $CORES cores back"
  submit --begin=now+40minutes > /dev/null; exit 0
fi
# A queue in SS9_GAP is shared with another run. It serves until a whole node runs elsewhere, and then no longer.
gap=no; case " ${SS9_GAP:-} " in *" $P "*) gap=yes;; esac
if [ $gap = yes ] && [ $KIND = node ]; then
  other=$(squeue -h -u $USER -t RUNNING -n ss9-node -o "%A %P" | awk -v p=$P '$2!=p {print $1; exit}')
  [ -z "$other" ] || { say "$SLURM_JOB_ID: job $other has a whole node, $P is given up"; exit 0; }
fi
# One waiting successor per kind of request. A whole node in such a queue, or at the limit, waits for the end of this job.
after=; [ $KIND = node ] && { [ $gap = yes ] || [ "$mine" -ge $most ]; } && after=--dependency=afterany:$SLURM_JOB_ID
next() { [ $(squeue -h -u $USER -t PENDING -n ss9-$KIND -p $P -o %i | wc -l) -lt 1 ] &&
         [ $(squeue -h -u $USER -n ss9-node,ss9-part,ss9-finish -o %i | wc -l) -lt $SS9_MAX_JOBS ] && submit $after > /dev/null; true; }
MIN=$(( $(minutes)-3 )); began=$SECONDS
echo "$(date) $(uname -n)$cpu, $CORES cores, $MIN minutes"
[ $KIND = part ] || say "whole node: job $SLURM_JOB_ID starts on $(uname -n) in $P for $MIN minutes"
next
# Folders of our own jobs that were killed on this node. /tmp may be in memory, so they cost the other users too.
if live=$(squeue -h -u $USER -o %A); then
  for d in /tmp/ss9-*; do j=${d#/tmp/ss9-}
    case $j in ''|*[!0-9]*) ;; *) [ -O "$d" ] && ! grep -qx "$j" <<< "$live" && rm -rf "$d";; esac; done
fi
T=/tmp/ss9-$SLURM_JOB_ID; mkdir $T || exit 1; trap 'rm -rf $T' EXIT

gen= ; jobs=$CORES
if [ $KIND = node ]; then
  total=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo); fit=$(( (total-24000)/SS9_WORKER_MB ))
  if grep -q avx512ifma /proc/cpuinfo; then
    jobs=$((CORES-1)); bash $HERE/generate.sh $((MIN-1)) & gen=$!
  fi
else fit=$(( (MEM-2000)/SS9_WORKER_MB )); fi
[ $jobs -le $fit ] || jobs=$fit
( while sleep 60; do echo "$(date +%T) files $(cut -f1 /proc/sys/fs/file-nr) free $(free -m | awk '/Mem/ {print $7}')"; done ) > $T/watch & watch=$!
[ -z "$gen" ] || bind="taskset -c 1-$((CORES-1))"
r=0; [ $proofs = no ] || ${bind:-} python3 -I $HERE/share.py $KIT --jobs $jobs --minutes $MIN --tmp $T/work --preload "$SS9_PRELOAD" \
  --idle $([ $KIND = node ] && echo 20 || echo 5) || r=$?
[ -s $T/watch ] && echo "most open files $(sort -k3 -n $T/watch | tail -1 | cut -d' ' -f3), least free memory $(sort -k5 -n $T/watch | head -1 | cut -d' ' -f5) MB"
kill $watch 2>/dev/null
bash $HERE/finish.sh check
if [ $r = 4 ]; then
  touch $HERE/STOP; say "STOP: too many failed tasks, seen by job $SLURM_JOB_ID on $(uname -n)"
  [ -z "$gen" ] || wait $gen        # the generator does not depend on the proofs
elif [ -n "$gen" ] && kill -0 $gen 2>/dev/null; then
  # The proofs have caught up with the generator, which keeps its node. Look for new tasks until the end.
  while kill -0 $gen 2>/dev/null && [ $((MIN-(SECONDS-began)/60)) -gt 12 ]; do
    sleep 300; [ -e $HERE/STOP ] || ${bind:-} python3 -I $HERE/share.py $KIT --jobs $jobs --minutes $((MIN-(SECONDS-began)/60)) --tmp $T/work --preload "$SS9_PRELOAD" --idle 2 | tail -1
  done; wait $gen
fi
true
