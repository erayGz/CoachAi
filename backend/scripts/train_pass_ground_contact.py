"""Fit the relative foot ranking used for a visibly connected gentle pass."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np


def pairs(rows):
    by_clip = defaultdict(list)
    for row in rows:
        by_clip[row["clip"]].append(row)
    for clip, (first, second) in by_clip.items():
        if first["group"] != second["group"] or {first["label"], second["label"]} != {0, 1}:
            raise ValueError(f"{clip} needs a positive and a negative foot from the same recording.")
        active, support = (first, second) if first["label"] else (second, first)
        yield clip, active["group"], np.asarray(active["features"]) - support["features"]


def fit(examples):
    design = np.asarray([difference for _, _, difference in examples])
    groups = Counter(group for _, group, _ in examples)
    importance = np.asarray([1 / (len(groups) * groups[group]) for _, group, _ in examples])
    weights = np.zeros(design.shape[1])
    for _ in range(500):
        error = 1 / (1 + np.exp(np.clip(design @ weights, -30, 30)))
        # Stronger directed motion or a closer foot must not lower a candidate's rank.
        weights = np.maximum(0, weights + 0.20 * (design.T @ (importance * error) - 0.18 * weights))
    return weights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("features", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    dataset = json.loads(args.features.read_text(encoding="utf-8"))
    examples = list(pairs(dataset["rows"]))
    groups = {group for _, group, _ in examples}
    if len(groups) < 2:
        raise ValueError("At least two independent recordings are needed to check the ranker.")
    folds = []
    for clip, source, difference in examples:
        weights = fit([example for example in examples if example[1] != source])
        folds.append({"clip": clip, "excludedGroup": source, "learnedMargin": round(float(difference @ weights), 6),
                      "nearestMargin": round(float(difference[0]), 6)})
    result = {"featureOrder": dataset["featureOrder"], "weights": fit(examples).round(6).tolist(),
              "trainingClips": len(examples), "sourceGroups": sorted(groups), "leaveOneSourceOut": folds}
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
