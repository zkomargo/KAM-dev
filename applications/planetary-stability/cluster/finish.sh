#!/bin/bash
# finish.sh check      submit the final step for each milestone whose stages are complete and that has no job yet
# finish.sh YEAR       (in a job) `finish YEAR` twice: once to prove and import, once more as an independent repeat
set -uo pipefail
. ${SS9_RUN:?}/env.sh; umask 077
KIT=$SS9_KIT; mkdir -p $KIT/work/share/milestones
if [ $1 = check ]; then
  for year in $SS9_MILESTONES; do
    [ -e $KIT/work/share/milestones/$year ] && continue
    ok=yes; for ((s=0;s<year/50000;s++)); do [ -e $KIT/work/proofs/stage$(printf %02d $s)/compact/level4/slot00000.xz ] || { ok=no; break; }; done
    [ $ok = yes ] && mkdir $KIT/work/share/milestones/$year 2>/dev/null || continue
    id=$(sbatch --parsable $SS9_SBATCH $SS9_FINISH --job-name=ss9-finish --nodes=1 --ntasks=1 --output=$SS9_LOGS/%x-%j.log $SS9_RUN/finish.sh $year) &&
      say "all tasks through year $year are done, final step is job $id" || { say "could not submit the final step for $year"; rmdir $KIT/work/share/milestones/$year; }
  done; exit 0
fi
year=$1; R=$KIT/work/share/milestones/$year; export TMPDIR=/tmp/ss9-$SLURM_JOB_ID; mkdir $TMPDIR; trap 'rm -rf $TMPDIR' EXIT
cd $KIT; say "final step for $year years starts in job $SLURM_JOB_ID"
for what in finish audit; do
  /usr/bin/time -v -o $R/$what.time ./run $what $year --compact > $R/$what.txt 2>&1 ||
    { say "FINAL STEP FAILED: $what $year, see $R/$what.txt: $(tail -c 300 $R/$what.txt | tr '\n' ' ')"; exit 1; }
done
say "PROVED IN LEAN: LongCertified.epoch and LongCertified.nearby for $year years, imported again by the audit"
if [ -n "${SS9_KEEP:-}" ]; then       # storage that is not purged
  mkdir -p $SS9_KEEP/certified$year && cp -r work/certified$year/. $R/. $SS9_KEEP/certified$year/ && say "copied the result for $year years to permanent storage"
fi
