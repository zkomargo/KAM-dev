#!/usr/bin/env python3
"""Run one stage of a prepared proof plan (native/sjsu.py) on any number of whole nodes.

Same idea as passrun.py: a few large jobs, each with many processes, that take the next
unclaimed slot. Every slot is run by native/jobs.py, which builds the proof in node-local
storage, checks its statements and assumptions, and publishes it. A finished slot is left
alone. Nothing here enters a proof: the final audit rechecks every record.

Slots count from the epoch outward, with the two directions in turn. --chunk N finishes the
first N slots before the next N, so that the blocks of a shorter duration are complete early.

A slot that fails is recorded with its message in <plan>/failed-<stage>/ and skipped, so one
bad block does not stop the others. Remove its file there to try it again.
With --retry N a failure for want of files or memory on a node is tried again by itself.
"""
from __future__ import annotations

import argparse
import os
import resource
import sys
import time
from array import array
from bisect import bisect_left
from multiprocessing import Process, Value
from pathlib import Path


def take(folder, slot, stale):
    """Claims are files. One older than `stale` seconds can be retaken."""
    f = folder/str(slot)
    try:
        os.close(os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        pass
    try:
        if time.time()-f.stat().st_mtime < stale:
            return False
    except FileNotFoundError:
        return False
    os.utime(f)
    return True


def names(folder):
    try:
        with os.scandir(folder) as entries:
            return {e.name for e in entries}
    except FileNotFoundError:
        return set()


def todo(a, plan, stale):
    """Slots with no published proof, no recorded failure and no claim younger than `stale` seconds,
    and the number of slots left out for a young claim.

    One listing per directory, instead of several file tests per slot and process.
    """
    claims, failed = (names(plan.home/f"{n}-{a.stage}") for n in ("claims", "failed"))
    busy, listed, out = 0, {}, array("L")  # an array is shared by the forked processes, a list is not
    for slot in range(a.start, plan.shape.jobs[a.stage] if a.stop is None else a.stop, a.step):
        f = plan.folder(plan.shape.part(a.stage, slot))
        if f.parent not in listed:
            listed[f.parent] = names(f.parent)
        if f.name in listed[f.parent] or str(slot) in failed:
            continue
        if str(slot) in claims:
            try:
                if time.time()-(plan.home/f"claims-{a.stage}"/str(slot)).stat().st_mtime < stale:
                    busy += 1
                    continue
            except FileNotFoundError:
                pass
        out.append(slot)
    return out, busy


PASSING = ("failed to create file", "Too many open files", "No space left", "Cannot allocate memory",
           "Resource temporarily unavailable", "Input/output error", "Stale file handle")


def again(a):
    """Set aside the record of a failure that concerns the files or memory of a node, not the proof.

    The slot is then free again. After `retry` such records it stays failed. Returns the slots freed."""
    failed, old, freed = a.out/f"failed-{a.stage}", a.out/f"retried-{a.stage}", []
    old.mkdir(exist_ok=True)
    for name in names(failed):
        tries = sum((old/f"{name}.{k}").exists() for k in range(a.retry))
        try:
            if tries < a.retry and any(s in (failed/name).read_text(encoding="utf-8") for s in PASSING):
                os.rename(failed/name, old/f"{name}.{tries}")
                freed.append(int(name))
        except FileNotFoundError:  # another node was faster
            pass
    return freed


def ordered(slots, rank, ranks, chunk):
    """The free slots, chunk by chunk. Inside a chunk each node starts at its own place."""
    out, i, n = array("L"), 0, len(slots)
    while i < n:
        j = n if not chunk else bisect_left(slots, (slots[i]//chunk+1)*chunk, i)
        cut = i+rank*(j-i)//ranks
        out.extend(slots[cut:j])
        out.extend(slots[i:cut])
        i = j
    return out


def worker(a, plan, slots, place, k, deadline):
    import jobs
    claims, failed = (plan.home/f"{n}-{a.stage}" for n in ("claims", "failed"))
    n, me = len(slots), a.rank*a.jobs+k
    slowest, done, cpu, bad, began = 0.0, 0, 0.0, 0, time.time()
    while time.time()+1.15*slowest <= deadline and not (a.limit and done >= a.limit):
        with place.get_lock():  # the processes of a node walk through one list together
            i = place.value
            place.value = i+1
        if i >= n:
            break
        slot = slots[i]
        if plan.folder(plan.shape.part(a.stage, slot)).exists() or not take(claims, slot, 60*a.stale):
            continue
        t = time.time()
        try:
            cpu += jobs.run(plan, a.stage, slot)["cpu"]
            done += 1
        except Exception as exc:  # the message names the failing test
            (failed/str(slot)).write_text(f"{type(exc).__name__}: {exc}\nnode {os.uname().nodename}\n", encoding="utf-8")
            bad += 1
        slowest = max(slowest, time.time()-t)
    if done or bad:
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss/2**20
        print(f"{os.uname().nodename} worker {me}: {done} done, {bad} failed, "
              f"{cpu/max(done, 1):.1f} CPU s each, {(time.time()-began)/max(done+bad, 1):.1f} s wall each, "
              f"largest process {peak:.2f} GiB", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--native", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="directory of a prepared plan")
    p.add_argument("--stage", type=int, required=True)
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--stop", type=int)
    p.add_argument("--step", type=int, default=1, help="run every step-th slot only")
    p.add_argument("--jobs", type=int, default=1, help="processes on this node")
    p.add_argument("--left", action="store_true",
                   help="only print how many slots have no proof, are free to take, and have failed")
    p.add_argument("--limit", type=int, help="slots per process, for timing")
    p.add_argument("--rank", type=int, default=0)
    p.add_argument("--ranks", type=int, default=1)
    p.add_argument("--chunk", type=int, default=0, help="finish the slots in groups of this size, in order")
    p.add_argument("--minutes", type=float, default=1e9, help="take no slot that would end later")
    p.add_argument("--stale", type=float, default=60, help="minutes until a claim can be retaken")
    p.add_argument("--retry", type=int, default=0,
                   help="first free the slots that failed for want of files or memory, this often per slot")
    p.add_argument("--stagger", type=float, default=5,
                   help="seconds over which the processes start, to spread their memory peaks")
    a = p.parse_args()
    deadline = time.time()+60*a.minutes
    a.native, a.out = a.native.resolve(), a.out.resolve()
    for n in ("claims", "failed"):
        (a.out/f"{n}-{a.stage}").mkdir(exist_ok=True)
    if a.retry:
        again(a)
    sys.path.insert(0, str(a.native))
    from plan import Plan
    plan = Plan(a.out)
    slots, busy = todo(a, plan, 60*a.stale)
    if a.left:
        bad = len(names(a.out/f"failed-{a.stage}"))
        print(len(slots)+busy+bad, len(slots), bad)
        return
    print(f"stage {a.stage}: {len(slots)} slots free", flush=True)
    slots, place = ordered(slots, a.rank, a.ranks, a.chunk), Value("L", 0)
    pool = [Process(target=worker, args=(a, plan, slots, place, k, deadline)) for k in range(a.jobs)]
    for q in pool:
        q.start()
        time.sleep(a.stagger/a.jobs)
    for q in pool:
        q.join()
    if any(q.exitcode for q in pool):
        raise SystemExit("a worker process died")


if __name__ == "__main__":
    main()
