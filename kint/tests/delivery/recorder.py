"""A command that records each run, its arguments and what it read on stdin, as a JSON line in
`$RECORDER_LOG`. It exits 1 while `$RECORDER_LOG.fail` exists, and sleeps while
`$RECORDER_LOG.hang` does, after writing its process id there."""

import json
import os
import pathlib
import sys
import time

log = pathlib.Path(os.environ["RECORDER_LOG"])
hang = log.with_name(log.name + ".hang")
if hang.exists():
    hang.write_text(str(os.getpid()))
    time.sleep(60)
with log.open("a") as out:
    out.write(json.dumps({"argv": sys.argv[1:], "stdin": sys.stdin.read()}) + "\n")
sys.exit(1 if log.with_name(log.name + ".fail").exists() else 0)
