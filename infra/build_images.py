"""Build the five deployment images from this checkout, including Agent 1."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess

from ms5 import ROOT, SERVICES, image_name, load_config


def commands(cfg, local=False):
    for service, (context, dockerfile, _, _) in SERVICES.items():
        tag = f"paper2baseline-{service}:{cfg['image_tag']}" if local else image_name(cfg, service)
        command = ["docker", "buildx", "build", "--file", str(ROOT / dockerfile), "--tag", tag]
        command += ["--load"] if local else ["--platform", "linux/amd64", "--push"]
        yield command + [str(ROOT / context)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    parser.add_argument("--local", action="store_true", help="Build/load native images for kind instead of pushing to GCP")
    args = parser.parse_args()
    for command in commands(load_config(args.config), args.local):
        subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
