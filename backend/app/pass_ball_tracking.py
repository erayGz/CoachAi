from dataclasses import replace
from math import dist

import cv2
import numpy as np

from .shot_vision import Ball, Point
from .video_processing import VideoTimeline


MAX_TRACKED_FRAMES = 3
MAX_TRACK_SECONDS = 0.10


def track_pass_ball(
    path: str, timeline: VideoTimeline, index: int, ball: Ball, reappears: int,
) -> tuple[tuple[int, Ball], ...]:
    """Follow a detected ball's appearance through at most three consecutive missing frames."""
    end = min(index + MAX_TRACKED_FRAMES, reappears - 1, len(timeline.frame_times) - 1)
    if not 0 <= index < end:
        return ()
    edge = max(timeline.metadata.width, timeline.metadata.height)
    radius = round(ball.radius * edge)
    if not 4 <= radius <= 64:
        return ()

    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened() or not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
            return ()
        ok, previous = capture.read()
        if not ok:
            return ()
        position = tuple(round(axis * edge) for axis in ball.center)
        return _track_ball_frames(capture, timeline, index, end, ball, edge, radius, previous, position)
    except cv2.error:
        return ()
    finally:
        capture.release()


def _track_ball_frames(capture, timeline, index, end, ball, edge, radius, previous, position):
    mask = patch_mask(radius)
    result = []
    for frame_index in range(index + 1, end + 1):
        if timeline.frame_times[frame_index] - timeline.frame_times[index] > MAX_TRACK_SECONDS:
            break
        ok, current = capture.read()
        if not ok:
            break
        target = match_image_patch_pair(previous, current, position, radius, mask)
        if target is None:
            break
        center: Point = (target[0] / edge, target[1] / edge)
        result.append((frame_index, replace(ball, center=center, motion_only=True)))
        previous, position = current, target
    return tuple(result)


def patch_mask(radius: int):
    half = round(1.05 * radius)
    yy, xx = np.ogrid[-half:half + 1, -half:half + 1]
    return ((xx * xx + yy * yy <= (0.95 * radius) ** 2) * 255).astype(np.uint8)


def match_image_patch_pair(previous, current, position, radius, mask):
    target = match_image_patch(previous, current, position, radius, mask)
    if target is None:
        return None
    reverse = match_image_patch(current, previous, target, radius, mask)
    if reverse is None or dist(reverse, position) > max(2, 0.35 * radius):
        return None
    return target


def match_image_patch(previous, current, position, radius, mask):
    half = mask.shape[0] // 2
    x, y = position
    height, width = previous.shape[:2]
    if x < half or x >= width - half or y < half or y >= height - half:
        return None
    patch = previous[y - half:y + half + 1, x - half:x + half + 1]
    # Near-uniform pixels cannot identify the same patch across two frames.
    if max(cv2.meanStdDev(patch, mask=mask)[1].ravel()) < 14:
        return None
    reach = round(1.65 * radius)
    left, top = max(x - half - reach, 0), max(y - half - reach, 0)
    search = current[top:min(y + half + reach + 1, height), left:min(x + half + reach + 1, width)]
    scores = cv2.matchTemplate(search, patch, cv2.TM_SQDIFF_NORMED, mask=mask)
    scores = np.where(np.isfinite(scores), scores, 1.0)
    loss, _, (dx, dy), _ = cv2.minMaxLoc(scores)
    if loss > 0.18:
        return None
    yy, xx = np.ogrid[:scores.shape[0], :scores.shape[1]]
    # A second comparably good region away from the best match makes the match ambiguous.
    separate = (xx - dx) ** 2 + (yy - dy) ** 2 > (0.95 * radius) ** 2
    if np.min(scores, where=separate, initial=1.0) - loss < 0.035:
        return None
    return (left + dx + half, top + dy + half)
