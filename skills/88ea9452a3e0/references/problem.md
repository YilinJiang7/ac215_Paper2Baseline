# Problem

The problem is reinforcement learning in a discounted combinatorial Markov decision process with state-dependent feasible action sets defined by combinatorial constraints. Actions are represented as binary vectors. The feasible set grows exponentially, making greedy action selection and direct policy parameterization difficult. The goal is to learn a stochastic policy supported only on feasible actions that maximizes expected discounted return.
