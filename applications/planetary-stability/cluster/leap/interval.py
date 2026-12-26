#!/usr/bin/env python3
"""interval.py START_STATE YEAR : one interval of 250 years with the original generator, in a local copy of the kit.

Run it in the root folder of the copy. It calls the function of the kit that `./run prepare` calls for each interval, so the
program, its checks and the record are the same. Only the start state comes from a file named here. The records of
two neighbours agree only if the start state of one is the end state of the other; the kit checks this again.
"""
from pathlib import Path
import json
import sys

sys.path.insert(0, "tools")
import kit

source, year = Path(sys.argv[1]).resolve(), int(sys.argv[2])
with kit.publish(kit.WORK/"inputs"/f"to{year}") as folder:
    record = kit.advance(source, folder, year-kit.SAVE, year)
print(json.dumps(record))
