"""Run every test script in this folder. Exits non-zero if any fails."""
import os
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
failed = []
for name in sorted(os.listdir(here)):
    if name.startswith("test_") and name.endswith(".py"):
               r = subprocess.run([sys.executable, os.path.join(here, name)], capture_output=True,
                           text=True, encoding="utf-8",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        print(("PASS " if r.returncode == 0 else "FAIL ") + name)
        if r.returncode != 0:
            print(r.stdout[-2000:], r.stderr[-2000:])
            failed.append(name)
sys.exit(1 if failed else 0)
