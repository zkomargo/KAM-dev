#!/usr/bin/env python3
"""Test tasks, claims, retries, resumption, joins and the generator with a fake kit. No Lean, no cluster."""
from pathlib import Path
import json
import os
import signal
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
FAKE = '''#!/usr/bin/env python3
import os, sys, time
from pathlib import Path
root = Path(__file__).resolve().parent
work = root/"work"
a = sys.argv[1:]
nap = lambda: time.sleep(float(os.environ.get("FAKE_SLEEP", ".02")))
def log(s): os.write(os.open(os.environ["FAKE_CALLS"], os.O_WRONLY | os.O_CREAT | os.O_APPEND), (s+"\\n").encode())
def new(f, text): f.parent.mkdir(parents=True, exist_ok=True); t = f.with_name(".tmp-"+f.name); t.write_text(text); t.rename(f)
def inputs(through):
    for y in range(250250, through+1, 250):
        assert (work/f"inputs/to{y}/t{y}.bin").read_text() == str(y), y
if not Path(os.environ["TMPDIR"]).is_dir(): sys.exit("no TMPDIR")
sizes = [40, 50, 4, 1, 1]
if a[0] == "prepare":
    y = 250250
    while y <= int(os.environ["FAKE_LAST"]):
        d = work/f"inputs/to{y}"
        if not d.exists():
            if y > 250250: assert (work/f"inputs/to{y-250}/t{y-250}.bin").read_text() == str(y-250)
            nap(); t = work/f"inputs/.partial-{y}"
            for n in (f"t{y-250}.bin", f"t{y}.bin", "run.log", "timing.log", "record.json"): new(t/n, str(y) if n == f"t{y}.bin" else n)
            t.rename(d); log(f"generator {y}")
        y += 250
    time.sleep(1000)
s = int(a[1]); home = work/f"proofs/stage{s:02d}"
if a[0] == "plan":
    inputs((s+1)*50000); log(f"plan {s}")
    new(home/"checkpoints/t0.bin", "0"); new(home/"plan.json", "{}"); sys.exit()
assert (home/"plan.json").exists() and (home/"checkpoints/t0.bin").read_text() == "0"
have = lambda level: all((home/f"compact/level{level}/slot{k:05d}.xz").read_text() == f"{s} {level} {k}" for k in range(sizes[level]))
if a[0] == "audit-stage":
    inputs((s+1)*50000); assert all(have(k) for k in range(5)); log(f"audit {s}"); print("audited"); sys.exit()
level, i = map(int, a[2:4])
if level: assert have(level-1), "a level started too early"
f = home/f"compact/level{level}/slot{i:05d}.xz"
if level == 0:
    part = f.with_suffix(".partial")/"first.xz"
    if part.exists(): assert part.read_text() == "year"; log(f"resumed {s} {i}")
    else: new(part, "year")
nap()
if (s, level, i) == (0, 0, 7) and "--full-coefficients" not in a: log("fail"); sys.exit("rejected")
if (s, level, i) == (1, 0, 3): log("fail"); sys.exit("always rejected")
new(f, f"{s} {level} {i}"); log(" ".join(a[1:4]))
'''

# A state is the text of its year. The program of leap.cpp and interval.py read a state and go on from there.
LEAP = '''#!/usr/bin/env python3
import os, sys, time
from pathlib import Path
years, save, out, start = int(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]).read_text()
assert sys.argv[5:7] == ["3", "2"]
for y in range(int(start)+save, min(int(start)+years, int(os.environ["FAKE_LAST"]))+1, save):
    t = out/f"t{y}.bin.partial"; t.write_text("wrong" if str(y) == os.environ.get("FAKE_WRONG") else str(y)); t.rename(out/f"t{y}.bin"); time.sleep(.005)
time.sleep(1000)
'''
INTERVAL = '''
import os, sys, time
from pathlib import Path
y, d = int(sys.argv[2]), Path(f"work/inputs/to{sys.argv[2]}")
if Path(sys.argv[1]).read_text() != str(y-250): sys.exit("bad start")
time.sleep(.1 if y % 1000 else .5); p = d.with_name(f".partial-{y}"); p.mkdir(parents=True)
for n in (f"t{y-250}.bin", f"t{y}.bin", "run.log", "timing.log", "record.json"): (p/n).write_text(str(y) if n == f"t{y}.bin" else n)
p.rename(d); os.write(os.open(os.environ["FAKE_CALLS"], os.O_WRONLY | os.O_CREAT | os.O_APPEND), f"interval {y}\\n".encode())
'''


