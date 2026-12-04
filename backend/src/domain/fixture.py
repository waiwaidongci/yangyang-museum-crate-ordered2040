"""Measurements from calibration loads in reusable empty touring cases."""

import numpy as np


def sample_rows():
    rng = np.random.default_rng(9163)
    rows = []
    for i in range(180):
        gap = round(float(rng.uniform(9, 50)), 2)
        deflection = round(float(rng.uniform(.8, 12.5)), 2)
        vibration = round(float(rng.uniform(.4, 5.5)), 2)
        load = round(float(rng.uniform(12, 52)), 1)
        latent = .19 * gap + .29 * vibration + .16 * deflection + .03 * load + rng.logistic(0, .8)
        tier = 1 + int(latent > 6.8) + int(latent > 9.3)
        observed = i < 150
        if i in (150, 168):
            gap = 57.0
        rows.append({
            "id": f"empty-crate-{i + 1:03d}", "depot": ("river-gallery", "west-arts", "main-store")[i % 3],
            "foam_channel": ("corner", "left-rail", "right-rail", "base")[i % 4],
            "gap_mm": gap, "deflection_mm": deflection, "vibration_mm": vibration, "fixture_load_kg": load,
            "pickup_hours": float(rng.integers(4, 69)), "observed": int(observed),
            "validated_tier": tier if observed else 0,
        })
    return rows
