# Measurements on the cluster, 25 December 2026

## The official pilot measurement

`cost/calibrate.py measure` in a fresh pilot kit, one core on a node that other jobs were using. The two
folders hold the complete records; check them with `python3 -B cost/calibrate.py read FOLDER --ready 250000`.

| Processor | 25-year worker, CPU s | 250-year generator, CPU s | 16-year join, CPU s | Projected CPU-hours for a million years |
|---|---:|---:|---:|---:|
| Published reference (Ryzen 7 7700) | 841.77 | 102.63 | 0.53 | 9,961 |
| [EPYC 7643](epyc-7643/) | 1,169.08 | 370.61 | 1.95 | 15,188 |
| [Xeon Gold 6148](xeon-6148/) | 1,375.39 | 383.27 | 1.67 | 17,549 |

On both nodes all 25 proposals, endpoints, sources, assumption logs and compiled proof objects are identical
to those of the published pilot. The projections use 250,000 years of ready checkpoints and no reserve.

The engine was built here from the published sources, so its programs and its digest `fe7e4aa0bdf5d385…` differ
from the original ones. The shared library of Lean has the digest on record. The digest of the `lean` executable
itself differs from the record (`bf8d54e4…` against `9244f5f7…`) although version and commit agree. We have not
looked into the reason.

## The serial generator

CPU seconds for 250 years after year 249,750, from [generator.txt](generator.txt).

| Processor | Default path | Scalar path |
|---|---:|---:|
| Xeon CPU Max 9468, AVX-512 IFMA, idle node | 105.7 | 206.9 |
| EPYC 7643, no AVX-512, full node | 350.7 | 345.7 |
| Xeon Gold 6148, no IFMA, busy node | 386.6 | 386.9 |

All 24 completed runs gave the published end state. Other compiler options were between 8% faster and 15% slower.
On the processor with IFMA, where the generator runs, the best gained 1%, so the run uses the published options.

## States computed ahead

`leap/leap.cpp` on one Xeon CPU Max 9468 processor with 48 cores, 24 years after year 249,750, while proof workers used the other processor of the node.
The layout is the number of threads for the orbit and the gradient, and rows times columns of the matrix.

| Layout | Threads | ms per step | 250 years, s |
|---|---:|---:|---:|
| 9,5,3,7 | 35 | 0.357 | 11.4 |
| 15,6,3,4 | 33 | 0.367 | 11.7 |
| 12,6,3,7 | 39 | 0.284 | 9.1 |
| 15,4,3,7 | 40 | 0.240 | 7.7 |
| 15,6,3,7 | 42 | 0.252 | 8.1 |
| 22,5,3,7 | 48 | 0.237 | 7.6 |

The last column is calculated from the one before. These are single short runs. Two runs over 250 years, with disturbances by other processes, took 0.43 and 0.47 ms per step.
Their end states, for the years 250,000 and 170,250, have the published digests. The second one includes 57 rejected steps. In the run itself, the first
12 intervals took about 8 s each. The serial generator needs 3.3 ms per step on an idle node.

## A full node

Xeon CPU Max 9468 with 96 cores: one generator and 95 proof workers. The generator needs about 150 s for 250 years
there, 1.4 times the time on the idle node. The first 25-year tasks took about 1,700 CPU seconds each, including
the replay to their starting year. All workers together used 113 GB, temporary files in memory included, which is
1.2 GB each. The system had about 29,000 open files with `fewmaps.so`.

In its slot of eight hours such a node finished 1,593 tasks, none failed, with 718 CPU-hours. The largest process had 781 MB,
and at least 276 GB of memory stayed free.

On 26 December the first 25-year tasks between the years 50,000 and 100,000 took 1,683 s on average on such nodes with 95 workers, and 1,708 s on
a Xeon Gold 6148 node with 40 workers (382 and 34 tasks, wall time, 1.02 times the CPU time). That is 203 and 84 tasks an hour. These nodes also confirmed
states. At least 278 GB and 134 GB of memory stayed free, with at most 28,416 and 11,920 open files.

## The joins of a stage

A small test first: the first 205 parts of stage 0, their 341 joins of levels 1 to 3, and then the checks of `audit-stage` on them. All passed.
The checks took 8 ms for each year, 127 ms for a join of level 1 and 217 ms for one of level 2, which gives about 14 minutes for a whole stage.
The audit is serial. In the complete stage the 3,320 joins of levels 1 to 3 that were still missing took 7,824 CPU seconds.
Each process of level 1 makes 25 joins in about 68 s. `audit-stage` for the complete stage took 1,120 s on one busy Xeon Gold 6148 node.

The last step for 50,000 years, `finish` and then `audit`, took 978 s and 959 s on one busy Xeon Gold 6148 core, with 1.1 GB of memory.

## The first 250 years

`first250.json` is the output of `./run prefix 250` on this cluster, in a node-local copy of the production kit, from records of
the production run. Two node types gave the same result. The steps, the digest of the joined theorem and the digest of the log of assumptions are
equal to those in [`cost/early/verified.json`](../../cost/early/verified.json). The digest of the engine is not: it covers the `lean` executable,
which has a different digest here. This repeats a known result and adds nothing to the 275 years that were proved before.
