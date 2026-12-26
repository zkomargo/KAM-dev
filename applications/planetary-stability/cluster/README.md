# Running the million years on a Slurm cluster

The worker kit in [`million/kit`](../million/kit/README.md) runs single tasks and has no scheduler.
These scripts choose the tasks and keep a run going by themselves on a shared cluster. They change
nothing in the kit, the checker or the theorem, and they prove nothing. A record counts only after
`./run finish YEAR --compact` has read it, checked its endpoints and assumptions and imported the
joined theorem.

| File | What it does |
|---|---|
| [`env.example.sh`](env.example.sh) | Paths, queues and limits of the site. Copy it to `env.sh`; the scripts have no paths of their own. |
| [`setup.sh`](setup.sh) | Builds the engine, the pilot kit and the production kit from checked inputs through year 250,000. |
| [`ready.sh`](ready.sh) | Runs `check`, `smoke` and `implication` on a compute node, plans stages 0 to 4, submits the first jobs. |
| [`measure.sh`](measure.sh) | The measurement of [`cost/calibrate.py`](../cost/calibrate.py) in a fresh pilot kit, on the node type where the job runs. |
| [`bench.sh`](bench.sh) | Speed of the serial generator on a node type, with each end state compared to the published digest. |
| [`job.sh`](job.sh) | One Slurm job. It keeps to the limits of the site and of the run, queues the waiting jobs that are missing and starts the script below. |
| [`share.py`](share.py) | Runs the proof tasks, the joins and audit of finished stages and the one serial generator in a node-local copy of the kit, with claims, retries and a brake. |
| [`finish.sh`](finish.sh) | When all stages of a milestone are complete: `finish` and then `audit` in a local copy of the kit, and a copy of the result to permanent storage. |
| [`test_job.py`](test_job.py) | Tests the limits and successors of `job.sh` with a fake `squeue` and `sbatch`. |
| [`test_share.py`](test_share.py) | Tests `share.py` with a fake kit in half a minute, without Lean or a cluster. |

## Start

```sh
export SS9_RUN=/path/to/run/scripts            # a copy of this folder with env.sh
sbatch ... $SS9_RUN/setup.sh                   # once; SS9_INPUTS must already be verified
sbatch ... $SS9_RUN/ready.sh                   # once, when setup.sh has ended
bash $SS9_RUN/job.sh ensure                    # queue the jobs of SS9_REQUESTS; ready.sh does this too
bash $SS9_RUN/job.sh submit node QUEUE 96 0 04:00:00 01:00:00       # one more job, by hand
python3 share.py KIT --count                   # progress, without starting anything
```

`SS9_REQUESTS` lists the jobs that the run wants, one for each queue. Every job queues the ones that are missing when
it starts and when it ends, so the run goes on if a job hangs before its script begins. A waiting job depends on
the running job whose place it takes (`--dependency=afterany`), so the run never holds two slots of shared nodes in one
queue, nor more than `SS9_MAX_WHOLE` whole nodes. A job that starts over a limit gives its cores back.

To halt the proof tasks, create the file `STOP` in `SS9_RUN`. The generator goes on. `share.py` creates
the same stop by itself after 10 failures in a row on one node or 40 in total. `share.py KIT --count`
names the tasks that were given up, and `share.py KIT --forgive TASK` has them tried again. The output of
failed attempts is in the logs described below.

## Files on the shared disk

The kit writes a folder and a file for each finished year. That is harmless on a workstation. One node with
95 workers creates about 5,000 folders and as many files per hour this way, and on our cluster nodes began to hang in
`mkdir` and `open` for new files. The hanging processes cannot be killed, so the scheduler takes the node out of service.

Therefore `share.py` copies the kit to node-local storage and runs `./run` there. On the shared disk a job creates two
files at its start and only appends to them: `work/packs/JOB.pack` holds the contents of finished files, and
`work/packs/JOB.log` one line for each claim, result, failure and sign of life. Each result has its SHA-256 in the
log, which is checked when another job reads it. Years of an unfinished task are saved in the same way when a job
ends. Results that `./run` itself has written to the shared `work/` folder are used too. Start
`share.py` with `python3 -I -B`: without `-B` Python may write `.pyc` files, and `-I` ignores `PYTHONDONTWRITEBYTECODE`. To get a normal folder with
all records through a given year, for `finish` or `audit` by hand, use

```sh
python3 share.py KIT --export 50000 --into /local/folder    # about 5 GB for each 50,000 years
```

## What to know before copying this

* **Generator.** It is serial and decides the earliest possible end. Put it on processors with AVX-512
  IFMA. The scalar path gives the same bytes and is two to four times slower; see
  [`measurements`](measurements/README.md). While no such node runs, another job of the run generates on one of its cores. It gives way
  when a suitable node starts.
* **Open files.** A Lean process that imports Mathlib keeps thousands of files mapped. On nodes with a
  low system limit about 20 of them exhaust it for everybody. [`fewmaps.c`](../../sjsu/conditioning/fewmaps.c)
  avoids that. It changes how files are read, not what is read.
* **Memory.** If `/tmp` is in memory, the temporary proposals of each worker and the local copy of the kit count too.
  The joins of a stage need about 5 GB for its records. If the job ends too early, finished joins are kept and the next
  job goes on from there.
* **Retries.** The third and last attempt of a 25-year task uses `--full-coefficients`, as the worker guide advises.
  A task that fails three times is left alone. Its stage then cannot be joined, and the final step for
  that stage never starts.
