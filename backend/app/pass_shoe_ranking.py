from dataclasses import dataclass
from math import dist, exp

import cv2
import numpy as np

from .contact_tracking import Foot, offset, project
from .shot_vision import Ball, Point


# Pairwise ranker from 24 clips and 534 comparisons. Scores only prioritize a shoe to inspect.
SHOE_WEIGHTS = (0.359479, 0.304319, 0.215451, 0.312088, 0.070257, 0.136813, 1.021203, 0.912363, 0.474060)
PATCH_SIZE = 40
ROWS, COLUMNS = np.ogrid[:PATCH_SIZE, :PATCH_SIZE]
INNER = (ROWS - 19.5) ** 2 + (COLUMNS - 19.5) ** 2 <= 15.5 ** 2


@dataclass(frozen=True)
class RankedShoe:
    foot: Foot
    center: Point
    score: float


@dataclass(frozen=True)
class ShoeAppearance:
    light: np.ndarray
    gradient: np.ndarray
    histogram: np.ndarray
    median: np.ndarray
    bright: float
    edges: float


def rank_shoe_candidates(
    before: np.ndarray, after: np.ndarray, reference: Point, before_ball: Ball, after_ball: Ball,
    candidates: list[tuple[Foot, Point]], flow: Point | None,
) -> tuple[RankedShoe, ...]:
    """Evaluate the same appearance and motion features used by the local training script."""
    edge = max(before.shape[:2])
    if before.shape != after.shape or before_ball.radius <= 0 or after_ball.radius <= 0:
        return ()
    origin = _shoe_appearance(before, reference, before_ball.radius, edge)
    if origin is None:
        return ()
    relative = project(reference, offset(after_ball.center, before_ball.center), 1.0)
    radius = after_ball.radius
    ranked = []
    for side, center in candidates:
        target = _shoe_appearance(after, center, radius, edge)
        if target is None:
            continue
        optical = exp(-dist(flow, center) / (radius * 0.65)) if flow is not None else 0.0
        position = exp(-dist(reference, center) / (radius * 1.6))
        translated = exp(-dist(relative, center) / (radius * 1.6))
        features = (*_appearance_similarity(origin, target), optical, position, translated)
        score = sum(weight * feature for weight, feature in zip(SHOE_WEIGHTS, features, strict=True))
        ranked.append(RankedShoe(side, center, score))
    return tuple(sorted(ranked, key=lambda item: item.score, reverse=True))


def _shoe_appearance(image: np.ndarray, center: Point, radius: float, edge: int) -> ShoeAppearance | None:
    radius_px = max(8.0, 0.75 * radius * edge)
    x, y = center[0] * edge, center[1] * edge
    height, width = image.shape[:2]
    if not (radius_px <= x < width - radius_px and radius_px <= y < height - radius_px):
        return None
    size = 2 * round(radius_px) + 1
    crop = cv2.getRectSubPix(image, (size, size), (x, y))
    interpolation = cv2.INTER_AREA if size > PATCH_SIZE else cv2.INTER_LINEAR
    crop = cv2.resize(crop, (PATCH_SIZE, PATCH_SIZE), interpolation=interpolation)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    light = lab[:, :, 0] / 255.0
    gx = cv2.Sobel(light, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(light, cv2.CV_32F, 0, 1, ksize=3)
    gradient = cv2.magnitude(gx, gy)
    selected = lab[INNER]
    histogram = []
    for channel, limits in enumerate(((0, 256), (48, 208), (48, 208))):
        values = np.histogram(selected[:, channel], bins=8, range=limits)[0].astype(float)
        histogram.extend(values / max(1.0, values.sum()))
    return ShoeAppearance(light, gradient, np.asarray(histogram), np.median(selected, axis=0),
                          float(np.mean(light[INNER] > 0.72)), float(np.mean(gradient[INNER] > 0.22)))


def _appearance_similarity(first: ShoeAppearance, last: ShoeAppearance) -> tuple[float, ...]:
    light_score = gradient_score = 0.0
    for angle in (-18, 0, 18):
        matrix = cv2.getRotationMatrix2D((19.5, 19.5), angle, 1)
        light = cv2.warpAffine(last.light, matrix, (PATCH_SIZE, PATCH_SIZE), borderMode=cv2.BORDER_REPLICATE)
        gradient = cv2.warpAffine(last.gradient, matrix, (PATCH_SIZE, PATCH_SIZE), borderMode=cv2.BORDER_REPLICATE)
        for shift in ((0, 0), (0, -3), (0, 3), (-3, 0), (3, 0)):
            light_score = max(light_score, _correlation(first.light[INNER], np.roll(light, shift, (0, 1))[INNER]))
            gradient_score = max(gradient_score,
                                 _correlation(first.gradient[INNER], np.roll(gradient, shift, (0, 1))[INNER]))
    return (light_score, gradient_score, 1 - float(np.abs(first.histogram - last.histogram).sum()) / 6,
            exp(-dist(first.median, last.median) / 37),
            1 - abs(first.bright - last.bright), 1 - abs(first.edges - last.edges))


def _correlation(first: np.ndarray, last: np.ndarray) -> float:
    first, last = first - first.mean(), last - last.mean()
    norms = np.linalg.norm(first) * np.linalg.norm(last)
    return max(0.0, float(np.dot(first, last) / (norms + 1e-6)))
