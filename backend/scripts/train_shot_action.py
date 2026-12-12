"""Fit the image-direction and backswing part of the auxiliary shot classifier."""

import argparse
from collections import Counter
import json
from math import radians, sin
from pathlib import Path

import numpy as np


def vector(row):
    return (1.0, sin(radians(row["imageDirectionDegrees"])), min(2.0, row["preContactSwingTorsoLengths"]))


def fit(rows):
    values = np.asarray([vector(row) for row in rows])
    target = np.asarray([row["shot"] for row in rows], dtype=float)
    if set(target) != {0, 1}:
        raise ValueError("Both shots and passes are required.")
    counts = Counter((row["shot"], row["sourceGroup"]) for row in rows)
    group_counts = Counter(label for label, _ in counts)
    weights = np.asarray([0.5 / (group_counts[row["shot"]] * counts[row["shot"], row["sourceGroup"]])
                          for row in rows])
    coefficients = np.zeros(values.shape[1])
    for _ in range(600):
        prediction = 1 / (1 + np.exp(-(values @ coefficients)))
        gradient = values.T @ (weights * (prediction - target)) + 0.02 * np.r_[0.0, coefficients[1:]]
        coefficients -= 0.5 * gradient
    return coefficients


def margin(row, coefficients):
    return round(float(np.dot(vector(row), coefficients)), 6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("features", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.features.read_text(encoding="utf-8"))["features"]
    groups = sorted({row["sourceGroup"] for row in rows})
    held_out = []
    for group in groups:
        other_groups = [row for row in rows if row["sourceGroup"] != group]
        if len({row["shot"] for row in other_groups}) < 2:
            continue
        fitted = fit(other_groups)
        held_out.extend({**row, "margin": margin(row, fitted)} for row in rows if row["sourceGroup"] == group)
    negatives = [row["margin"] for row in held_out if not row["shot"]]
    if not negatives:
        raise ValueError("At least two independent pass sources are required for calibration.")
    # Keep a small margin around the hardest seen held-out pass.
    threshold = round(max(0.0, max(negatives)) + 0.05, 6)
    final = fit(rows)
    result = {"coefficients": final.round(6).tolist(), "threshold": threshold, "leaveOneSourceOut": held_out,
              "inSample": [{**row, "margin": margin(row, final)} for row in rows]}
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
