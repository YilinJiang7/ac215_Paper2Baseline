# finetune_data: fine-tuning dataset v1

Builds the paper dataset used to fine-tune and evaluate the section summarizer behind our Paper Skills. Each paper is later split into section chunks. A teacher model writes one summary per chunk, and the resulting (chunk → summary) pairs are the training data for Vertex AI supervised fine-tuning.

This folder is new in Milestone 3.

## Paper selection

30 CS method papers, 10 each from RL, CV and NLP (`papers_candidates.csv`, plus 2 backups per domain). A paper is kept only if all of the following hold:

1. **It has a standalone official GitHub repo.** The repo must be marked `is_official` in the Papers with Code archive (`pwc-archive/links-between-paper-and-code` on Hugging Face; the revision we read is pinned in `manifest.json`). This repo is also the gold label for evaluating Agent 3's repository search. Papers whose code lives inside a large monorepo (e.g. fairseq, deepmind-research) are excluded, because a repo-level match would be ambiguous.
2. **It is on arXiv** with primary category `cs.*`, and its title matches the arXiv record. We pin the versioned ID (e.g. `1801.01290v2`) and the PDF's sha256.
3. **It is a method paper from 2018–2024** with a concrete training procedure (architecture, loss, hyperparameters). This is the content our Paper Skills summarize. Surveys, benchmark-only and dataset-only papers are excluded.
4. **It has at most 40 pages**, so that no single paper dominates the chunk count.

`src/select_papers.py` checks rules 1, 2 and 4 automatically. A paper that fails is replaced by the next backup from the same domain, and the reason is recorded under `rejected` in `manifest.json`. The script also records whether the repo URL appears in the PDF text (`repo_in_pdf`).

## Train / val / test split

The split is **by paper, not by chunk**. Chunks from the same paper share notation, methods and experimental setup. Splitting by chunk would leak test papers into training, whereas splitting by paper keeps the test papers completely unseen, which matches the real use case. The split is stratified by domain with seed 215: 6 / 2 / 2 papers per domain, 18 / 6 / 6 overall (`dataset/finetune-v1/split.json`).

| split | RL | CV | NLP |
|---|---|---|---|
| train | SAC, TD3, CURL, CQL, REDQ, IQL | RAFT, DETR, DDPM, DINO, MAE, ConvNeXt | BERT, SBERT, ELECTRA, DPR, SimCSE, QLoRA |
| val | DreamerV2, Decision Transformer | SimCLR, Swin | ColBERT, DeBERTa |
| test | TD3+BC, DrQ-v2 | MoCo, SimSiam | Prefix-Tuning, LoRA |

If a paper is replaced by a backup during verification, the split is regenerated and `split.json` is updated.

## How to run

From this folder, on a machine that can reach huggingface.co and arxiv.org:

```bash
gcloud auth application-default login             # only needed for --upload
uv run python src/select_papers.py --split-only   # offline: regenerate split.json
uv run python src/select_papers.py                # verify, download PDFs, split, write manifest
uv run python src/select_papers.py --upload       # same, then copy everything to GCS
```

Or, as a container (this is how it runs as a Vertex AI Pipeline step):

```bash
docker build -t finetune-data .
docker run finetune-data            # runs with --upload; uses the attached service account on Vertex
```

Outputs:

| path | in git | content |
|---|---|---|
| `dataset/finetune-v1/split.json` | yes | paper → train / val / test |
| `dataset/finetune-v1/papers.csv` | yes | selected papers with verification results |
| `dataset/finetune-v1/manifest.json` | yes | sources, PwC revision, filters, seed, sha256 per PDF, rejected papers |
| `data/finetune-v1/pdfs/` | no (`data/` is git-ignored) | downloaded PDFs, stored in GCS |

## Storage (GCS)

Bucket `gs://paper2baseline-data-2026` (us-central1, same region as Vertex AI; public access prevented):

```
datasets/finetune-v1/      immutable once published; any change -> finetune-v2
  pdfs/                    <arxiv_id>v<N>.pdf
  papers.csv  split.json  manifest.json
  chunks/                  chunk text + paper / section ids          (next step)
  labels/                  teacher summaries + model + prompt version (next step)
  vertex/                  train.jsonl, val.jsonl for the tuning job  (next step)
  eval/                    human-checked test labels (gold)           (next step)
runtime/                   Cloud Run state: uploads/, skills/, generated/
pipelines/                 Vertex AI Pipelines pipeline_root
```

Credentials: locally, the script uses Application Default Credentials (`gcloud auth application-default login`). On Vertex AI and Cloud Run, it uses the attached service account. No key files are stored in the repo.
