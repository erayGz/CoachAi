from dataclasses import dataclass
from math import dist

import cv2
import numpy as np

from .contact_tracking import FEET, Foot, dot, offset, players_in, project, scale
from .pass_ball_tracking import match_image_patch_pair, patch_mask
from .pass_shoe_ranking import RankedShoe, rank_shoe_candidates
from .shot_vision import Ball, FrameObservation, Point
from .video_processing import VideoTimeline


@dataclass(frozen=True)
class FootPatchMatch:
    before_index: int
    after_index: int
    before: Point
    after: Point
    before_time: float
    after_time: float


@dataclass(frozen=True)
class FollowThroughReview:
    matches: tuple[FootPatchMatch, ...] = ()
    ranked_shoes: tuple[RankedShoe, ...] = ()


def track_shoe_near_ball(
    path: str, observations: list[tuple[FrameObservation, Ball]], departure: Point,
) -> tuple[FootPatchMatch, ...]:
    """Track a ball-adjacent image patch independently of pose landmarks."""
    speed = dist(departure, (0.0, 0.0))
    if speed <= 0.045:
        return ()
    away = scale(departure, -1 / speed)
    # Stay within the short release window and skip pairs with an unobserved ball.
    ordered = sorted(observations, key=lambda sample: sample[0].index)[-4:]
    pairs = [(before, after) for before, after in zip(ordered, ordered[1:])
             if after[0].index == before[0].index + 1 and 0 < after[0].time - before[0].time <= 0.055]
    if not pairs:
        return ()
    needed = {frame.index for pair in pairs for frame, _ in pair}
    first = min(needed)
    if max(needed) - first > 8:
        return ()
    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened() or not capture.set(cv2.CAP_PROP_POS_FRAMES, first):
            return ()
        images = {}
        for index in range(first, max(needed) + 1):
            ok, image = capture.read()
            if not ok:
                return ()
            if index in needed:
                images[index] = image
        matches = []
        for (before, old_ball), (after, ball) in pairs:
            image = images[after.index]
            edge = max(image.shape[:2])
            seed = project(ball.center, away, 1.30 * ball.radius)
            pixels = tuple(round(axis * edge) for axis in seed)
            radius = round(0.42 * ball.radius * edge)
            if not 6 <= radius <= 40:
                continue
            earlier = match_image_patch_pair(image, images[before.index], pixels, radius, patch_mask(radius))
            if earlier is None:
                continue
            previous = (earlier[0] / edge, earlier[1] / edge)
            # Ignore a match that could be tracking the ball itself or a distant patch.
            separation = dist(previous, old_ball.center) / old_ball.radius
            current = (pixels[0] / edge, pixels[1] / edge)
            if 1.10 <= separation <= 2.20 and dist(previous, current) >= 0.12 * ball.radius:
                matches.append(FootPatchMatch(before.index, after.index, previous, current, before.time, after.time))
        return tuple(matches)
    except cv2.error:
        return ()
    finally:
        capture.release()


def backtrack_follow_through_shoe(
    path: str, timeline: VideoTimeline, anchor: FrameObservation, ball: Ball, early: FootPatchMatch,
    early_ball: Ball | None = None,
) -> FollowThroughReview:
    """Rank visible shoes before following the first candidate back toward the release."""
    first, last = early.before_index, anchor.index
    if not early.after_index < last <= first + 6 or anchor.time - early.after_time > 0.18:
        return FollowThroughReview()
    elapsed = early.after_time - early.before_time
    if elapsed <= 0:
        return FollowThroughReview()
    forecast = project(early.after, offset(early.after, early.before), (anchor.time - early.after_time) / elapsed)
    feet = _follow_through_feet(anchor, forecast, ball.radius)
    if not feet:
        return FollowThroughReview()

    width, height = timeline.metadata.width, timeline.metadata.height
    edge = max(width, height)
    radius = round(0.46 * ball.radius * edge)
    if not 8 <= radius <= 48:
        return FollowThroughReview()
    points = [tuple(round(axis * edge) for axis in point) for point in (early.before, early.after)]
    points.extend(tuple(round(axis * edge) for axis in center) for _, center in feet)
    left, top = (max(0, min(point[axis] for point in points) - 4 * radius) for axis in (0, 1))
    right = min(width, max(point[0] for point in points) + 4 * radius + 1)
    bottom = min(height, max(point[1] for point in points) + 4 * radius + 1)

    def local(point: Point) -> tuple[int, int]:
        return (round(point[0] * edge) - left, round(point[1] * edge) - top)

    def full(point: Point) -> Point:
        return ((point[0] + left) / edge, (point[1] + top) / edge)

    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened() or not capture.set(cv2.CAP_PROP_POS_FRAMES, first):
            return FollowThroughReview()
        crops = []
        reference_image = None
        for index in range(first, last + 1):
            ok, image = capture.read()
            if not ok:
                return FollowThroughReview()
            if index == early.after_index:
                reference_image = image
            crops.append(cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_BGR2GRAY))
        ranked = ()
        if early_ball is not None and reference_image is not None and len(feet) > 1:
            flow_radius = max(8, round(0.65 * early_ball.radius * edge))
            forward = _track_foot_features(crops[early.after_index - first:][::-1], local(early.after), flow_radius)
            flow = full(forward[0][1]) if forward and forward[0][0] == 0 else None
            ranked = rank_shoe_candidates(reference_image, image, early.after, early_ball, ball, feet, flow)
        # A rank proposes a crop. It cannot verify the foot or override the contact gate.
        if len(ranked) > 1:
            seed = ranked[0].center
        else:
            seed = feet[0][1]
            if len(feet) > 1 and abs(dist(feet[1][1], forecast) - dist(seed, forecast)) < 0.45 * ball.radius:
                return FollowThroughReview()
        track = _track_foot_features(crops, local(seed), radius)
    except cv2.error:
        return FollowThroughReview()
    finally:
        capture.release()

    matches = tuple(
        FootPatchMatch(first + i, first + j, full(before), full(after),
                       timeline.frame_times[first + i], timeline.frame_times[first + j])
        for (i, before), (j, after) in zip(track, track[1:])
    )
    return FollowThroughReview(matches, ranked if len(ranked) > 1 else ())


