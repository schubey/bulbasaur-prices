"""Run by the daily scheduled task: save today's TCGdex and JustTCG prices.

Each source fetches at most once per day, so the task can run several times a day safely;
a source that failed is simply tried again on the next run.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
failed = 0
for script in ("tcgdex_snapshot.py", "justtcg_snapshot.py"):
    failed += subprocess.run([sys.executable, str(HERE / script)], cwd=HERE).returncode != 0
sys.exit(1 if failed else 0)
