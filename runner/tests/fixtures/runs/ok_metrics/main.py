"""Trains nothing: reads the dataset folder, writes metrics and a small artifact."""
import json
import os
from pathlib import Path

from model import predict

data_dir = Path(os.environ["P2B_DATA_DIR"])
rows = sorted(p.name for p in data_dir.iterdir())
print(f"data files: {rows}")
Path("metrics.json").write_text(json.dumps({"accuracy": predict(), "n_data_files": len(rows)}))
Path("outputs").mkdir(exist_ok=True)
Path("outputs/env.json").write_text(json.dumps(dict(os.environ)))
print("done")
