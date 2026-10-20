# Architecture

The policy is parameterized by a time-dependent vector field on the unit sphere, learned via spherical flow matching. The critic is a neural network mapping state and latent cost vector to a value estimate of the solver output action. The flow ODE is projected onto the tangent space of the sphere to maintain unit norm. The von Mises–Fisher kernel is used for smoothing on the sphere. The overall architecture integrates the flow policy, latent-space critic, and combinatorial solver in a training loop with replay buffer and target networks.
