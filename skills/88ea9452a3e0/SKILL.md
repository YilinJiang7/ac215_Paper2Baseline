---
name: paper-88ea9452a3e0
description: This paper introduces LSFLOW, a novel reinforcement learning method designed for combinatorial action spaces. It leverages a latent spherical flow policy that learns a stochastic policy in a continuous latent space of cost directions, combined with a combinatorial optimization solver to guarantee feasibility of actions. The approach addresses challenges of large, constrained combinatorial action sets by decoupling stochasticity from feasibility and stabilizing learning via a smoothed Bellman operator using von Mises–Fisher kernel smoothing.
---

# Latent Spherical Flow Policy for Reinforcement Learning with Combinatorial Actions

## Overall summary

The paper tackles reinforcement learning in combinatorial action spaces where feasible actions are exponentially large and constrained. Existing methods either embed value functions into solvers or learn deterministic policies, limiting expressiveness and scalability. LSFLOW proposes learning a stochastic policy over a spherical latent space of cost vectors that parameterize linear objectives for a combinatorial solver, which maps latent samples to feasible actions. This approach guarantees feasibility by design and maintains policy expressiveness. To efficiently train, the critic is learned directly in the latent cost space, avoiding repeated solver calls. The solver-induced discontinuities in the value landscape are mitigated by a smoothed Bellman operator using von Mises–Fisher kernel smoothing, which yields stable and smooth learning targets. Empirical results on public combinatorial RL benchmarks and a real-world sexually transmitted infection testing task demonstrate that LSFLOW outperforms state-of-the-art baselines by over 20% on average and is computationally more efficient. Ablations confirm the importance of spherical flow matching and smoothing. The method is robust to solver choice and scales well to larger problem sizes. Limitations include smoothing bias-variance trade-offs and inference-time solver overhead, with future work suggested on adaptive smoothing and solver warm-starting.

## Capabilities

- reinforcement learning
- combinatorial action spaces
- stochastic policy learning
- flow matching
- spherical latent space
- combinatorial optimization solvers
- smoothed Bellman operator
- von Mises–Fisher kernel smoothing
- structured decision making
- public health intervention optimization

## Available resources

- references/abstract.md
- references/introduction.md
- references/problem.md
- references/method.md
- references/architecture.md
- references/data.md
- references/training.md
- references/experiments.md
- references/results.md
- references/implementation.md
- references/limitations.md

## Usage guidance

1. Start with this short skill description and overall summary.
2. Decide which resources are necessary for the current task.
3. Load only those resources.
4. Do not assume missing information is present in the paper.
