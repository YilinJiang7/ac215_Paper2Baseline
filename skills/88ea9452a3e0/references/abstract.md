# Abstract

Introduces LSFLOW, a latent spherical flow policy for RL with combinatorial actions. It learns a stochastic policy in a continuous latent space of cost vectors, which are mapped to feasible actions by a combinatorial solver, guaranteeing feasibility. The critic is trained in latent space to avoid repeated solver calls. A smoothed Bellman operator using von Mises–Fisher kernel smoothing stabilizes learning despite solver-induced discontinuities. Empirically, LSFLOW outperforms baselines by 20.6% on challenging combinatorial RL tasks.
