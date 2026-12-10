import os

import torch
import numpy as np

from functools import lru_cache
from chronos import BaseChronosPipeline

# Hugging Face id, or a local directory with the same weights (e.g. baked into a container image, no download).
MODEL_NAME = os.environ.get("CHRONOS_MODEL_DIR", "amazon/chronos-bolt-tiny")


@lru_cache(maxsize=1)
def load_model():
    return BaseChronosPipeline.from_pretrained(
        MODEL_NAME,
        device_map="cpu",
        torch_dtype=torch.float32
    )


def predict_demand(history, prediction_length=30):

    history = np.asarray(history, dtype=np.float32)

    if history.ndim != 1 or len(history) < 28:
        raise ValueError("At least 28 daily observations required.")

    if not np.all(np.isfinite(history)):
        raise ValueError("Invalid historical observations.")

    if np.any(history < 0):
        raise ValueError("Consumption cannot be negative.")

    if prediction_length <= 0:
        raise ValueError("Invalid prediction length.")

    pipeline = load_model()

    context = torch.tensor(
        history,
        dtype=torch.float32
    )

    with torch.inference_mode():
        quantiles, _ = pipeline.predict_quantiles(
            context,
            prediction_length=prediction_length,
            quantile_levels=[0.1, 0.5, 0.9]
        )

    values = quantiles[0].cpu().numpy().clip(min=0)

    return {
        "lower": values[:, 0].tolist(),
        "forecast": values[:, 1].tolist(),
        "upper": values[:, 2].tolist()
    }