def leap(d, small):
    """States of leap are confirmed in any order, a stage waits for all of them, and a wrong state is found."""
    kit, calls = d/"kit2", d/"calls2"
    (kit/"data/later").mkdir(parents=True)
    (kit/"data/identity.json").write_text(json.dumps(dict(pilot=False, through=250000)))
    (kit/"data/later/t250000.bin").write_text("250000")
    (kit/"run").write_text(FAKE)
    (kit/"run").chmod(0o700)
    (d/"leap").write_text(LEAP)
    (d/"leap").chmod(0o700)
    (d/"interval").write_text(INTERVAL)

    def runner(name, stages, *more, **env):
        return sp.Popen([sys.executable, "-B", small, kit, "--tmp", d/name, "--stagger", "0", "--story", d/"story2", "--stop", d/"STOP2", "--stages",
                         *map(str, stages), "--leap", d/"leap", "--leap-threads", "3", "--leap-layout", "3 2", "--interval", d/"interval", "--join-minutes", "0", *more],
                        stdout=sp.PIPE, stderr=sp.STDOUT, text=True, env=dict(os.environ, FAKE_CALLS=str(calls), **env))

    def count():
        return json.loads(sp.check_output([sys.executable, "-B", small, kit, "--count", "--stages", "5", "6"]))
    lines = lambda: calls.read_text().splitlines() if calls.exists() else []
    fast = runner("v", [5], "--jobs", "4", "--generator", "fast", "--minutes", "3", FAKE_LAST="301000")
    slow = runner("w", [5], "--jobs", "4", "--generator", "auto", "--minutes", "3")
    while "audit 5" not in lines():
        assert fast.poll() is None and slow.poll() is None, (fast.communicate(), slow.communicate())
        time.sleep(.2)
    n = count()
    assert n["stages"][0]["done"] == [40, 50, 4, 1, 1] and n["year"] >= 300000 and n["leap"] == 301000 and n["failures"] == 0, n
    made = [c for c in lines() if c.startswith("interval")]
    first = next(i for i, c in enumerate(lines()) if c == "plan 5")
    assert len(made) == len(set(made)) and {f"interval {y}" for y in range(250250, 300001, 250)} <= set(lines()[:first]), made
    assert not any(c.startswith("generator") for c in lines()) and made != sorted(made)
    assert lines().count("plan 5") <= 2, "the same job plans a stage twice"
    for q in (fast, slow):
        q.send_signal(signal.SIGTERM)
        q.communicate(timeout=60)
    # A new version of the program is taken while the job runs.
    p = runner("y", [6], "--jobs", "4", "--generator", "fast", "--minutes", "3", FAKE_LAST="301500")
    while count()["leap"] != 301500 or count()["intervals"]:
        assert p.poll() is None, p.communicate()
        time.sleep(.2)
    (d/"leap.args").write_text("4 4 2")
    (d/"leap").write_text(LEAP.replace('["3", "2"]', '["4", "2"]').replace('int(os.environ["FAKE_LAST"])', "301750"))
    while count()["year"] != 301750:
        assert p.poll() is None, p.communicate()
        time.sleep(.2)
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=60)
    assert "takes a new version of leap at year 301500" in (d/"story2").read_text() and count()["failures"] == 0
    (d/"leap.args").unlink()
    (d/"leap").write_text(LEAP)
    # The next one goes on after the last state. The wrong one fails three times, and nothing after it counts.
    p = runner("x", [6], "--jobs", "4", "--generator", "fast", "--minutes", "3", FAKE_LAST="303000", FAKE_WRONG="302000")
    while count()["given_up"] != ["in-0302000", "in-0302250"]:
        assert p.poll() is None, p.communicate()
        time.sleep(.2)
    time.sleep(1)
    n = count()
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=60)
    assert n["year"] == 301750 and "does not reach the state of leap for year 302000" in (d/"story2").read_text(), n
    assert "leap starts" in (d/"story2").read_text() and "at year 301750 with 3 threads" in (d/"story2").read_text()


