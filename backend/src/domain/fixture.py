"""Deterministic simulated observations for the documented workflow."""
import numpy as np


def observation(i, rng):
    return {
        "caster_code": f"CAST-{i % 13 + 1:02d}",
        "case_code": f"CASE-{int(rng.integers(1, 25)):02d}",
        "make_ready": f"PACK-{(i // 11) % 6 + 1}",
        "letter_count": int(rng.integers(40, 650)),
    }


def sample_rows():
    rng = np.random.default_rng(551)
    rows = []
    for i in range(180):
        observation_data = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value
                  for key, value in observation_data.items()}
        rows.append({"id": f"typecase-h-{i + 1:03d}", **values})
    return rows
