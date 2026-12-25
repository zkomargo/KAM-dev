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
| [`job.sh`](job.sh) | One Slurm job. It keeps to the limits of the site, queues its successor and starts the two scripts below. |
| [`generate.sh`](generate.sh) | The one serial `./run prepare 1000000`, under a lease, so that a waiting job takes over when another one ends. |
| [`share.py`](share.py) | Runs proof tasks on the cores of one node: lowest stage first, one level after the other, with claims, retries and a brake. |
| [`finish.sh`](finish.sh) | When all stages of a milestone are complete: `finish` and then `audit`, and a copy of the result to permanent storage. |
| [`test_share.py`](test_share.py) | Tests `share.py` with a fake kit in a few seconds, without Lean or a cluster. |

## Start

```sh
export SS9_RUN=/path/to/run/scripts            # a copy of this folder with env.sh
sbatch ... $SS9_RUN/setup.sh                   # once; SS9_INPUTS must already be verified
sbatch ... $SS9_RUN/ready.sh                   # once, when setup.sh has ended
bash $SS9_RUN/job.sh submit node QUEUE 96 0 04:00:00 01:00:00       # whole node: generator and proofs
bash $SS9_RUN/job.sh submit part QUEUE 16 31000 2-00:00:00 02:00:00 # 16 cores of a shared node
python3 share.py KIT --count                   # progress, without starting anything
```

A queue named in `SS9_GAP` is shared with another run. A whole node there queues its successor with
`--dependency=afterany`, so it never holds two slots, and the queue is given up as soon as a whole node of this run
starts in another queue.

To halt the proof tasks, create the file `STOP` in `SS9_RUN`. The generator goes on. `share.py` creates
the same stop by itself after 10 failures in a row on one node or 40 in total. The reports of failed
attempts are in `work/share/failed` of the kit. Remove a task's reports to have it tried again.

## What to know before copying this

* **Generator.** It is serial and decides the earliest possible end. Put it on processors with AVX-512
  IFMA. The scalar path gives the same bytes and is several times slower; see
  [`measurements`](measurements/README.md).
* **Open files.** A Lean process that imports Mathlib keeps thousands of files mapped. On nodes with a
  low system limit about 20 of them exhaust it for everybody. [`fewmaps.c`](../../sjsu/conditioning/fewmaps.c)
  avoids that. It changes how files are read, not what is read.
* **Memory.** If `/tmp` is in memory, the temporary proposals of each worker count too.
* **Retries.** The third and last attempt of a 25-year task uses `--full-coefficients`, as the worker guide advises.
  A task that fails three times is left alone. Its stage then cannot be joined, and the final step for
  that stage never starts.