def main():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d).resolve()
        kit, calls = d/"kit", d/"calls"
        work = kit/"work"
        (kit/"data").mkdir(parents=True)
        (kit/"data/identity.json").write_text(json.dumps(dict(pilot=False, through=250000)))
        (kit/"run").write_text(FAKE)
        (kit/"run").chmod(0o700)
        small = d/"share_small.py"
        code = (HERE/"share.py").read_text()
        for a, b in (("[2000, 3125, 196, 13, 1]", "[40, 50, 4, 1, 1]"), ("time.sleep(1 if r.join is not None else 3)", "time.sleep(.05)"),
                     ("(5 if len(shared.held()) < 500 else 15)", ".1"), ("self.rest = time.time()+20", "self.rest = time.time()+.2"),
                     ("self.rest = time.time()+60", "self.rest = time.time()+.2"), ("default=.3, help=\"seconds between the claim", "default=.1, help=\"seconds between the claim")):
            assert a in code, a
            code = code.replace(a, b)
        small.write_text(code)

        def runner(name, stages, *more, **env):
            stages = [str(s) for s in stages]
            return sp.Popen([sys.executable, "-B", small, kit, "--tmp", d/name, "--stagger", "0", "--generator-prefix", "",
                             "--story", d/"story", "--stop", d/"STOP", "--generator", "no", "--stages", *stages, *more], stdout=sp.PIPE, stderr=sp.STDOUT,
                            text=True, env=dict(os.environ, FAKE_CALLS=str(calls), **env))

        def end(p, code):
            out = p.communicate(timeout=120)[0]
            assert p.returncode == code, (p.returncode, out)
            return out

        def lines():
            return calls.read_text().splitlines() if calls.exists() else []

        def count(*stages):
            return json.loads(sp.check_output([sys.executable, "-B", small, kit, "--count", "--stages", *stages]))

        def shared():
            return sorted(str(f.relative_to(work)) for f in work.rglob("*"))

        # Records that the kit wrote itself: a finished part, a year of another one, a live claim of an old job.
        old = work/"proofs/stage00"
        for name, text in [("plan.json", "{}"), ("checkpoints/t0.bin", "0"), ("compact/level0/slot00000.xz", "0 0 0"),
                           ("compact/level0/slot00001.partial/first.xz", "year")]:
            (old/name).parent.mkdir(parents=True, exist_ok=True)
            (old/name).write_text(text)
        (work/"share/claims/s00-l0-00002").mkdir(parents=True)
        before = shared()

        # A runner that is told to stop keeps the finished years of its tasks. They are not failures.
        p = runner("a", [0], "--jobs", "4", FAKE_SLEEP="30")
        time.sleep(4)
        p.send_signal(signal.SIGTERM)
        out = end(p, 5)
        assert "3 files of unfinished tasks kept" in out, out          # the fourth one is on the shared disk already
        assert not (d/"a").exists() and lines() == ["resumed 0 1"] and count("0")["claims"] == 1, lines()
        new = [f for f in shared() if f not in before]
        assert len(new) == 3 and new[0] == "packs", new
        (work/"share/claims/s00-l0-00002").rmdir()

        # Two runners share a stage. One of them makes the joins and the audit.
        two = [runner(k, [0], "--jobs", "6", "--idle", ".05") for k in "bc"]
        for q in two:
            end(q, 3)
        got = [c for c in lines() if c[0] == "0"]
        assert len(got) == len(set(got)) == 95 and lines().count("fail") == 2 and lines().count("audit 0") == 1, lines()
        assert "resumed 0 1" in lines()[1:15] and len({c for c in lines()[1:15] if c.startswith("resumed 0")}) == 4, lines()
        n = count("0")
        assert n["stages"][0]["done"] == [40, 50, 4, 1, 1] and n["claims"] == 0 and n["failures"] == 2 and not n["given_up"], n
        assert sp.check_output([sys.executable, "-B", small, kit, "--joined"], text=True) == "50000\n"

        # A job that ends in the middle of its joins keeps them, and the next one goes on from there.
        p = runner("k", [2], "--jobs", "2", FAKE_SLEEP=".05")
        while sum(c.startswith("2 1 ") for c in lines()) < 8:
            assert p.poll() is None, p.communicate()
            time.sleep(.05)
        p.send_signal(signal.SIGTERM)
        end(p, 5)
        kept = count("2")["stages"][0]["done"]
        assert kept[0] == 40 and 8 <= kept[1] < 50 and kept[2:] == [0, 0, 0] and count("2")["claims"] == 0, kept
        end(runner("l", [2], "--jobs", "2", "--idle", ".05"), 3)
        got = [c for c in lines() if c.startswith("2 ")]
        assert len(got) == len(set(got)) and lines().count("audit 2") == 1 and count("2")["stages"][0]["done"] == [40, 50, 4, 1, 1], got

        # Stages without inputs are not planned. A spare generator gives way to a fast one, which goes on at the same year.
        g = runner("g", [5], "--jobs", "2", "--generator", "spare", "--idle", ".1", FAKE_LAST="299750")
        time.sleep(3)
        assert "plan 5" not in lines()
        h = runner("h", [5], "--jobs", "2", "--generator", "fast", "--idle", ".1", "--minutes", "2", "--join-minutes", "0", FAKE_LAST="300000", FAKE_SLEEP=".001")
        time.sleep(3)
        assert " gives way at year 2" in (d/"story").read_text()
        g.send_signal(signal.SIGTERM)
        end(g, 5)
        while "audit 5" not in lines():
            assert h.poll() is None, h.communicate()
            time.sleep(.5)
        # A STOP file halts the proofs, not the generator. When the fast node ends, a waiting job generates again.
        (d/"STOP").touch()
        j = runner("j", [5], "--jobs", "2", "--generator", "spare", FAKE_LAST="301000")
        time.sleep(3)
        assert h.poll() is None and j.poll() is None
        assert not (work/"inputs").exists() and "generator 300250" not in lines()
        h.send_signal(signal.SIGTERM)
        end(h, 5)
        while "generator 301000" not in lines():
            assert j.poll() is None, j.communicate()
            time.sleep(.2)
        j.send_signal(signal.SIGTERM)
        end(j, 5)
        made = [int(c.split()[1]) for c in lines() if c.startswith("generator")]
        # The fake generator writes its log after the interval, so the line is lost if it is stopped in between.
        assert made == sorted(set(made)) and len(set(range(250250, 301001, 250))-set(made)) <= 2, made
        end(runner("i", [1], "--jobs", "2"), 0)
        (d/"STOP").unlink()

        # A task that fails for good: no joins for its stage. Claims of a lost node are taken over. A cut line is ignored.
        (old.parent/"stage01/checkpoints").mkdir(parents=True)
        (old.parent/"stage01/checkpoints/t0.bin").write_text("0")
        (old.parent/"stage01/plan.json").write_text("{}")
        before = [f for f in shared() if not f.startswith("packs")]
        (work/"packs/lost.pack").write_text("")
        lost = work/"packs/lost.log"
        lost.write_text(json.dumps(dict(t=1, k="claim", keys=["s01-l0-00005"]))+"\n"+
                        json.dumps(dict(t=time.time(), k="claim", keys=["s01-l0-00006"]))+"\n"+'{"t":1,"k":"cl')
        end(runner("e", [1], "--jobs", "6", "--idle", ".05"), 3)
        n = count("1")
        assert n["given_up"] == ["s01-l0-00003"] and n["failures"] == 5 and n["stages"][0]["done"] == [37, 0, 0, 0, 0], n
        lost.write_text(json.dumps(dict(t=1, k="claim", keys=["s01-l0-00005", "s01-l0-00006"]))+"\n")
        end(runner("e", [1], "--jobs", "6", "--idle", ".05"), 3)
        assert count("1")["stages"][0]["done"] == [39, 0, 0, 0, 0]

        sp.run([sys.executable, "-B", small, kit, "--forgive", "s01-l0-00003"], check=True)
        assert count("1")["given_up"] == [] and count("1")["failures"] == 2
        end(runner("e", [1], "--jobs", "6", "--idle", ".05"), 3)
        assert count("1")["given_up"] == ["s01-l0-00003"]

        # The brake, a local copy for the final step, and a damaged pack.
        end(runner("f", [1], "--jobs", "2", "--most", "5"), 4)
        assert (d/"STOP").exists()
        sp.run([sys.executable, "-B", small, kit, "--export", "50000", "--into", d/"copy"], check=True)
        assert (d/"copy/work/proofs/stage00/compact/level4/slot00000.xz").read_text() == "0 4 0"
        big = next(f for f in (work/"packs").glob("*.pack") if b"0 4 0" in f.read_bytes())
        big.write_bytes(big.read_bytes().replace(b"0 4 0", b"0 4 1"))
        q = sp.run([sys.executable, "-B", small, kit, "--export", "50000", "--into", d/"copy2"], capture_output=True, text=True)
        assert q.returncode and "damaged result" in q.stderr, q
        extra = [f for f in shared() if f not in before and f != "packs" and not (f.startswith("packs/") and f.endswith((".pack", ".log")))]
        assert not extra, extra
        leap(d, small)
    print("share.py: stop and resume, two runners, joins and audit, interrupted joins, retry with full coefficients, plain records, handover of the")
    print("generator, STOP, lost job, brake, export, damaged pack, states of leap, and no shared files other than the packs: passed")


if __name__ == "__main__":
    main()
