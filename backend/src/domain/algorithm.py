"""Learn ordered cushioning bands from prior empty-crate fit tests."""

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


INPUTS = ("gap_mm", "deflection_mm", "vibration_mm", "fixture_load_kg")
TIERS = np.arange(1, 4)
THICKNESSES = {1: 12, 2: 20, 3: 32}
SEED = 71


def probabilities(design, weights):
    score = np.einsum("ij,j->i", design, weights[:-2])
    lower = expit(weights[-2] - score)
    higher = expit(weights[-2] + np.exp(weights[-1]) - score)
    return np.column_stack((lower, higher - lower, 1 - higher))


def fit(history):
    values = matrix(history, INPUTS)
    scaler = StandardScaler().fit(values)
    features = scaler.transform(values)
    outcome = np.asarray([row["validated_tier"] - 1 for row in history])
    indices = np.arange(len(history))
    start = np.zeros(len(INPUTS) + 2)
    start[-2] = -1.0
    bounds = [(-12, 12)] * len(INPUTS) + [(-12, 12), (-3, 3)]

    def objective(weights):
        fitted = probabilities(features, weights)[indices, outcome]
        penalty = .01 * np.sum(weights[:-2] ** 2)
        return float(-np.mean(np.log(np.maximum(fitted, 1e-12))) + penalty)

    optimum = minimize(objective, start, method="L-BFGS-B", bounds=bounds)
    if not optimum.success:
        raise ValueError("Cushion tier model did not converge on the fit batch.")
    return scaler, optimum.x


def score(model, rows):
    scaler, weights = model
    return probabilities(scaler.transform(matrix(rows, INPUTS)), weights)


def evaluate(rows, params):
    ordered = sorted(rows, key=lambda row: row["id"])
    history = [row for row in ordered if row["observed"]]
    waiting = [row for row in ordered if not row["observed"]]
    labels = np.asarray([row["validated_tier"] for row in history], dtype=int)
    if np.any(labels == 0) or np.min(np.bincount(labels, minlength=4)[1:]) < 8:
        raise ValueError("Observed crates require at least eight examples in each verified tier 1, 2, and 3.")
    if any(row["validated_tier"] for row in waiting):
        raise ValueError("Crates awaiting fit must use zero for validated_tier.")
    train, test = train_test_split(history, test_size=.28, random_state=SEED, stratify=labels)
    fitted = fit(train)
    holdout = score(fitted, test)
    actual = np.asarray([row["validated_tier"] for row in test])
    thresholds = np.arange(1, 3)
    actual_cdf = actual[:, None] <= thresholds
    fit_labels = [row["validated_tier"] for row in train]
    baseline_cdf = np.cumsum(np.bincount(fit_labels, minlength=4)[1:] / len(train))[:-1]
    fit_rows = history if waiting else train
    candidates = waiting or test
    estimates = score(fit(fit_rows), candidates) if waiting else holdout
    support = matrix(fit_rows, INPUTS)
    low, high = support.min(axis=0), support.max(axis=0)
    records = []
    for row, shares, values in zip(candidates, estimates, matrix(candidates, INPUTS)):
        tier = int(shares.argmax()) + 1
        review = bool(shares.max() < params.confidence_floor or np.any((values < low) | (values > high)))
        records.append({
            "id": row["id"], "depot": row["depot"], "foam_channel": row["foam_channel"],
            "pickup_hours": row["pickup_hours"], "expected_liner_tier": number(np.sum(TIERS * shares)),
            "recommended_liner_mm": THICKNESSES[tier], "tier_confidence": number(shares.max()),
            "thin_probability": number(shares[0]), "standard_probability": number(shares[1]),
            "thick_probability": number(shares[2]), "review": review,
        })
    return {
        "metrics": {"holdout_crate_ranked_probability_score": number(np.mean(
                        (np.cumsum(holdout, axis=1)[:, :-1] - actual_cdf) ** 2)),
                    "holdout_train_frequency_rps": number(np.mean((baseline_cdf - actual_cdf) ** 2)),
                    "holdout_tier_mean_absolute_error": number(np.mean(np.abs(holdout.argmax(axis=1) + 1 - actual)))},
        "diagnostics": {"held_out_crates": len(test), "confidence_floor": params.confidence_floor,
                        "tier_thicknesses_mm": list(THICKNESSES.values()),
                        "release_source": "waiting-fit" if waiting else "held-out-replay"},
        "records": records,
    }
