import json
import sys
from pathlib import Path

Path("results").mkdir()
Path("results/scores.json").write_text(json.dumps({"args": sys.argv[1:], "f1": 0.5}))
