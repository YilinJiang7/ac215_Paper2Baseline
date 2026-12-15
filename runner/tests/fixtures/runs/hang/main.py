"""Never finishes, and starts a child process that would outlive it."""
import subprocess
import sys
import time
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
Path("child.pid").write_text(str(child.pid))
print("started", flush=True)
time.sleep(600)
