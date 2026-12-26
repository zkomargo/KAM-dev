#!/bin/bash
# last.sh YEAR : (a Slurm job on a whole node) works like every other node of the run. As soon as all stages through YEAR are complete, it does
# the final step on this node. For the last milestone, because the other nodes run out of tasks and stop, and a new job may have to wait.
# Submit it by hand about two hours before the end, with the name ss9-finish:
#   sbatch $SS9_SBATCH --job-name=ss9-finish --partition=QUEUE --nodes=1 --ntasks=1 --cpus-per-task=CORES --time=... --output=... last.sh YEAR
# The job of `finish.sh check` is still submitted. If it starts later, it only does `./run audit`.
set -uo pipefail
. ${SS9_RUN:?folder of env.sh}/env.sh; umask 077
year=${1:?year} job=${SLURM_JOB_ID:?} began=$SECONDS cores=$SLURM_CPUS_ON_NODE bind=
minutes() { squeue -h -j $job -o %L | awk -F'[-:]' '{n=NF; m=$(n-1); h=(n>2?$(n-2):0); d=(n>3?$(n-3):0); print 1440*d+60*h+m}'; }
joined() { python3 -I -B $SS9_RUN/share.py $SS9_KIT --joined; }
T=/tmp/ss9-$job; mkdir $T || exit 1; trap 'rm -rf "${T:?}"' EXIT
jobs=$cores fit=$(( ($(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)-24000)/SS9_WORKER_MB )); [ $jobs -le $fit ] || jobs=$fit
[ $cores -ge 64 ] && grep -q avx512ifma /proc/cpuinfo && jobs=$((cores-1)) bind="taskset -c 1-$((cores-1))"
say "last node: job $job starts on $(uname -n) for $(minutes) minutes, final step for $year years when all stages are complete"
$bind python3 -I -B $SS9_RUN/share.py $SS9_KIT --jobs $jobs --minutes $(($(minutes)-6)) --tmp $T/work --preload "$SS9_PRELOAD" --idle 10000 & run=$!
trap 'kill $run 2>/dev/null; wait $run; rm -rf "${T:?}"' TERM EXIT       # share.py saves unfinished work
while kill -0 $run 2>/dev/null; do
  sleep ${SS9_LOOK:-60}; have=$(joined) || continue
  [ "$have" -ge $year ] && { kill $run; break; }
done
wait $run; trap - TERM EXIT; rm -rf "${T:?}"
[ "$(joined)" -ge $year ] || { say "last node: job $job ends before all stages are complete"; exit 1; }
SS9_NO_AUDIT=1 SLURM_JOB_ID=${job}f SLURM_CPUS_PER_TASK=$((year/50000)) bash $SS9_RUN/finish.sh $year
