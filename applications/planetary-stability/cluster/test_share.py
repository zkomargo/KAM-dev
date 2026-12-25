#!/usr/bin/env python3
"""Test the choice of tasks, claims, retries and resumption with a fake kit. No Lean, no cluster."""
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
a = sys.argv[1:]
log = lambda s: os.write(os.open(root/"calls", os.O_WRONLY | os.O_CREAT | os.O_APPEND), (s+"\\n").encode())
if a[0] == "plan":
    d = root/f"work/proofs/stage{int(a[1]):02d}"; d.mkdir(parents=True); (d/"plan.json").write_text("{}"); sys.exit()
s, level, i = map(int, a[1:4])
sizes = [40, 50, 4, 1, 1]
home = root/f"work/proofs/stage{s:02d}/compact"
if level:
    for k in range(sizes[level-1]):
        if not (home/f"level{level-1}/slot{k:05d}.xz").exists(): sys.exit("a level started too early")
if not Path(os.environ["TMPDIR"]).is_dir(): sys.exit("no TMPDIR")
time.sleep(float(os.environ.get("FAKE_SLEEP", ".02")))
if (s, level, i) == (0, 0, 7) and "--full-coefficients" not in a: log("fail"); sys.exit("rejected")
if (s, level, i) == (1, 0, 3): log("fail"); sys.exit("always rejected")
f = home/f"level{level}/slot{i:05d}.xz"; f.parent.mkdir(parents=True, exist_ok=True)
tmp = f.with_name(f"tmp{os.getpid()}"); tmp.write_text("x"); os.link(tmp, f); tmp.unlink(); log(" ".join(a[1:4]))
'''


def runner(kit, tmp, *more, **env):
    code = (HERE/"share.py").read_text().replace("[2000, 3125, 196, 13, 1]", "[40, 50, 4, 1, 1]")
    script = kit.parent/"share_small.py"
    script.write_text(code.replace("time.sleep(5 if run.live else 20)", "time.sleep(.1)"))
    return sp.Popen([sys.executable, "-B", script, kit, "--tmp", tmp, "--stagger", "0", "--stages", "0", "1", *more],
                    stdout=sp.PIPE, text=True, env=dict(os.environ, **env))


def main():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        kit = d/"kit"
        (kit/"data").mkdir(parents=True)
        (kit/"data/identity.json").write_text(json.dumps(dict(pilot=False, through=50000)))
        (kit/"run").write_text(FAKE)
        (kit/"run").chmod(0o700)
        # A runner that is told to stop frees its claims, and its tasks are not failures.
        p = runner(kit, d/"a", "--jobs", "4", FAKE_SLEEP="30")
        time.sleep(3)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=30)
        assert not list((kit/"work/share/claims").iterdir()) and not list((kit/"work/share/failed").iterdir())
        assert not (d/"a").exists()
        # Two runners share the first stage. The second stage has no inputs yet, so it must not be planned.
        two = [runner(kit, d/k, "--jobs", "6", "--idle", ".05") for k in "bc"]
        out = [q.communicate(timeout=120)[0] for q in two]
        assert all(q.returncode == 3 for q in two), out
        calls = (kit/"calls").read_text().split("\n")[:-1]
        good = [c for c in calls if c != "fail"]
        assert len(good) == len(set(good)) == 96 and calls.count("fail") == 2, (len(good), out)
        assert not (kit/"work/proofs/stage01").exists()
        # Inputs appear. One task fails for good, so the joins of its stage never start.
        (kit/"work/inputs/to100000").mkdir(parents=True)
        (kit/"work/inputs/to100000/record.json").write_text("{}")
        # A silent claim of a lost node is taken over.
        old = kit/"work/share/claims/s01-l0-00005"
        old.mkdir()
        os.utime(old, (1, 1))
        q = runner(kit, d/"e", "--jobs", "6", "--idle", ".05")
        text = q.communicate(timeout=120)[0]
        assert q.returncode == 3, text
        n = json.loads(sp.check_output([sys.executable, "-B", d/"share_small.py", kit, "--count", "--stages", "0", "1"]))
        assert n["given_up"] == ["s01-l0-00003"] and n["claims"] == 0 and n["failures"] == 5, n
        assert [r["done"] for r in n["stages"]] == [[40, 50, 4, 1, 1], [39, 0, 0, 0, 0]], n
        # The brake.
        q = runner(kit, d/"f", "--jobs", "2", "--most", "5")
        q.communicate(timeout=60)
        assert q.returncode == 4
    print("share.py: stop, two runners, retry with full coefficients, late inputs, lost claim and brake passed")


if __name__ == "__main__":
    main()
