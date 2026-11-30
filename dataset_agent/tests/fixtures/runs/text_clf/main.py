"""Bag-of-words classifier on train.csv / test.csv; writes accuracy to metrics.json."""
import json
import os
from pathlib import Path

import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.linear_model import LogisticRegression

data_dir = Path(os.environ.get("P2B_DATA_DIR", "data"))
train = pd.read_csv(data_dir / "train.csv")
test = pd.read_csv(data_dir / "test.csv")

vectorizer = CountVectorizer()
model = LogisticRegression(max_iter=200).fit(vectorizer.fit_transform(train["text"]), train["label"])
accuracy = float(model.score(vectorizer.transform(test["text"]), test["label"]))

print(f"train rows={len(train)} test rows={len(test)} accuracy={accuracy:.3f}")
Path("metrics.json").write_text(json.dumps({"accuracy": accuracy, "n_test": len(test)}))
