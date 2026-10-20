import torch
import math

def sample_vmf(mu, kappa):
    """
    Sample from von Mises-Fisher distribution on the unit sphere around mu with concentration kappa.
    Args:
        mu: tensor of shape [batch_size, dim], unit vectors
        kappa: concentration parameter (float)
    Returns:
        samples: tensor of shape [batch_size, dim]
    Note: This is a simplified rejection sampling implementation for demonstration.
    """
    batch_size, dim = mu.shape
    device = mu.device

    # For kappa=0, uniform sampling on sphere
    if kappa == 0:
        w = torch.randn(batch_size, dim, device=device)
        return w / w.norm(dim=-1, keepdim=True)

    # Sample w
    b = (-2 * kappa + torch.sqrt(4 * kappa ** 2 + (dim - 1) ** 2)).item() / (dim - 1)
    x0 = (1 - b) / (1 + b)
    c = kappa * x0 + (dim - 1) * torch.log1p(-x0 ** 2)

    samples = []
    for i in range(batch_size):
        while True:
            z = torch.distributions.Beta((dim - 1) / 2, (dim - 1) / 2).sample().to(device)
            w = (1 - (1 + b) * z) / (1 - (1 - b) * z)
            u = torch.rand(1).to(device)
            if kappa * w + (dim - 1) * torch.log1p(-x0 * w) - c >= torch.log(u):
                break
        v = torch.randn(dim - 1, device=device)
        v = v / v.norm()
        sample = torch.cat([w.unsqueeze(0), torch.sqrt(1 - w ** 2) * v])
        # Rotate sample to have mean direction mu
        # Householder reflection
        mu_i = mu[i]
        e1 = torch.zeros_like(mu_i)
        e1[0] = 1.0
        u_vec = e1 - mu_i
        u_vec = u_vec / u_vec.norm()
        sample = sample - 2 * (sample @ u_vec) * u_vec
        samples.append(sample.unsqueeze(0))

    return torch.cat(samples, dim=0)
