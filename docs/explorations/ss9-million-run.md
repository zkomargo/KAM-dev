# The ten-body million-year run on a cluster

Run note, begun 25 December 2026. Baseline `346788fd7`. It records the production run prepared in
[`applications/planetary-stability`](../../applications/planetary-stability/README.md). The scripts and measurements are in
[`cluster`](../../applications/planetary-stability/cluster/README.md) there.

## What is proved and what is not

**Proved in Lean: 1,000,000 years from the epoch, since 26 December 2026, 14:45.** Before this run it was 275 years. The receipts are in
[`cluster/results`](../../applications/planetary-stability/cluster/results/README.md). `finish` and `audit` checked all records and imported the
theorem, on two nodes independently. The unchanged `./run audit` of the kit, on one core,
then repeated this and agreed at 18:13, as it had for each earlier milestone of this run.
Nothing longer than 1,000,000 years is proved.

The theorems are `LongCertified.epoch` and `LongCertified.nearby` for the model SS9-1969: Sun, Mercury to Neptune with
Earth and Moon as one mass, and Pluto, as Newtonian point masses, forward in time from JD 2440400.5. They
give existence and uniqueness of the motion, bounds on all distances and each osculating semimajor axis within 3% of its reference value.
`nearby` says the same for all initial states within 10⁻³² of that of the model, in the coordinates and the norm of the Lean statement.
They say nothing about relativity, other bodies or the uncertainty of the observations. The proofs use `native_decide` and trust the Lean compiler
as described in the application. A checkpoint of the generator is numerical data and proves nothing.

| Years from the epoch | Status |
|---:|---|
| 275 | proved earlier, published |
| 50,000 | **proved**, `finish` and `audit` passed on 26 December |
| 100,000 | **proved**, `finish` and `audit` passed on 26 December |
| 250,000 | **proved**, `finish` and `audit` passed on 26 December |
| 500,000 | **proved**, `finish` and `audit` passed on 26 December |
| 750,000 | **proved**, `finish` and `audit` passed on 26 December |
| 1,000,000 | **proved**, `finish` and `audit` passed on 26 December |

## Inputs

The 1,002 checkpoints through year 250,000 came from the co-author's archive `ss9-250000-inputs.tar`. Its digest, the
digest of each file and the complete audit agree with the values that were already in this repository, checked as in
[`TRANSFER.md`](../../applications/planetary-stability/reports/external/TRANSFER.md). The serial generator therefore starts at year 250,000.

## Cost and date

* The official measurement projects 15,200 to 17,500 CPU-hours on two node types. Full high-bandwidth nodes need about 1,700 CPU seconds
  per 25-year task, which is about 18,900 CPU-hours for 40,000 tasks. The published estimate was 10,000 to 13,500 on a faster processor.
* The serial generator needs about 150 s for 250 years on a full node with AVX-512 IFMA, about 5.2 days for the remaining 750,000 years.
  Since 26 December another program computes the states ahead, in about 8 s for 250 years, and the serial one confirms them, see below.
* The last step for 50,000 years took 16 minutes for `finish` and 16 minutes for `audit`, on one core. Both check every record, so for a million
  years they would take about 11 hours one after the other. [`conclude.py`](../../applications/planetary-stability/cluster/conclude.py) checks the stages side by side.
  For 100,000 years with two cores beside 95 workers it took 16 minutes for `finish` and 24 minutes for `audit`,
  for 250,000 years with five cores 13 and 12 minutes, for 500,000 with ten cores 12 and 11 minutes,
  and for 1,000,000 with twenty cores 15 and 13 minutes.
  The unchanged `./run audit` of the kit on one core took 102 minutes for 500,000 years and about 207 minutes for 1,000,000.

In the afternoon of 25 December one full node and a few shared cores finished 273 tasks in 74 minutes, about 220 per hour. At that rate the
40,000 tasks take 7.5 days, not counting queue waits. The date of the end depends mostly on the number of nodes.
In the morning of 26 December 17 to 20 full nodes, 16 of them with high-bandwidth memory, finished about 3,900 per hour,
and between 11:00 and noon 19 to 24 full nodes about 3,800 per hour. Each time a node changes jobs, it can take up to 25 minutes until its first tasks end.

The first job started on 25 December at 12:21. The last of the 40,000 tasks ended on 26 December at 13:55 and the last step at 14:45, 26 hours after the start.
The records of the 20 stages add up to 15,938 CPU-hours. The logs of the jobs list no failed proof task.

## Changes during the run

* **25 December, files on the shared disk.** The first version ran `./run work` directly in the shared kit. It created a folder and a file for each
  finished year, about 5,000 of each per hour and full node. Nodes of this run and of another one on the same cluster began to hang in
  `mkdir` and `open` for new files. Since then every job works in a node-local copy of the kit and appends its results to one pack
  file, see [`cluster/README.md`](../../applications/planetary-stability/cluster/README.md). The kit, the checker and the format of the records are unchanged.
* **25 December, hanging jobs.** Two jobs hung on two nodes before their script began. The run now has a list of the jobs it wants, and
  every job queues the missing ones, so such a job no longer ends a chain. Successors on shared nodes wait for the running job. Before, two jobs could run
  in one queue for a time, which was more than the run is meant to use.
* **25 December, joins.** The job that took the joins of the first stage had four cores and too little time left, and the first version of `share.py` would
  have lost them. The joins were made on the full node by a separate script with the same code and were audited on another node. Since then `share.py` saves
  finished joins, and the next job goes on from there.
* **26 December, states computed ahead.** The serial generator set the earliest possible end. [`leap.cpp`](../../applications/planetary-stability/cluster/leap/leap.cpp)
  computes the same states on many cores. The original generator then recomputes every interval of 250 years from these states, many intervals at the same
  time, and has to give the same end state bit by bit. The records in the kit are those of the original generator, as before.
  In this way the states of the last 750,000 years took one night. All 3,000 intervals were confirmed at the first attempt.
