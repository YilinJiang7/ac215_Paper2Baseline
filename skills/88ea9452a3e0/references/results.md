# Results

LSFLOW achieves the highest rewards across all benchmark tasks, improving over the strongest baseline SRL by 20.6% on average. It is approximately 3× faster in training time than SRL and faster than SEQUOIA. On STI testing, LSFLOW detects a larger fraction of positive cases for a given testing budget compared to baselines. Ablations confirm that respecting spherical geometry and applying vMF smoothing improve performance and stability. Training the critic in latent space drastically reduces solver calls and speeds up policy updates.
