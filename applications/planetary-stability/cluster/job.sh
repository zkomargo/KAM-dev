#!/bin/bash
# job.sh ensure [SBATCH OPTIONS] : queue every request of SS9_REQUESTS that has no waiting job.
# job.sh submit KIND PARTITION CORES MEMORY TIME LEAST [SBATCH OPTIONS] : queue one job of the run.
# job.sh KIND PARTITION ... : the job itself. When it starts it does the same as `ensure`, so it also queues its own successor.
#   KIND    node   a whole node: proof tasks, and the serial generator on core 0 if the processor has AVX-512 IFMA
#           part   some cores of a shared node: proof tasks, and the generator if no whole node has it
#   MEMORY  in MB for shared queues, 0 for a whole node
#   TIME, LEAST  longest and shortest time slot that is accepted
# A request may end with the number of jobs and the most nodes of a job. With several nodes, guest.sh does the work on each.
# SS9_REQUESTS says how many jobs this run may have at the same time in each queue. SS9_MAX_PART and SS9_MAX_WHOLE limit the cores
# of shared nodes and the whole nodes in all queues together. The nodes of guest.sh count too if env.sh has a function `guests`
# that prints their number. Every running job has one waiting job that takes its place.
# The site is described by the file env.sh; see env.example.sh. The file END in the same folder ends the chain: no job queues another one.
set -uo pipefail
HERE=${SS9_RUN:?folder of env.sh}; . $HERE/env.sh
KIT=$SS9_KIT; umask 077
declare -F guests > /dev/null || guests() { echo 0; }                           # env.sh may count the nodes that guest.sh uses
minutes() { squeue -h -j $SLURM_JOB_ID -o %L | awk -F'[-:]' '{n=NF; m=$(n-1); h=(n>2?$(n-2):0); d=(n>3?$(n-3):0); print 1440*d+60*h+m}'; }
# Jobs of this run: number, kind, queue, state, cores, start, dependency, nodes.
ours() { squeue -h -u $USER -n ss9-node,ss9-part,ss9-finish -o "%A %j %P %T %C %S %E %D"; }
send() { # DEPENDENCY KIND PARTITION CORES MEMORY TIME LEAST [SBATCH OPTIONS]
  local after=$1 kind=$2 p=$3 cores=$4 mem=$5 time=$6 least=$7; shift 7
  sbatch --parsable $SS9_SBATCH $([ $mem = 0 ] || echo --mem=${mem}M) $([ $after = - ] || echo --dependency=$after) --job-name=ss9-$kind \
    --partition=$p --nodes=1 --ntasks-per-node=1 --cpus-per-task=$cores --time=$time --time-min=$least --output=$SS9_LOGS/%x-%j.log "$@" \
    $HERE/job.sh $kind $p $cores $mem $time $least < /dev/null; }
# One line with the dependency (or -) for every job that is missing in a queue. A new job waits for a running one of its queue that
# has no successor yet. If there are more running jobs than allowed, the last new job waits for all of them. At the limit of
# whole nodes it waits for any of them.
missing() { # JOBS KIND PARTITION COUNT ; COUNT "one": a job by hand
  awk -v k=ss9-$2 -v p=$3 -v count=$4 -v most=${MOST:=$((SS9_MAX_WHOLE-$(guests)))} '
    k=="ss9-node" && $2==k && $4=="RUNNING" {any=any (whole?"?":"") "afterany:" $1; whole+=($8?$8:1)}
    $2==k && $3==p && $4=="RUNNING" {run[++r]=$1}
    $2==k && $3==p && $4=="PENDING" {pend++; deps=deps " " $7}
    END { if (whole<most) any="-"
      if (count=="one") {m=1; if (k=="ss9-node") {print any; exit}} else m=count-pend
      for (i=1;i<=r;i++) if (!match(deps,"[: ]" run[i] "([^0-9]|$)")) left[++n]=run[i]
      for (i=1;i<=m;i++) {
        if (i>n) {print any; continue}
        d="afterany:" left[i]; if (i==m) for (q=i+1;q<=n;q++) d=d ",afterany:" left[q]
        print d } }' <<< "$1"; }
submit() { # KIND PARTITION CORES MEMORY TIME LEAST [SBATCH OPTIONS]
  local jobs; jobs=$(ours) && send $(missing "$jobs" $1 $2 one) "$@"; }
# Many jobs may start or end together, and each looks for missing jobs, so one after the other.
ensure() { # [SBATCH OPTIONS]
  [ ! -e $HERE/END ] || return 0
  local lock=$HERE/ensure.lock k
  for k in {1..40}; do
    if mkdir $lock 2>/dev/null; then ensure_locked "$@"; k=$?; rmdir $lock; return $k; fi
    [ -z "$(find $lock -maxdepth 0 -mmin +3 2>/dev/null)" ] || rmdir $lock 2>/dev/null
    sleep 2
  done; return 1; }
ensure_locked() {
  local jobs all kind p cores mem time least count most after; MOST=$((SS9_MAX_WHOLE-$(guests))); jobs=$(ours) || return 1; all=$(grep -c . <<< "$jobs")
  while read -r kind p cores mem time least count most; do
    [ -n "$kind" ] || continue
    [ $kind = part ] && [ -e $HERE/STOP ] && continue
    for after in $(missing "$jobs" $kind $p ${count:-1}); do
      [ $all -lt $SS9_MAX_JOBS ] && send $after $kind $p $cores $mem $time $least ${most:+--nodes=1-$most} "$@" && all=$((all+1))
    done
  done < <(tr ';' '\n' <<< "$SS9_REQUESTS"); true; }
case $1 in ensure|submit) "$@"; exit;; esac

