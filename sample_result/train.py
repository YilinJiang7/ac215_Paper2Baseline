import argparse
import yaml
import torch
from torch.utils.data import DataLoader
import numpy as np
from replay_buffer import ReplayBuffer
from models import Actor, Critic
from solver import combinatorial_solver
from vmf import sample_vmf
from utils import soft_update, set_seed

# Placeholder environment interface
class DummyEnv:
    def reset(self):
        # TODO: Implement environment reset
        return np.zeros(10, dtype=np.float32)

    def step(self, action):
        # TODO: Implement environment step
        next_state = np.zeros(10, dtype=np.float32)
        reward = 0.0
        done = False
        info = {}
        return next_state, reward, done, info


def train(config):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    set_seed(42)

    env = DummyEnv()

    actor = Actor(latent_dim=10, flow_steps=config["flow_steps"]).to(device)
    critic = Critic(latent_dim=10).to(device)
    target_critic = Critic(latent_dim=10).to(device)
    target_critic.load_state_dict(critic.state_dict())

    actor_optimizer = torch.optim.Adam(actor.parameters(), lr=config["learning_rate_actor"])
    critic_optimizer = torch.optim.Adam(critic.parameters(), lr=config["learning_rate_critic"])

    replay_buffer = ReplayBuffer(config["replay_buffer_size"])

    max_episodes = config["max_episodes"]
    max_steps = config["max_steps_per_episode"]
    batch_size = config["batch_size"]
    vmf_kappa = config["vmf_concentration"]
    smoothing_samples = config["smoothing_samples"]
    beta = config["kl_regularization_beta"]
    target_update_freq = config["target_update_freq"]

    for episode in range(max_episodes):
        state = env.reset()
        episode_reward = 0
        for step in range(max_steps):
            # Sample latent cost vector from actor
            with torch.no_grad():
                z = actor.sample_latent(batch_size=1).to(device)  # shape [1, latent_dim]

            # Solve combinatorial problem to get feasible action
            z_np = z.cpu().numpy()[0]
            action = combinatorial_solver(z_np)  # user-provided solver

            # Step environment
            next_state, reward, done, _ = env.step(action)
            episode_reward += reward

            # Store transition in replay buffer
            replay_buffer.add(state, z_np, reward, next_state, done)

            state = next_state

            # Training step
            if len(replay_buffer) >= batch_size:
                batch = replay_buffer.sample(batch_size)
                states, zs, rewards, next_states, dones = batch

                zs = torch.tensor(zs, dtype=torch.float32, device=device)
                rewards = torch.tensor(rewards, dtype=torch.float32, device=device).unsqueeze(-1)
                dones = torch.tensor(dones, dtype=torch.float32, device=device).unsqueeze(-1)

                # Critic update with smoothed Bellman target
                with torch.no_grad():
                    # Sample vMF perturbed latents for smoothing
                    vmf_samples = []
                    for _ in range(smoothing_samples):
                        perturbed = sample_vmf(zs, vmf_kappa)
                        vmf_samples.append(perturbed)
                    vmf_samples = torch.cat(vmf_samples, dim=0)  # [batch_size * smoothing_samples, latent_dim]

                    target_values = target_critic(vmf_samples)
                    target_values = target_values.view(smoothing_samples, batch_size, -1).mean(dim=0)  # average smoothing

                    target_q = rewards + (1 - dones) * target_values

                current_q = critic(zs)
                critic_loss = torch.nn.functional.mse_loss(current_q, target_q)

                critic_optimizer.zero_grad()
                critic_loss.backward()
                critic_optimizer.step()

                # Actor update via weighted flow matching loss
                zs_sample = actor.sample_latent(batch_size).to(device)
                weights = torch.exp(beta * critic(zs_sample).detach()).squeeze(-1)
                flow_loss = actor.flow_matching_loss(zs_sample, weights)

                actor_optimizer.zero_grad()
                flow_loss.backward()
                actor_optimizer.step()

                # Target network update
                if step % target_update_freq == 0:
                    soft_update(target_critic, critic, tau=0.005)

            if done:
                break

        print(f"Episode {episode+1} Reward: {episode_reward:.2f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config file")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    train(config)


if __name__ == "__main__":
    main()
