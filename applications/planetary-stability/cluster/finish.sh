#!/bin/bash
# finish.sh check      submit the final step for each milestone whose stages are complete and that has no job yet
# finish.sh YEAR       (in a job) `finish YEAR` proves and imports, `audit YEAR` repeats all checks and the import. Here conclude.py does
#                      both with the stages side by side. At the end `./run audit YEAR` of the kit repeats everything once more.
# All work in a local copy of the kit with all records through YEAR, about 5 GB for each 50,000 years.
# The shared folder gets two files per milestone: work/results/YEAR.job and work/results/certifiedYEAR.tar.
set -uo pipefail
. ${SS9_RUN:?}/env.sh; umask 077
KIT=$SS9_KIT R=$SS9_KIT/work/results; mkdir -p "$R"
if [ $1 = check ]; then
  have=$(python3 -I -B $SS9_RUN/share.py $KIT --joined) || exit 1
  for year in $SS9_MILESTONES; do
    # The file is made only if it does not exist yet, so one job submits the step. It is empty until then.
    [ $year -le $have ] && (set -C; : > "$R/$year.job") 2>/dev/null || continue
    stages=$((year/50000)); cores=$((stages<2?2:stages))
    id=$(sbatch --parsable $SS9_SBATCH $SS9_FINISH --cpus-per-task=$cores --mem=$((16+7*stages))G --job-name=ss9-finish --nodes=1 --ntasks=1 \
      --output=$SS9_LOGS/%x-%j.log $SS9_RUN/finish.sh $year) || { say "FAILED: could not submit the final step for $year"; continue; }
    echo $id > "$R/$year.job"; say "all tasks through year $year are done, final step is job $id"
  done; exit 0
fi
year=$1 T=/tmp/ss9-${SLURM_JOB_ID:?}; mkdir -p $T/tmp $T/certified$year; trap 'rm -rf "${T:?}"' EXIT; export TMPDIR=$T/tmp
say "final step for $year years starts in job $SLURM_JOB_ID"
python3 -I -B $SS9_RUN/share.py $KIT --export $year --into $T/kit || { say "FINAL STEP FAILED: could not copy the records through year $year"; exit 1; }
cd $T/kit; r=0
for what in finish audit; do
  /usr/bin/time -v -o $T/certified$year/$what.time python3 -I -B $SS9_RUN/conclude.py $what $year ${SLURM_CPUS_PER_TASK:-1} \
      > $T/certified$year/$what.txt 2> $T/certified$year/$what.log ||
    { say "FINAL STEP FAILED: $what $year, see results/certified$year.tar: $(cat $T/certified$year/$what.txt $T/certified$year/$what.log | tail -c 300 | tr '\n' ' ')"; r=1; break; }
done
[ -d work/certified$year ] && cp -r work/certified$year/. $T/certified$year/
tar -C $T -cf $T/result.tar certified$year && cp $T/result.tar "$R/certified$year.tar"
[ $r = 0 ] || exit 1
say "PROVED IN LEAN: LongCertified.epoch and LongCertified.nearby for $year years, all checks and the import repeated by the audit"
if [ -n "${SS9_KEEP:-}" ]; then       # storage that is not purged
  mkdir -p $SS9_KEEP && cp $T/result.tar $SS9_KEEP/certified$year.tar && say "copied the result for $year years to permanent storage"
fi
/usr/bin/time -v -o $T/official.time ./run audit $year --compact > $T/official.txt 2>&1 || { say "FAILED: ./run audit $year: $(tail -c 300 $T/official.txt | tr '\n' ' ')"; exit 1; }
say "./run audit $year --compact agrees: $(grep -o '"olean": "[0-9a-f]*"}$' $T/official.txt)"
for d in "$R" ${SS9_KEEP:-}; do cp $T/official.txt $d/audit$year.txt; done