KIND=$1 P=$2 CORES=$3 MEM=$4
cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2-)
[ "${SLURM_JOB_NAME:-}" = ss9-$KIND ] || { echo "run this as a Slurm job, see job.sh submit"; exit 2; }
# A STOP file halts the proof tasks, not the generator.
[ -e $HERE/STOP ] && [ $KIND = part ] && { say "$SLURM_JOB_ID: STOP file, nothing done"; exit 0; }
# Limits of the site (all jobs of the user) and of this run. The youngest job gives way.
# A job with several nodes keeps those that fit.
nodes=$(squeue -h -u $USER -t RUNNING -o %D | awk '{s+=$1} END {print s+0}') use=${SLURM_JOB_NUM_NODES:-1} whole=$((SS9_MAX_WHOLE-$(guests)))
[ "$nodes" -le $SS9_MAX_NODES ] || use=$((use-(nodes-SS9_MAX_NODES)))
count=$(tr ';' '\n' <<< "$SS9_REQUESTS" | awk -v k=$KIND -v p=$P '$1==k && $2==p {print ($7?$7:1)}')
over=$(ours | awk -v count=${count:-1000} -v k=ss9-$KIND -v p=$P -v me=$SLURM_JOB_ID -v cores=$CORES -v part=$SS9_MAX_PART -v whole=$whole '
  $4=="RUNNING" {if ($1==me) mine=$6 " " $1; else if ($2==k) {since[$1]=$6 " " $1; queue[$1]=$3; size[$1]=$5; w[$1]=($8?$8:1)}}
  END {for (i in since) if (mine=="" || since[i]<mine) {n+=w[i]; c+=size[i]; if (queue[i]==p) {q=i; same++}}
       if (same>=count) print "job " q " runs in " p
       else if (k=="ss9-node") {if (n>=whole) print n " whole nodes are in use, apart from guests"; else print "room " whole-n}
       else if (c+cores>part) print c " cores of shared nodes are in use"}')
case $over in room*) [ $use -le ${over#room } ] || use=${over#room }; over=;; esac
[ $use -gt 0 ] || over="$nodes nodes of the user are in use"
if [ -n "$over" ]; then say "$SLURM_JOB_ID: $over, $CORES cores given back"; ensure --begin=now+40minutes > /dev/null; exit 0; fi
MIN=$(( $(minutes)-3 )); began=$SECONDS
echo "$(date) $(uname -n)$cpu, $CORES cores, $MIN minutes"
[ $KIND = part ] || say "whole node: job $SLURM_JOB_ID starts on $(uname -n) in $P for $MIN minutes"
ensure > /dev/null
# Folders of our own jobs that were killed on this node. /tmp may be in memory, so they cost the other users too.
if live=$(squeue -h -u $USER -o %A); then
  for d in /tmp/ss9-*; do j=${d#/tmp/ss9-}; j=${j%n*}
    case $j in ''|*[!0-9]*) ;; *) [ -O "$d" ] && ! grep -qx "$j" <<< "$live" && rm -rf "$d";; esac; done
fi
T=/tmp/ss9-$SLURM_JOB_ID; mkdir $T || exit 1; trap 'rm -rf $T' EXIT
if [ $use -lt ${SLURM_JOB_NUM_NODES:-1} ]; then      # give the other nodes back; Slurm writes a file with the new variables
  say "job $SLURM_JOB_ID keeps $use of $SLURM_JOB_NUM_NODES nodes"
  cd $T && scontrol update JobId=$SLURM_JOB_ID NumNodes=$use && . $T/slurm_job_${SLURM_JOB_ID}_resize.sh; cd /tmp; unset SLURM_NTASKS SLURM_NPROCS
  [ "$SLURM_JOB_NUM_NODES $(squeue -h -j $SLURM_JOB_ID -o %D)" = "$use $use" ] || { say "$SLURM_JOB_ID: could not give nodes back, stops"; exit 1; }
fi
if [ $use -gt 1 ]; then
  SS9_OWN=1 MIN=$((MIN+3-(SECONDS-began)/60)) srun --kill-on-bad-exit=0 --nodes=$use --ntasks=$use --ntasks-per-node=1 --cpus-per-task=$CORES \
    --cpu-bind=none --chdir=/tmp bash $HERE/guest.sh & run=$!
  trap 'kill $run 2>/dev/null; wait $run; rm -rf $T' TERM EXIT
  wait $run; bash $HERE/finish.sh check; ensure > /dev/null; exit 0
fi

jobs=$CORES bind=
if [ $KIND = node ]; then
  total=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo); fit=$(( (total-24000)/SS9_WORKER_MB ))
  grep -q avx512ifma /proc/cpuinfo && jobs=$((CORES-1)) bind="taskset -c 1-$((CORES-1))"
else fit=$(( (MEM-2000)/SS9_WORKER_MB )); fi
[ $jobs -le $fit ] || jobs=$fit
( while sleep 60; do echo "$(date +%T) files $(cut -f1 /proc/sys/fs/file-nr) free $(free -m | awk '/Mem/ {print $7}')"; done ) > $T/watch & watch=$!
$bind python3 -I -B $HERE/share.py $KIT --jobs $jobs --minutes $((MIN-(SECONDS-began)/60)) --tmp $T/work --preload "$SS9_PRELOAD" \
  --idle $([ $KIND = node ] && echo 20 || echo 5) & run=$!
trap 'kill $run 2>/dev/null; wait $run; kill $watch 2>/dev/null; rm -rf $T' TERM EXIT      # share.py saves unfinished work
wait $run
[ -s $T/watch ] && echo "most open files $(sort -k3 -n $T/watch | tail -1 | cut -d' ' -f3), least free memory $(sort -k5 -n $T/watch | head -1 | cut -d' ' -f5) MB"
bash $HERE/finish.sh check
ensure > /dev/null
true
