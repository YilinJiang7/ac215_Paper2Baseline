# Implementation

Implemented in PyTorch with TorchRL. The policy network is an MLP with Fourier time embeddings for benchmarks and a Graph Isomorphism Network for graph-structured STI testing. The flow ODE is integrated with Heun's method. Adam optimizer is used for actor and critic. Replay buffers and target networks stabilize training. Hyperparameters such as vMF concentration, number of flow steps, batch size, and learning rates are tuned per task. The combinatorial solver is treated as a black box and invoked once per environment step. Code is publicly available.
