#!/usr/bin/env python3
"""conclude.py finish|audit YEAR PROCESSES : `./run finish|audit YEAR --compact` with the stages checked side by side.

Run it in the root folder of a kit. `conclude_compact` of the kit checks the stages one after the other and then joins them. Here the same
function of the kit, `audited`, runs for each stage in a process of its own; everything else is the same call in the same order.
For a million years this takes less than an hour instead of a day. `./run audit YEAR --compact` accepts and repeats the result.
"""
from pathlib import Path
import multiprocessing
import sys
import tempfile
import time

sys.path.insert(0, "tools")
import compact
import conclusion
import kit


def one(job):
    i, reference, parent = job
    since = time.time()
    part = compact.audited(kit.worker(i, True, reference=reference), parent)
    print(f"stage {i} checked, {len(part.leaves)} years, {time.time()-since:.0f} s", file=sys.stderr, flush=True)
    return part


def main():
    action, year, processes = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    kit.need(action in ("finish", "audit") and processes > 0, "usage")
    kit.need(not kit.read(kit.DATA/"identity.json")["pilot"], "a sparse test kit cannot run production stages")
    kit.need(0 < year <= kit.HORIZON and year % kit.SPAN == 0, "target is a multiple of 50000 years")
    checker = kit.g.pin.verify()
    reference = kit.seeds(year)
    with tempfile.TemporaryDirectory() as name:
        with multiprocessing.get_context("fork").Pool(processes, maxtasksperchild=1) as pool:
            parts = pool.map(one, [(i, reference, Path(name)) for i in range(year//kit.SPAN)], chunksize=1)
        kit.need(sum(len(p.leaves) for p in parts) == year, "missing annual decisions")
        conclusion.physical(kit.WORK/f"certified{year}", parts, action == "audit")
    kit.need(kit.g.pin.verify() == checker, "changed checker")


if __name__ == "__main__":
    main()
