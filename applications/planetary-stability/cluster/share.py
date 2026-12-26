#!/usr/bin/env python3
"""Work through the tasks of an unpacked production kit on one node.

Every job works in its own copy of the kit on node-local storage and calls
`./run work STAGE LEVEL SLOT --compact` and the other commands of the kit
there. On the shared file system a job creates two files at its start,
work/packs/JOB.pack and work/packs/JOB.log, and appends to them:

  JOB.pack  contents of finished files, one after the other
  JOB.log   one JSON line per event: claim, free, put (names, offsets, sizes
            and SHA-256 of files in the pack), fail, forgive, beat, end

No other file or folder is created there. A result exists when its line in the
log is complete; the pack is synced first. A claim holds while the job writes
lines, at least one every two minutes. If two jobs claim a task at the same
moment, the earlier claim wins; a task done twice does no harm.

This script chooses tasks and moves files. It proves nothing: the kit checks
every record again in `audit-stage`, `finish` and `audit`.

Order: the serial generator beside everything else, on a suitable node if one
is running, otherwise on one core of any job until such a node starts; the
lowest stage first; when the 2000 parts of a stage are done, one job makes all
its joins and runs `audit-stage`. Finished years of an interrupted part are
kept in the pack, and the next owner resumes there. Records written as plain
files below work/ by the kit itself are used as well.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess as sp
import sys
import time

SLOTS = [2000, 3125, 196, 13, 1]     # per stage, see the worker guide of the kit
GROUP = [1, 25, 14, 13, 1]           # joins take seconds, so one process makes several
SPAN, STAGES, SAVE, HORIZON = 50000, 20, 250, 1000000
FAST = "generator-fast"              # claimed by a job on a node that suits the generator
TRIES = 3                            # the last try of a 25-year part uses full coefficients


def entries(folder):
    try:
        return sorted(e.name for e in os.scandir(folder))
    except FileNotFoundError:
        return []


def stage(s):
    return f"proofs/stage{s:02d}"


def slot(s, level, i):
    return f"{stage(s)}/compact/level{level}/slot{i:05d}.xz"


def record(y):
    return f"inputs/to{y}/record.json"


def input_files(y):
    """Files of one interval of the generator, the record last."""
    return [f"inputs/to{y}/{n}" for n in (f"t{y-SAVE}.bin", f"t{y}.bin", "run.log", "timing.log", "record.json")]


def store(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(f".new-{path.name}")
    new.write_bytes(data)
    new.rename(path)


class Shared:
    """Results and claims of all jobs."""
    def __init__(self, kit, stale):
        self.kit, self.work, self.packs, self.stale = kit, kit/"work", kit/"work/packs", 60*stale
        self.files = {}              # name below work/ -> (job, offset, size, digest), None for a plain file
        self.partial = {}            # name of a 25-year part -> names of its finished years
        self.claims, self.last = {}, {}
        self.failed, self.forgiven = {}, {}        # times of failed attempts, and the last time they were forgiven
        self.read, self.handles = {}, {}
        self.job = None
        self.plain()
        self.refresh()

    def plain(self):
        """Results that the kit wrote to the shared folder itself."""
        for d in entries(self.work/"inputs"):
            if d.startswith("to"):
                for f in input_files(int(d[2:])):
                    self.files.setdefault(f, None)
        for d in entries(self.work/"proofs"):
            if not d.startswith("stage") or not (self.work/"proofs"/d/"plan.json").is_file():
                continue
            for f in ["plan.json", *("checkpoints/"+n for n in entries(self.work/"proofs"/d/"checkpoints"))]:
                self.files.setdefault(f"proofs/{d}/{f}", None)
            for level in range(5):
                home = f"proofs/{d}/compact/level{level}"
                for n in entries(self.work/home):
                    if n.startswith("slot") and n.endswith(".xz"):
                        self.files.setdefault(f"{home}/{n}", None)
                    elif n.endswith(".partial"):
                        self.partial.setdefault(f"{home}/{n[:-8]}.xz", [])

    def plain_claims(self):
        """Claims of jobs that still work in the shared folder: directories that are touched."""
        out = set()
        for name, folder, age in [(None, self.work/"share/claims", 1500), ("generator", self.work/"generator-lease", 600)]:
            for path in ([folder/n for n in entries(folder)] if name is None else [folder]):
                try:
                    if time.time()-path.stat().st_mtime < age:
                        out.add(name or path.name)
                except FileNotFoundError:
                    pass
        return out

    def refresh(self):
        for n in entries(self.packs):
            if not n.endswith(".log") or n[:-4] == self.job:
                continue
            at = self.read.get(n, 0)
            with open(self.packs/n, "rb") as f:
                f.seek(at)
                data = f.read()
            data = data[:data.rfind(b"\n")+1]
            self.read[n] = at+len(data)
            for line in data.splitlines():
                try:
                    r = json.loads(line)
                except ValueError:       # cut off when a node was lost
                    continue
                self.apply(n[:-4], r)

    def apply(self, job, r):
        self.last[job] = r["t"]
        mine = self.claims.setdefault(job, {})
        if r["k"] == "claim":
            mine.update({key: r["t"] for key in r["keys"]})
        elif r["k"] == "free":
            for key in r["keys"]:
                mine.pop(key, None)
        elif r["k"] == "fail":
            self.failed.setdefault(r["key"], []).append(r["t"])
        elif r["k"] == "forgive":
            self.forgiven.update({key: max(r["t"], self.forgiven.get(key, 0)) for key in r["keys"]})
        elif r["k"] in ("start", "end"):
            mine.clear()
        elif r["k"] == "put":
            for name, at, size, digest in r["files"]:
                if self.files.get(name) is None:
                    self.files[name] = (job, at, size, digest)
                if ".partial/" in name:
                    part = self.partial.setdefault(name.split(".partial/")[0]+".xz", [])
                    if name not in part:
                        part.append(name)

    def tries(self, key):
        """Failed attempts of a task."""
        return sum(t > self.forgiven.get(key, 0) for t in self.failed.get(key, []))

    def failures(self):
        return sum(map(self.tries, self.failed))

    def held(self):
        """Claims of the other jobs that are alive, with their times."""
        out = {}
        for job, keys in self.claims.items():
            if job != self.job and time.time()-self.last[job] < self.stale:
                for key, t in keys.items():
                    out[key] = min(out.get(key, (t, job)), (t, job))
        return out

    # Writing
    def open(self, job):
        self.packs.mkdir(parents=True, exist_ok=True)
        self.refresh()
        self.job = job
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        self.pack = os.open(self.packs/f"{job}.pack", flags, 0o600)
        self.log = os.open(self.packs/f"{job}.log", flags, 0o600)
        if os.fstat(self.log).st_size:
            os.write(self.log, b"\n")    # the last line may be cut off
        self.say("start", node=socket.gethostname())

    def say(self, kind, sync=False, **more):
        r = dict(t=round(time.time(), 2), k=kind, **more)
        write(self.log, json.dumps(r, separators=(",", ":")).encode()+b"\n")
        if sync:
            os.fsync(self.log)
        self.apply(self.job, r)

    def put(self, base, names):
        rows, self.end = [], os.fstat(self.pack).st_size
        for name in names:
            data = (base/name).read_bytes()
            write(self.pack, data)
            rows.append([name, self.end, len(data), hashlib.sha256(data).hexdigest()])
            self.end += len(data)
        os.fsync(self.pack)
        self.say("put", True, files=rows)

    # Reading
    def get(self, name, base):
        if (base/name).exists():
            return
        at = self.files[name]
        if at is None:
            data = (self.work/name).read_bytes()
        else:
            job, first, size, digest = at
            if job not in self.handles:
                self.handles[job] = open(self.packs/f"{job}.pack", "rb")
            f = self.handles[job]
            f.seek(first)
            data = f.read(size)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"damaged result {name} in {job}.pack")
        store(base/name, data)

    def parts(self, name):
        """Finished years of an interrupted 25-year part."""
        out = list(self.partial.get(name, []))
        folder = name[:-3]+".partial"
        have = {n.rsplit("/", 1)[1] for n in out}
        for n in entries(self.work/folder):
            if n.endswith(".xz") and not n.startswith(".") and n not in have:
                self.files.setdefault(f"{folder}/{n}", None)
                out.append(f"{folder}/{n}")
        return out


def write(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


class Kit:
    """The node-local copy."""
    def __init__(self, shared, root):
        self.shared, self.root, self.work = shared, root, root/"work"
        shutil.copytree(shared.kit, root, symlinks=True,
                        ignore=lambda d, names: ["work"] if Path(d) == shared.kit else [])
        if (root/"SHA256SUMS").exists():
            sp.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=root, check=True)
        self.through = json.loads((root/"data/identity.json").read_text())["through"]
        self.work.mkdir()

    def latest(self):
        """Last year of the unbroken sequence of checkpoints."""
        y = self.through
        while record(y+SAVE) in self.shared.files:
            y += SAVE
        return y

    def inputs(self, through):
        for y in range(self.through+SAVE, through+1, SAVE):
            if not (self.work/f"inputs/to{y}").exists():
                new = f"inputs/.fetch{y}"
                for name in input_files(y):
                    self.shared.get(name, self.work/new)
                (self.work/new/f"inputs/to{y}").rename(self.work/f"inputs/to{y}")
                shutil.rmtree(self.work/new)

    def plan(self, s):
        if not (self.work/stage(s)/"plan.json").exists():
            home = stage(s)+"/"
            for name in [n for n in self.shared.files if n.startswith(home+"checkpoints/")]+[home+"plan.json"]:
                self.shared.get(name, self.work)

    def records(self, s, levels):
        for level in levels:
            for i in range(SLOTS[level]):
                self.shared.get(slot(s, level, i), self.work)


class Runner:
    def __init__(self, kit, a, fast):
        self.kit, self.shared, self.a, self.fast = kit, kit.shared, a, fast
        self.live = {}               # pid -> task
        self.env = dict(os.environ)
        if a.preload:
            self.env["LD_PRELOAD"] = a.preload
        self.quit = False            # set by a signal, between two steps
        self.old = False             # were there jobs that write to the shared folder themselves?
        self.join = None             # the stage whose joins are made here
        self.generator, self.rest = None, 0
        self.row, self.good, self.bad, self.cpu, self.peak = 0, 0, 0, 0., 0

    def story(self, text):
        print(text, flush=True)
        if self.a.story:
            with open(self.a.story, "a") as f:
                f.write(f"{time.strftime('%m-%d %T')} {text}\n")

    def spawn(self, seat, command, env):
        tmp = self.a.tmp/seat
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        log = self.a.tmp/f"{seat}.log"
        with log.open("wb") as out:
            p = sp.Popen(command, cwd=self.kit.root, stdout=out, stderr=sp.STDOUT, stdin=sp.DEVNULL,
                         env=dict(env, TMPDIR=str(tmp)), start_new_session=True)
        # Keep p: subprocess collects a finished child whose object is gone, and its status would be lost.
        return dict(process=p, seat=seat, log=log, since=time.time())

    def start(self, key, calls):
        seat = next(n for n in (f"seat{i}" for i in range(self.a.jobs)) if n not in {t["seat"] for t in self.live.values()})
        script = " && ".join("./run "+c for c in calls)
        t = self.spawn(seat, ["bash", "-c", script], self.env)
        self.live[t["process"].pid] = dict(t, key=key, call=calls[0])
        time.sleep(self.a.stagger)

    # Choice of tasks. Every method returns the number of tasks it started.
    def free(self):
        return self.a.jobs-len(self.live)-(self.generator is not None and not self.fast)

    def ready(self, s):
        return (s+1)*SPAN <= self.kit.through or record((s+1)*SPAN) in self.shared.files

    def fill(self, left):
        free = self.free()
        if free > 0 and self.join is not None:
            free -= self.joins(free)
        if free <= 0:
            return
        sh = self.shared
        sh.refresh()
        old = sh.plain_claims()
        if old or self.old:
            sh.plain()
        self.old = bool(old)
        held, mine = {**sh.held(), **{k: None for k in old}}, sh.claims.get(sh.job, {})
        want = []
        for s in self.a.stages:
            if len(want) >= free:
                break
            if slot(s, 4, 0) in sh.files:
                continue
            if stage(s)+"/plan.json" not in sh.files:
                if self.ready(s):
                    want.append((f"s{s:02d}-plan", s, None))
                continue
            todo = [i for i in range(SLOTS[0]) if slot(s, 0, i) not in sh.files]
            if todo:
                want += [(f"s{s:02d}-l0-{i:05d}", s, i) for i in todo]
            elif self.join is None and left > 60*self.a.join_minutes:
                want.append((f"s{s:02d}-join", s, None))
            want = [w for w in want if w[0] not in held and w[0] not in mine and sh.tries(w[0]) < TRIES]
        want = want[:free]
        if not want:
            return
        sh.say("claim", keys=[w[0] for w in want])
        sh.refresh()                 # did another job claim one of them at the same moment, or just finish it?
        held, mine = sh.held(), sh.claims[sh.job]
        result = lambda w: slot(w[1], 0, w[2]) if w[2] is not None else stage(w[1])+"/plan.json" if w[0].endswith("plan") else slot(w[1], 4, 0)
        lost = [w[0] for w in want if w[0] in held and held[w[0]] < (mine[w[0]], sh.job) or result(w) in sh.files]
        if lost:
            sh.say("free", keys=lost)
        for key, s, i in want:
            if key in lost or self.quit:
                continue
            if key.endswith("plan"):
                self.kit.inputs((s+1)*SPAN)
                self.start(key, [f"plan {s}"])
            elif key.endswith("join"):
                self.story(f"joins of stage {s} (through year {(s+1)*SPAN}) start in job {sh.job}")
                self.kit.plan(s)
                self.kit.inputs((s+1)*SPAN)
                self.kit.records(s, [0])
                for name in self.middle(s):      # joins that an earlier job has made
                    if name in sh.files:
                        sh.get(name, self.kit.work)
                self.join = s
            else:
                self.kit.plan(s)
                for name in sh.parts(slot(s, 0, i)):
                    try:
                        sh.get(name, self.kit.work)
                    except FileNotFoundError:
                        pass
                more = " --full-coefficients" if sh.tries(key) == TRIES-1 else ""
                self.start(key, [f"work {s} 0 {i} --compact{more}"])

    def middle(self, s):
        """Joins of levels 1 to 3. They are saved as soon as they exist all, or when the job ends; level 4 only with the audit."""
        return [slot(s, k, i) for k in (1, 2, 3) for i in range(SLOTS[k])]

    def save_joins(self):
        names = [n for n in self.middle(self.join) if n not in self.shared.files and (self.kit.work/n).exists()]
        if names:
            self.shared.put(self.kit.work, names)

    def joins(self, free):
        """Joins of a stage, level after level, and its audit, in the local copy."""
        s, sh, n = self.join, self.shared, 0
        busy = {t["key"] for t in self.live.values()}
        for level in range(1, 5):
            have = set(entries(self.kit.work/stage(s)/f"compact/level{level}"))
            todo = [i for i in range(SLOTS[level]) if f"slot{i:05d}.xz" not in have]
            if not todo:
                continue
            if level == 4:
                self.save_joins()
            for g in sorted({i//GROUP[level] for i in todo}):
                key = f"s{s:02d}-l{level}-{g:05d}"
                if sh.tries(key) >= TRIES:
                    return self.give_up(key)
                if n < free and key not in busy:
                    self.start(key, [f"work {s} {level} {i} --compact" for i in todo if i//GROUP[level] == g])
                    n += 1
            return n
        key = f"s{s:02d}-audit"
        if sh.tries(key) >= TRIES:
            return self.give_up(key)
        if key not in busy:
            self.start(key, [f"audit-stage {s} --compact"])
            n += 1
        return n

    def give_up(self, key):
        s, self.join = self.join, None
        for _ in range(TRIES):
            self.shared.say("fail", key=f"s{s:02d}-join", call=key)
        self.story(f"FAILED: joins of stage {s}, task {key}")
        self.shared.say("free", keys=[f"s{s:02d}-join"])
        return 0

    # Results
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
            key, sh = t["key"], self.shared
            s, what = int(key[1:3]), key[4:]
            if status == 0:
                self.good, self.row = self.good+1, 0
                print(f"{time.strftime('%m-%d %T')} ok {t['call']}: {cpu:.1f} CPU s, {wall:.1f} s, {use.ru_maxrss} KiB", flush=True)
                if what == "plan":
                    home = self.kit.work/stage(s)
                    sh.put(self.kit.work, [f"{stage(s)}/checkpoints/{n}" for n in entries(home/"checkpoints")]+[stage(s)+"/plan.json"])
                    self.story(f"stage {s} is planned, through year {(s+1)*SPAN}")
                elif what[:2] == "l0":
                    name = slot(s, 0, int(what[3:]))
                    sh.put(self.kit.work, [name])
                    if self.join != s:
                        (self.kit.work/name).unlink()
                elif what == "audit":
                    self.finished(s, t["log"])
            else:
                self.bad, self.row = self.bad+1, self.row+1
                text = t["log"].read_text(errors="replace")[-3000:]
                sh.say("fail", True, key=key, call=t["call"], status=status, node=socket.gethostname(),
                       cpu=round(cpu, 1), wall=round(wall, 1), output=text)
                print(f"{time.strftime('%m-%d %T')} FAILED {t['call']} (status {status}): {text.strip()[-400:]!r}", flush=True)
            if key in sh.claims[sh.job]:
                sh.say("free", keys=[key])

    def finished(self, s, log):
        report = f"audits/stage{s:02d}.txt"
        store(self.kit.work/report, log.read_bytes())
        self.shared.put(self.kit.work, [report, *(n for n in self.middle(s) if n not in self.shared.files), slot(s, 4, 0)])
        self.join = None
        self.shared.say("free", keys=[f"s{s:02d}-join"])
        self.story(f"stage {s} is joined and audited, through year {(s+1)*SPAN}")
        shutil.rmtree(self.kit.work/stage(s)/"compact")
        if self.a.then:
            sp.run(["bash", "-c", self.a.then], stdin=sp.DEVNULL)

    # The generator: `./run prepare` in the local copy
    def generate(self):
        sh, g = self.shared, self.generator
        if g:
            self.publish_inputs()
            status = g["process"].poll()
            if status is None and not self.fast and time.time() > self.rest:
                self.rest = time.time()+60
                sh.refresh()
                if FAST in sh.held():
                    self.end_generator()
                    self.story(f"generator of job {sh.job} gives way at year {self.kit.latest()}")
                    sh.say("free", keys=["generator"])
            if status is None:
                return
            self.publish_inputs()
            self.generator = None
            year = self.kit.latest()
            if status == 0 and year == HORIZON:
                self.story(f"GENERATOR COMPLETE through year {year}")
            else:
                text = g["log"].read_text(errors="replace")[-1500:]
                sh.say("fail", key="generator", call="prepare", status=status, output=text)
                self.story(f"generator stopped with status {status} at year {year}: {text[-200:]!r}")
                self.rest = time.time()+300
            sh.say("free", keys=["generator"])
        if time.time() < self.rest or sh.tries("generator") >= 5 or record(HORIZON) in sh.files:
            return
        self.rest = time.time()+20
        sh.refresh()
        if self.fast and FAST not in sh.claims[sh.job]:
            sh.say("claim", keys=[FAST])
        if "generator" in sh.held() or "generator" in sh.plain_claims() or not self.fast and FAST in sh.held():
            return
        sh.plain()
        sh.say("claim", keys=["generator"])
        sh.refresh()
        other = sh.held().get("generator")
        if other and other < (sh.claims[sh.job]["generator"], sh.job):
            sh.say("free", keys=["generator"])
            return
        year = self.kit.latest()
        self.kit.inputs(year)
        self.story(f"generator starts in job {sh.job} on {socket.gethostname()} at year {year}")
        self.generator = self.spawn("generator", [*(self.a.generator_prefix.split() if self.fast else []), "./run", "prepare", str(HORIZON)], os.environ)

    def end_generator(self):
        p = self.generator["process"]
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
                p.wait(10)
            except (ProcessLookupError, PermissionError, sp.TimeoutExpired):
                pass
        self.publish_inputs()
        self.generator = None

    def publish_inputs(self):
        for d in entries(self.kit.work/"inputs"):
            if d.startswith("to") and record(int(d[2:])) not in self.shared.files:
                self.shared.put(self.kit.work, input_files(int(d[2:])))

    def stop(self):
        """End all processes, then keep what they have finished."""
        group = [t["process"].pid for t in self.live.values()]
        tasks = list(self.live.values())
        for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            for pid in group:
                try:
                    os.killpg(pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            end = time.time()+wait
            while self.live and time.time() < end:
                for _ in self.ended():
                    pass
                time.sleep(.2)
        keep = []
        for t in tasks:
            if t["key"][4:6] == "l0":
                name = slot(int(t["key"][1:3]), 0, int(t["key"][7:]))
                if (self.kit.work/name).exists():
                    keep.append(name)
                    continue
                folder = name[:-3]+".partial"
                keep += [f"{folder}/{n}" for n in entries(self.kit.work/folder) if n.endswith(".xz") and n[0] != "."
                         and f"{folder}/{n}" not in self.shared.files]
        if keep:
            self.shared.put(self.kit.work, keep)
        if self.join is not None:
            self.save_joins()
        if self.generator:
            self.end_generator()
            self.story(f"generator of job {self.shared.job} ends at year {self.kit.latest()}")
        self.shared.say("end", True)
        return len(keep)


def count(sh, stages):
    rows = []
    for s in stages:
        planned = stage(s)+"/plan.json" in sh.files
        rows.append(dict(stage=s, planned=planned, done=[sum(slot(s, k, i) in sh.files for i in range(n)) for k, n in enumerate(SLOTS)])
                    if planned else dict(stage=s, planned=False))
    now = time.time()
    return dict(stages=rows, slots=SLOTS, year=max([int(n.split("/")[1][2:]) for n in sh.files if n.startswith("inputs/")], default=None),
                jobs={j: len(k) for j, k in sh.claims.items() if now-sh.last[j] < sh.stale and k}, claims=len(sh.held())+len(sh.plain_claims()),
                given_up=sorted(k for k in sh.failed if sh.tries(k) >= TRIES), failures=sh.failures())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    run, logs = os.environ.get("SS9_RUN"), os.environ.get("SS9_LOGS")
    p.add_argument("kit", type=Path)
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--minutes", type=float, default=60)
    p.add_argument("--stale", type=float, default=15, help="minutes until the claims of a silent job are free again")
    p.add_argument("--idle", type=float, default=10, help="give up after this many minutes without any task")
    p.add_argument("--stages", type=int, nargs="+", default=list(range(STAGES)))
    p.add_argument("--tmp", type=Path, help="node-local folder, removed at the end")
    p.add_argument("--preload", help="library for LD_PRELOAD in the proof tasks")
    p.add_argument("--stagger", type=float, default=.3, help="seconds between two starts")
    p.add_argument("--join-minutes", type=float, default=40, help="time that must be left to start the joins of a stage")
    p.add_argument("--most", type=int, default=40, help="stop the proofs when this many failures are recorded in total")
    p.add_argument("--generator", choices=("fast", "spare", "no", "auto"), default="auto",
                   help="auto: fast on a whole node whose processor has AVX-512 IFMA, otherwise spare if there are 4 cores")
    p.add_argument("--generator-prefix", default="taskset -c 0", help="command in front of the fast generator")
    p.add_argument("--stop", type=Path, default=run and Path(run)/"STOP", help="no new proof task while this file exists")
    p.add_argument("--story", type=Path, default=logs and Path(logs)/"run.log", help="milestones are appended to this file")
    p.add_argument("--then", default=run and f"bash {run}/finish.sh check", help="command after each finished stage")
    p.add_argument("--count", action="store_true", help="only print the progress")
    p.add_argument("--forgive", nargs="+", metavar="KEY", help="only forget the failures of these tasks, named as in --count")
    p.add_argument("--joined", action="store_true", help="only print the last year of the stages that are complete")
    p.add_argument("--export", type=int, metavar="YEAR", help="only make a local copy with all records up to YEAR at --into")
    p.add_argument("--into", type=Path)
    a = p.parse_args()
    shared = Shared(a.kit.resolve(), a.stale)
    if a.count:
        print(json.dumps(count(shared, a.stages)))
        return
    if a.forgive:
        shared.open("forgiven")
        shared.say("forgive", True, keys=a.forgive)
        return
    if a.joined:
        print(SPAN*next((s for s in range(STAGES) if slot(s, 4, 0) not in shared.files), STAGES))
        return
    if a.export:
        kit = Kit(shared, a.into)
        kit.inputs(a.export)
        for s in range(a.export//SPAN):
            kit.plan(s)
            kit.records(s, range(5))
        return
    if json.loads((shared.kit/"data/identity.json").read_text())["pilot"]:
        sys.exit("a pilot kit has no production tasks")
    a.tmp = a.tmp or Path(f"/tmp/ss9-share-{os.getpid()}")
    a.tmp.mkdir(parents=True)
    begin = time.time()
    end = begin+60*a.minutes
    fast = a.generator == "fast" or a.generator == "auto" and a.jobs >= 64 and "avx512ifma" in Path("/proc/cpuinfo").read_text()
    generator = fast or a.generator == "spare" or a.generator == "auto" and a.jobs >= 4
    r, code, busy, look = None, 0, time.time(), 0
    try:
        kit = Kit(shared, a.tmp/"kit")
        shared.open(os.environ.get("SLURM_JOB_ID") or f"{socket.gethostname()}-{os.getpid()}")
        r = Runner(kit, a, fast)
        signal.signal(signal.SIGTERM, lambda *_: setattr(r, "quit", True))
        while time.time() < end and not r.quit:
            r.reap()
            if generator:
                r.generate()
            if time.time()-shared.last[shared.job] > 120:
                shared.say("beat")
            if code == 0 and (r.row >= 10 or shared.failures() >= a.most):
                code = 4
                r.story(f"STOP: too many failed tasks, seen by job {shared.job} on {socket.gethostname()}")
                if a.stop:
                    a.stop.touch()
            halt = code == 4 or bool(a.stop and a.stop.exists())
            if not halt and r.free() > 0 and (r.join is not None or time.time() > look):
                r.fill(end-time.time())
                look = time.time()+(5 if r.live else 20)
            if r.live or r.generator or r.join is not None and not halt:
                busy = time.time()
            elif halt and not generator:
                break
            elif time.time()-busy > 60*a.idle:
                code = code or 3
                break
            time.sleep(1 if r.join is not None else 3)
        code = 5 if r.quit else code
    finally:
        if r:
            kept = r.stop()
            print(f"{socket.gethostname()}: {a.jobs} workers, {r.good} tasks done, {r.bad} failed, {kept} files of unfinished tasks kept, "
                  f"{r.cpu/3600:.2f} CPU h in {(time.time()-begin)/3600:.2f} h, largest process {r.peak} KiB", flush=True)
        shutil.rmtree(a.tmp, ignore_errors=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