def _follow_through_feet(anchor: FrameObservation, forecast: Point, radius: float) -> list[tuple[Foot, Point]]:
    candidates = []
    for player in players_in(anchor):
        shoes = []
        for foot, (ankle, _, toe) in FEET.items():
            start, end = player.pose.joint(toe), player.pose.joint(ankle)
            if start is None or end is None:
                continue
            middle = project(start, offset(end, start), 0.30)
            shoes.append((dist(start, forecast), foot, (middle[0], middle[1] + 0.18 * radius)))
        shoes.sort(key=lambda shoe: shoe[0])
        if shoes and shoes[0][0] <= 2.25 * radius:
            candidates.append(shoes)
    # A close competing player means the late shoe seed is unresolved.
    if len(candidates) != 1:
        return []
    return [(foot, center) for _, foot, center in candidates[0]]


def _track_foot_features(crops, seed: tuple[int, int], radius: int) -> list[tuple[int, Point]]:
    mask = np.zeros(crops[-1].shape, dtype=np.uint8)
    cv2.circle(mask, seed, radius, 255, -1)
    corners = cv2.goodFeaturesToTrack(crops[-1], maxCorners=36, qualityLevel=0.015,
                                     minDistance=max(3, round(0.15 * radius)), mask=mask)
    if corners is None:
        return []
    center = np.asarray(seed, dtype=float)
    track = [(len(crops) - 1, (float(center[0]), float(center[1])))]
    for index in range(len(crops) - 2, -1, -1):
        after, before = crops[index + 1], crops[index]
        options = dict(winSize=(35, 35), maxLevel=3)
        earlier, found, error = cv2.calcOpticalFlowPyrLK(after, before, corners, None, **options)
        if earlier is None:
            break
        reverse, returned, _ = cv2.calcOpticalFlowPyrLK(before, after, earlier, None, **options)
        if reverse is None:
            break
        round_trip = np.linalg.norm(reverse - corners, axis=2)[:, 0]
        stable = (found[:, 0] > 0) & (returned[:, 0] > 0) & (round_trip <= 1.5) & (error[:, 0] < 24)
        if np.count_nonzero(stable) < 3:
            break
        shifts = (earlier - corners)[stable, 0]
        median = np.median(shifts, axis=0)
        cluster = np.linalg.norm(shifts - median, axis=1) <= max(3, 0.16 * radius)
        if np.count_nonzero(cluster) < 3:
            break
        center += np.median(shifts[cluster], axis=0)
        corners = earlier[stable][cluster]
        track.append((index, (float(center[0]), float(center[1]))))
    return track[::-1]


def join_foot_tracks(
    early: tuple[FootPatchMatch, ...], late: tuple[FootPatchMatch, ...], radius: float,
) -> tuple[FootPatchMatch, ...]:
    """Join only when both trackers locate the same patch across a shared frame pair."""
    by_pair = {(match.before_index, match.after_index): match for match in early}
    for match in late:
        original = by_pair.get((match.before_index, match.after_index))
        if (original is not None and dist(original.before, match.before) <= 0.35 * radius
                and dist(original.after, match.after) <= 0.35 * radius):
            return tuple(item for item in early if item.after_index <= match.after_index) + tuple(
                item for item in late if item.before_index >= match.after_index
            )
    return ()


def foot_patch_supports_turn(
    matches: tuple[FootPatchMatch, ...], arrival: Point, departure: Point, crossover: float, radius: float,
) -> bool:
    """Check that the same patch persists into the turn and moves toward the ball's change."""
    change = offset(departure, arrival)
    magnitude = dist(change, (0.0, 0.0))
    if magnitude <= 0:
        return False
    for earlier, later in zip(matches, matches[1:]):
        if not (earlier.after_index == later.before_index
                and dist(earlier.after, later.before) <= 0.35 * radius
                and later.before_time - 0.025 <= crossover <= later.after_time + 0.025):
            continue
        movement = offset(later.after, later.before)
        travel = dist(later.after, later.before)
        if travel > 0.10 * radius and dot(movement, change) >= 0.65 * travel * magnitude:
            return True
    return False
