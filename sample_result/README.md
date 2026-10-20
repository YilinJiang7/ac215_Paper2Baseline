# LSFLOW Combinatorial RL Prototype

This repository contains an initial prototype implementation of the LSFLOW method from the paper "Latent Spherical Flow Policy for Reinforcement Learning with Combinatorial Actions".

## Overview

LSFLOW addresses reinforcement learning problems with large combinatorial action spaces and hard feasibility constraints by learning a stochastic policy in a continuous latent spherical space of cost vectors. These cost vectors parameterize linear objectives for a combinatorial solver that returns feasible discrete actions.

Key components:
- Latent spherical flow policy (actor) generating cost vectors on the unit sphere
- Combinatorial solver interface mapping cost vectors to feasible actions
- Latent-space critic estimating values with smoothing via von Mises–Fisher kernel
- Training with smoothed Bellman operator and weighted flow matching

## Features

- Configurable hyperparameters for flow steps, vMF concentration, learning rates, smoothing
- Replay buffer and target networks for stable training
- Modular design to plug in custom combinatorial solvers and environments

## Assumptions and TODOs

- The combinatorial solver is abstracted; users must implement or integrate their own solver.
- Environment must follow OpenAI Gym interface; no environment included.
- Flow matching and spherical flow model are simplified placeholders.
- vMF kernel smoothing is approximated; more accurate implementations may be needed.
- Network architectures are minimal and may require tuning.

## Installation

Requires Python 3.8+ and dependencies listed in `pyproject.toml`.

Install with:

```bash
pip install -e .
```

## Usage

Modify `config.yaml` or CLI parameters to set hyperparameters.
Implement your environment and solver, then run training:

```bash
python train.py --config config.yaml
```

## References

- Paper: "Latent Spherical Flow Policy for Reinforcement Learning with Combinatorial Actions"


