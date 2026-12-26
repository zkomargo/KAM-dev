#!/usr/bin/env python3
"""Test of job.sh with a fake `squeue` and `sbatch`: which jobs it queues, what they wait for, and when it gives a slot back.

    python3 -I test_job.py        # needs bash and awk; no cluster
"""
import os
import pathlib
import subprocess
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ENV = '''export SS9_KIT=$SS9_RUN/kit SS9_LOGS=$SS9_RUN SS9_SBATCH= SS9_PRELOAD= SS9_WORKER_MB=1800 SS9_MAX_NODES=32
export SS9_MAX_WHOLE=${WHOLE:-1} SS9_MAX_PART=44 SS9_MAX_JOBS=15 USER=me
export SS9_REQUESTS="node big 96 0 7-00:00:00 02:00:00 ${COUNT:-} ${MOST_NODES:-}; part a 8 16500 2-00:00:00 02:00:00; part b 16 31000 2-00:00:00 02:00:00"
say() { echo "say $*"; }
'''
# The table has the columns number, name, queue, state, cores, start, as job.sh asks for them.
SQUEUE = '''#!/bin/bash
[ -e $SS9_RUN/down ] && exit 1
case "$*" in
  *%j*) cat $SS9_RUN/table;;
  *%D*) awk '$4=="RUNNING" {print ($8?$8:1)}' $SS9_RUN/table;;
  *%L*) echo 1:59:00;;
  *) cat $SS9_RUN/table;;
esac
'''
SBATCH = '''#!/bin/bash
echo "$*" >> $SS9_RUN/queued; echo 999
'''


def run(table, *args, job=None, down=False, end=False, **env):
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        (t / "bin").mkdir()
        for name, text in (("squeue", SQUEUE), ("sbatch", SBATCH)):
            (t / "bin" / name).write_text(text)
            (t / "bin" / name).chmod(0o755)
        (t / "env.sh").write_text(ENV)
        (t / "job.sh").write_text((HERE / "job.sh").read_text())
        (t / "table").write_text("".join(line + "\n" for line in table))
        if down:
            (t / "down").touch()
        if end:
            (t / "END").touch()
        # A started job ends here before it does any work: the rest needs Slurm and the kit.
        text = (t / "job.sh").read_text()
        assert text.count("\nT=/tmp/ss9-$SLURM_JOB_ID") == 1 and text.count("\n# Folders of our own") == 1
        (t / "job.sh").write_text(text.split("\n# Folders of our own")[0] + "\necho WORK $use\n")
        e = dict(os.environ, SS9_RUN=tmp, PATH=f"{t}/bin:{os.environ['PATH']}", **env)
        if job:
            e |= {"SLURM_JOB_ID": job[0], "SLURM_JOB_NAME": job[1]}
        r = subprocess.run(["bash", str(t / "job.sh"), *args], env=e, capture_output=True, text=True)
        queued = (t / "queued").read_text().splitlines() if (t / "queued").exists() else []
        jobs = {}
        for line in queued:
            o = dict(w[2:].split("=", 1) for w in line.split() if w.startswith("--") and "=" in w)
            new = o.get("dependency", "") + (" later" if "begin" in o else "")
            old = jobs.get(o["partition"])
            jobs[o["partition"]] = new if old is None else [*(old if isinstance(old, list) else [old]), new]
        assert not (t / "ensure.lock").exists()
        return r.stdout, jobs


A, B = ("a", "8", "16500", "2-00:00:00", "02:00:00"), ("b", "16", "31000", "2-00:00:00", "02:00:00")
NODE = ("node", "big", "96", "0", "7-00:00:00", "02:00:00")

# Nothing there: all requests are queued. Waiting jobs are not queued twice.
assert run([], "ensure")[1] == {"big": "", "a": "", "b": ""}
assert run(["1 ss9-part a PENDING 8 N/A", "2 ss9-node big PENDING 96 N/A"], "ensure")[1] == {"b": ""}
# A new job waits for the running one of its queue, also for one that hangs, and for the whole node at the limit.
two = ["1 ss9-node big RUNNING 96 2026-01-01T10:00:00", "2 ss9-part a RUNNING 8 2026-01-01T10:00:00",
       "3 ss9-part a RUNNING 8 2026-01-01T11:00:00"]
