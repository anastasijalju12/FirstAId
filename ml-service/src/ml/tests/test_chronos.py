import torch
import numpy as np
import matplotlib.pyplot as plt

from chronos import BaseChronosPipeline

# Model se ucitava, ne trenira se
pipeline = BaseChronosPipeline.from_pretrained(
    "amazon/chronos-bolt-tiny",
    device_map="cpu",
    torch_dtype=torch.float32
)

# Sinteticka istorija dnevne potrosnje leka
rng = np.random.default_rng(42)

days = np.arange(180)

trend = 15 + 0.04 * days
weekly_pattern = 3 * np.sin(2 * np.pi * days / 7)
noise = rng.normal(0, 1.5, len(days))

history = np.maximum(
    0, trend + weekly_pattern + noise
).round()

# Pretvaranje u PyTorch tensor
context = torch.tensor(history, dtype=torch.float32)

# Predikcija
quantiles, mean = pipeline.predict_quantiles(
    context,
    prediction_length=30,
    quantile_levels=[0.1, 0.5, 0.9]
)

# Dnevne predikcije
lower = quantiles[0, :, 0].numpy().clip(min=0)
forecast = quantiles[0, :, 1].numpy().clip(min=0)
upper = quantiles[0, :, 2].numpy().clip(min=0)

# Kumulativne predikcije prema ML_CONTRACT
for horizon in [7, 14, 30]:
    print(
        f"{horizon} days: "
        f"{forecast[:horizon].sum():.2f}"
    )

# Graficki prikaz
future_days = np.arange(180, 210)

plt.plot(days, history, label="Historical consumption")

plt.plot(
    future_days,
    forecast,
    label="Predicted consumption"
)

plt.fill_between(
    future_days,
    lower,
    upper,
    alpha=0.2,
    label="80% daily prediction interval"
)

plt.xlabel("Day")
plt.ylabel("Quantity")
plt.legend()
plt.tight_layout()
plt.show()
