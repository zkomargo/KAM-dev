#!/usr/bin/env python3
"""Work through the proof tasks of an unpacked production kit on one node.

Several nodes can run this at the same time on a shared kit. A task is one
call of `./run work STAGE LEVEL SLOT --compact`; this script only chooses
tasks, limits how many run at once and keeps the records of failures. It
proves nothing. The kit checks every record again in `audit-stage` and `finish`.

Order: the lowest stage first, and in a stage one level after the other.
A claim is a directory made with mkdir. Its owner touches it; a claim that
was not touched for --stale minutes is free again. Finished years of a task
that was stopped are kept by the kit, so the next owner resumes there.
"""
from pathlib import Path
import argparse
import json
import os
import shutil
import signal
import socket
import subprocess as sp
import sys
import time

SLOTS = [2000, 3125, 196, 13, 1]     # per stage, see the worker guide of the kit
GROUP = [1, 25, 14, 13, 1]           # slots under one claim: joins take seconds
SPAN, STAGES = 50000, 20
TRIES = 3                            # the last try of a 25-year task uses full coefficients


def names(folder):
    try:
        return {e.name for e in os.scandir(folder)}
    except FileNotFoundError:
        return set()


class Kit:
    def __init__(self, root, stale):
        self.root, self.stale = root, 60*stale
        self.share = root/"work/share"
        self.claims, self.failed = self.share/"claims", self.share/"failed"
        for d in (self.claims, self.failed):
            d.mkdir(parents=True, exist_ok=True)
        self.identity = json.loads((root/"data/identity.json").read_text())

    def home(self, s):
        return self.root/f"work/proofs/stage{s:02d}"

    def done(self, s, level):
        got = names(self.home(s)/f"compact/level{level}")
        return {i for i in range(SLOTS[level]) if f"slot{i:05d}.xz" in got}

    def inputs_ready(self, s):
        y = (s+1)*SPAN
        return y <= self.identity["through"] or (self.root/f"work/inputs/to{y}/record.json").is_file()

    def tries(self):
        """Failed attempts per task."""
        out = {}
        for n in names(self.failed):
            key = n.rsplit(".", 1)[0]
            out[key] = out.get(key, 0)+1
        return out

    def claim(self, key):
        d = self.claims/key
        try:
            d.mkdir()
        except FileExistsError:
            try:
                if time.time()-d.stat().st_mtime < self.stale:
                    return False
                old = self.claims/f".old-{key}-{socket.gethostname()}-{os.getpid()}"
                d.rename(old)        # only one node can succeed
                shutil.rmtree(old, ignore_errors=True)
                d.mkdir()
            except (FileNotFoundError, FileExistsError):
                return False
        (d/"owner").write_text(f"{socket.gethostname()} {os.environ.get('SLURM_JOB_ID','')}\n")
        return True

    def release(self, key):
        shutil.rmtree(self.claims/key, ignore_errors=True)

    def open_tasks(self, stages):
        """Yield (key, list of argument lists) in the order of the work."""
        bad = self.tries()
        held = names(self.claims)
        for s in stages:
            if not (self.home(s)/"plan.json").is_file():
                key = f"s{s:02d}-plan"
                if self.inputs_ready(s) and bad.get(key, 0) < TRIES:
                    yield key, [["plan", str(s)]], held
                continue
            for level, total in enumerate(SLOTS):
                done = self.done(s, level)
                if len(done) == total:
                    continue
                for g in range(0, total, GROUP[level]):
                    todo = [i for i in range(g, min(g+GROUP[level], total)) if i not in done]
                    key = f"s{s:02d}-l{level}-{g:05d}"
                    n = bad.get(key, 0)
                    if not todo or n >= TRIES:
                        continue
                    more = ["--full-coefficients"] if level == 0 and n == TRIES-1 else []
                    yield key, [["work", str(s), str(level), str(i), "--compact", *more] for i in todo], held
                break                # the next level waits for this one

    def count(self, stages):
        bad = self.tries()
        rows = []
        for s in stages:
            if not (self.home(s)/"plan.json").is_file():
                rows.append(dict(stage=s, planned=False, inputs=self.inputs_ready(s)))
                continue
            rows.append(dict(stage=s, planned=True, done=[len(self.done(s, k)) for k in range(5)]))
        return dict(stages=rows, slots=SLOTS, claims=len([n for n in names(self.claims) if n[0] != "."]),
                    given_up=sorted(k for k, n in bad.items() if n >= TRIES), failures=sum(bad.values()))