assert run(two, "ensure")[1] == {"big": "afterany:1", "a": "afterany:2,afterany:3", "b": ""}
assert run(two, "ensure", WHOLE="2")[1] == {"big": "afterany:1", "a": "afterany:2,afterany:3", "b": ""}
assert run(two, "ensure", WHOLE="2", COUNT="2")[1]["big"] == ["afterany:1", ""]
nodes = ["1 ss9-node big RUNNING 96 2026-01-01T10:00:00", "2 ss9-node other RUNNING 96 2026-01-01T10:00:00"]
assert run(nodes, "submit", *NODE, WHOLE="2")[1] == {"big": "afterany:1?afterany:2"}
# A starting job queues its successor and works.
out, jobs = run(two[:2], "part", *A, job=("2", "ss9-part"))
assert "WORK" in out and jobs == {"big": "afterany:1", "a": "afterany:2", "b": ""}, (out, jobs)
# With the file END it still works, but queues nothing.
out, jobs = run(two[:2], "part", *A, job=("2", "ss9-part"), end=True)
assert "WORK" in out and jobs == {} == run([], "ensure", end=True)[1], (out, jobs)
# The one that started later gives way, whatever its number, and the older one goes on.
out, jobs = run(two, "part", *A, job=("3", "ss9-part"))
assert "WORK" not in out and "job 2 runs in a" in out and jobs["a"].endswith(" later"), (out, jobs)
assert "WORK" in run(two, "part", *A, job=("2", "ss9-part"))[0]
swapped = [two[1].replace("10:00:00", "12:00:00"), two[2]]
assert "WORK" not in run(swapped, "part", *A, job=("2", "ss9-part"))[0]
assert "WORK" in run(swapped, "part", *A, job=("3", "ss9-part"))[0]
# Cores of shared nodes: 44 are allowed, more are not. A whole node does not count.
rest = ["1 ss9-node big RUNNING 96 2026-01-01T10:00:00", "2 ss9-part c RUNNING 28 2026-01-01T10:00:00",
        "4 ss9-part b RUNNING 16 2026-01-01T11:00:00"]
assert "WORK" in run(rest, "part", *B, job=("4", "ss9-part"))[0]
rest[1] = rest[1].replace("28", "29")
assert "29 cores of shared nodes are in use" in run(rest, "part", *B, job=("4", "ss9-part"))[0]
# A second whole node, and more nodes than the site allows.
out, jobs = run([nodes[1], "5 ss9-node big RUNNING 96 2026-01-01T12:00:00"], *NODE, job=("5", "ss9-node"))
assert "WORK" not in out and "1 whole nodes are in use" in out, out
many = [f"{100+i} other x RUNNING 40 2026-01-01T10:00:00" for i in range(32)]
assert "33 nodes" in run(many + ["5 ss9-node big RUNNING 96 2026-01-01T12:00:00"], *NODE, job=("5", "ss9-node"))[0]
# Several whole nodes in a queue. Each running job gets one successor of its own, and the free places are filled.
def big(*jobs):
    return [f"{i} ss9-node big {'RUNNING' if s < 'x' else 'PENDING'} 96 2026-01-01T{s if s < 'x' else '00'}:00:00 {d}" for i, s, d in jobs]
four = dict(WHOLE="30", COUNT="4")
def queued(jobs, **env):
    return run(big(*jobs), "ensure", **{**four, **env})[1].get("big", [])
assert queued([]) == [""]*4
assert queued([(1, "10", "(null)"), (2, "x", "(null)"), (3, "x", "(null)"), (4, "x", "(null)")]) == "afterany:1"
assert queued([(1, "10", "(null)"), (2, "11", "(null)"), (3, "x", "(null)"), (4, "x", "afterany:1(unfulfilled)")]) == ["afterany:2", ""]
assert queued([(i, "10", "(null)") for i in (1, 2, 11, 12)]+[(5, "x", "afterany:11(unfulfilled)")]) == ["afterany:1", "afterany:2", "afterany:12"]
assert queued([(i, "10", "(null)") for i in (1, 2, 3, 4)]+[(4+i, "x", f"afterany:{i}(unfulfilled)") for i in (1, 2, 3, 4)]) == []
assert queued([(1, "10", "(null)"), (2, "11", "(null)")], WHOLE="2") == ["afterany:1", "afterany:2", "afterany:1?afterany:2", "afterany:1?afterany:2"]
full = big(*[(i, f"1{i}", "(null)") for i in range(1, 6)])
assert "WORK" in run(full, *NODE, job=("4", "ss9-node"), **four)[0] and "runs in big" in run(full, *NODE, job=("5", "ss9-node"), **four)[0]
assert "WORK" in run(full, *NODE, job=("5", "ss9-node"), WHOLE="30", COUNT="5")[0]
# Jobs with several nodes. They keep what fits below the limits of this run and of the site.
def start(others, mine, whole, site=0):
    table = [f"{i+1} ss9-node other RUNNING 96 2026-01-01T10:00:00 (null) {n}" for i, n in enumerate(others)]
    table += [f"50 ss9-node big RUNNING 384 2026-01-01T12:00:00 (null) {mine}"]+[f"60 other x RUNNING 40 2026-01-01T10:00:00 (null) {site}"]*(site > 0)
    return run(table, *NODE, job=("50", "ss9-node"), WHOLE=str(whole), COUNT="3", MOST_NODES="4", SLURM_JOB_NUM_NODES=str(mine))[0]
assert "WORK 4" in start([3, 1], 4, 8) and "WORK 2" in start([3, 1], 4, 6) and "WORK 4" in start([], 4, 24, 28)
assert "4 whole nodes are in use" in start([3, 1], 4, 4) and "WORK 1" in start([], 4, 24, 31)
assert "36 nodes of the user" in start([], 4, 24, 32) and "WORK 1" in start([1], 1, 2)
# If `squeue` does not answer, nothing is queued blindly.
assert run([], "ensure", down=True)[1] == {}
print("all checks passed")
