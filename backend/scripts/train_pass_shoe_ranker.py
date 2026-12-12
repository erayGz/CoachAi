"""Fit Pass Lab's pairwise shoe ranker from labeled feature comparisons."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np


def fit(rows):
    clips_by_source = defaultdict(set)
    for row in rows:
        clips_by_source[row["group"]].add(row["id"])
    rows_per_clip = Counter(row["id"] for row in rows)
    importance = np.asarray([
        1 / (len(clips_by_source) * len(clips_by_source[row["group"]]) * rows_per_clip[row["id"]])
        for row in rows
    ])
    differences = np.asarray([row["positive"] for row in rows]) - np.asarray([row["negative"] for row in rows])
    coefficients = np.zeros(differences.shape[1])
    for _ in range(650):
        residuals = 1 / (1 + np.exp(np.clip(differences @ coefficients, -30, 30)))
        gradient = differences.T @ (importance * residuals) - 0.055 * coefficients
        coefficients = np.maximum(0, coefficients + 0.25 * gradient)
    return coefficients


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("features", type=Path)
    args = parser.parse_args()
    dataset = json.loads(args.features.read_text(encoding="utf-8"))
    rows = dataset["rows"]
    result = {
        "featureOrder": dataset["featureOrder"],
        "trainingClips": len({row["id"] for row in rows}),
        "sourceGroups": len({row["group"] for row in rows}),
        "trainingPairs": len(rows),
        "weights": fit(rows).round(6).tolist(),
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