class Runner:
    def __init__(self, kit, jobs, tmp, preload):
        self.kit, self.jobs, self.tmp = kit, jobs, tmp
        self.live = {}               # pid -> task
        self.env = dict(os.environ)
        if preload:
            self.env["LD_PRELOAD"] = preload
        self.row, self.good, self.bad, self.cpu, self.peak = 0, 0, 0, 0., 0

    def start(self, key, calls):
        n = min(set(range(self.jobs))-{t["seat"] for t in self.live.values()})
        tmp = self.tmp/f"seat{n}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        log = self.tmp/f"seat{n}.log"
        with log.open("wb") as out:
            p = sp.Popen(["./run", *calls[0]], cwd=self.kit.root, stdout=out, stderr=sp.STDOUT,
                         stdin=sp.DEVNULL, env=dict(self.env, TMPDIR=str(tmp)), start_new_session=True)
        # Keep p: subprocess collects a finished child whose object is gone, and its status would be lost.
        self.live[p.pid] = dict(process=p, key=key, calls=calls, seat=n, log=log, since=time.time())

    def ended(self):
        for pid in list(self.live):
            got, status, use = os.wait4(pid, os.WNOHANG)
            if got:
                t = self.live.pop(pid)
                t["process"].returncode = os.waitstatus_to_exitcode(status)
                yield t, status, use

    def reap(self):
        for t, status, use in self.ended():
            wall, cpu = time.time()-t["since"], use.ru_utime+use.ru_stime
            self.cpu += cpu
            self.peak = max(self.peak, use.ru_maxrss)
            call = " ".join(t["calls"][0])
            if status == 0:
                self.good += 1
                self.row = 0
                print(f"{time.strftime('%m-%d %T')} ok {call}: {cpu:.1f} CPU s, {wall:.1f} s, {use.ru_maxrss} KiB", flush=True)
                if len(t["calls"]) > 1:
                    self.start(t["key"], t["calls"][1:])
                    continue
            else:
                self.bad += 1
                self.row += 1
                text = t["log"].read_text(errors="replace")[-3000:]
                info = dict(call=call, status=status, node=socket.gethostname(), time=time.strftime("%F %T"),
                            cpu=round(cpu, 1), wall=round(wall, 1), output=text)
                mark = self.kit.failed/f"{t['key']}.{time.time_ns()}"
                mark.write_text(json.dumps(info, indent=1)+"\n")
                print(f"{time.strftime('%m-%d %T')} FAILED {call} (status {status}): {text.strip()[-400:]!r}", flush=True)
            self.kit.release(t["key"])

    def beat(self):
        for t in self.live.values():
            try:
                os.utime(self.kit.claims/t["key"])
            except FileNotFoundError:
                pass

    def stop(self):
        for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            for pid in list(self.live):
                try:
                    os.killpg(pid, sig)
                except ProcessLookupError:
                    pass
            end = time.time()+wait
            while self.live and time.time() < end:
                for t, _, _ in self.ended():
                    self.kit.release(t["key"])
                time.sleep(.2)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kit", type=Path)
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--minutes", type=float, default=60)
    p.add_argument("--stale", type=float, default=25, help="minutes until a silent claim is free again")
    p.add_argument("--idle", type=float, default=10, help="give up after this many minutes without any task")
    p.add_argument("--stages", type=int, nargs="+", default=list(range(STAGES)))
    p.add_argument("--tmp", type=Path, help="node-local folder, removed at the end")
    p.add_argument("--preload", help="library for LD_PRELOAD in the workers")
    p.add_argument("--stagger", type=float, default=.3, help="seconds between two starts")
    p.add_argument("--most", type=int, default=40, help="stop when this many failures are recorded in total")
    p.add_argument("--count", action="store_true", help="only print the progress")
    a = p.parse_args()
    kit = Kit(a.kit.resolve(), a.stale)
    if kit.identity["pilot"]:
        sys.exit("a pilot kit has no production tasks")
    if a.count:
        print(json.dumps(kit.count(a.stages)))
        return
    tmp = a.tmp or Path(f"/tmp/ss9-share-{os.getpid()}")
    tmp.mkdir(parents=True)
    run = Runner(kit, a.jobs, tmp, a.preload)
    begin = time.time()
    end = begin+60*a.minutes
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    code, beat, busy = 0, 0, time.time()
    try:
        while time.time() < end:
            run.reap()
            if time.time()-beat > 120:
                run.beat()
                beat = time.time()
            if run.row >= 10 or sum(kit.tries().values()) >= a.most:
                print("too many failures, stopping", flush=True)
                code = 4
                break
            if len(run.live) < a.jobs:
                for key, calls, held in kit.open_tasks(a.stages):
                    if key in held and time.time()-mtime(kit.claims/key) < kit.stale:
                        continue
                    if kit.claim(key):
                        run.start(key, calls)
                        time.sleep(a.stagger)
                    if len(run.live) >= a.jobs or time.time()-beat > 240:
                        break
            if run.live:
                busy = time.time()
            elif time.time()-busy > 60*a.idle:
                code = 3
                break
            time.sleep(5 if run.live else 20)
    except KeyboardInterrupt:
        code = 5
    finally:
        run.stop()
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"{socket.gethostname()}: {a.jobs} workers, {run.good} tasks done, {run.bad} failed, "
              f"{run.cpu/3600:.2f} CPU h in {(time.time()-begin)/3600:.2f} h, largest process {run.peak} KiB", flush=True)
    sys.exit(code)


def mtime(path):
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return 0


if __name__ == "__main__":
    main()
