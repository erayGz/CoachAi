from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from math import dist

from .contact_tracking import (
    FEET, MAX_TRACK_GAP, approach_velocity, ball_fits_pose, foot_ball_distance,
    offset, players_in, project, scale, similar_ball_size, visible_ball,
)
from .kick_assessment import has_fast_short_release, has_short_release_foot_evidence, short_release_tolerance
from .models import ShotMeasurements
from .shot_detection import ShotContact, UnscorableShotError, _foot_drive, _near_spare, find_single_contact, measure_shot
from .shot_vision import Ball, FrameObservation, Point, ShotVisionError, observe_flipped_balls
from .video_processing import VideoTimeline


@dataclass(frozen=True)
class ReleaseRetry:
    cost: float
    contact: ShotContact
    missing: tuple[tuple[int, Point], ...]


def recover_short_release(
    path: str, timeline: VideoTimeline, frames: list[FrameObservation], *, initial: ShotContact | None = None,
) -> tuple[list[FrameObservation], ShotContact, ShotMeasurements] | None:
    """Retry at most two frames when a strong kick has only one outgoing observation."""
    seed = _single_release_seed(frames)
    if seed is None or (initial is not None and not _same_release(seed.contact, initial)):
        return None
    positions = dict(seed.missing)
    origin = seed.contact.ball
    try:
        retry = observe_flipped_balls(path, timeline, set(positions))
    except ShotVisionError:
        return None
    additional = {}
    for frame in retry:
        predicted = positions[frame.index]
        matches = [ball for ball in frame.balls if _matches_departure(origin, ball, predicted)]
        if len(matches) == 1:
            additional[frame.index] = matches[0]
    if not additional:
        return None

    enhanced = [replace(frame, balls=(*frame.balls, additional[frame.index])) if frame.index in additional else frame
                for frame in frames]
    try:
        contact = find_single_contact(enhanced)
        measurements = measure_shot(enhanced, contact)
    except UnscorableShotError:
        return None
    added_path = [(frame.time, additional[frame.index]) for frame in frames if frame.index in additional]
    if (not _same_release(contact, seed.contact) or (initial is not None and not _same_release(contact, initial))
            or not any(observation in added_path for observation in contact.outgoing_ball)
            or not has_short_release_foot_evidence(contact)
            or not has_fast_short_release(contact, measurements, frames=enhanced)):
        return None
    return enhanced, contact, measurements


def _same_release(candidate: ShotContact, reference: ShotContact) -> bool:
    return (abs(candidate.frame.time - reference.frame.time) <= 0.07 and candidate.foot == reference.foot
            and dist(candidate.ball.center, reference.ball.center) <= reference.ball.radius)


def _single_release_seed(frames: list[FrameObservation]) -> ReleaseRetry | None:
    times = [frame.time for frame in frames]
    candidates = []
    for index, frame in enumerate(frames):
        if not frame.balls or frame.person_count != 1:
            continue
        players = players_in(frame)
        if len(players) != 1:
            continue
        torso = players[0].torso
        before = frames[bisect_left(times, frame.time - 0.22, 0, index):index]
        following = frames[index + 1:bisect_right(times, frame.time + MAX_TRACK_GAP, index + 1)]
        pose_window = frames[bisect_left(times, frame.time - 0.20):bisect_right(times, frame.time + 0.20)]
        for ball in frame.balls:
            if not visible_ball(ball) or not ball_fits_pose(ball, torso):
                continue
            foot = min(FEET, key=lambda side: foot_ball_distance(frame, ball, side))
            gap = foot_ball_distance(frame, ball, foot)
            # A foot can enter reach between decoded frames. The retry still has to pass normal contact verification.
            reach = ball.radius + 0.35 * torso
            strike = ShotContact(frame.time, foot, frame, ball, (0.0, 0.0))
            if gap > reach or not has_short_release_foot_evidence(strike):
                continue
            incoming = approach_velocity(before, frame.time, ball)
            if incoming is None or dist(incoming, (0, 0)) > 0.60:
                continue
            spares = [other for other in frame.balls if other is not ball]
            for position, departure in enumerate(following):
                delay = departure.time - frame.time
                if delay > 0.105:
                    break
                rest = project(ball.center, incoming, delay)
                if any(visible_ball(other) and similar_ball_size(ball, other)
                       and dist(other.center, rest) <= ball.radius for other in departure.balls):
                    break
                if delay < 0.025:
                    continue
                for outgoing in departure.balls:
                    travel = dist(outgoing.center, ball.center)
                    if (outgoing.motion_only or not similar_ball_size(ball, outgoing)
                            or travel < 45 * 2 * ball.radius * delay or _near_spare(outgoing, spares, incoming, delay)):
                        continue
                    direction = scale(offset(outgoing.center, ball.center), 1 / travel)
                    if _foot_drive(pose_window, foot, frame.time, direction) < 0.18 * torso:
                        continue
                    velocity = scale(direction, travel / delay)
                    missing = _missing_positions(following[position + 1:position + 3], strike, velocity)
                    if missing:
                        cost = gap / reach - 0.18 * (ball.confidence + outgoing.confidence)
                        candidates.append(ReleaseRetry(cost, strike, missing))

    best = min(candidates, key=lambda seed: seed.cost, default=None)
    if best is None or any(other.cost <= best.cost + 0.18 and (
        other.contact.foot != best.contact.foot or abs(other.contact.time - best.contact.time) > 0.08
        or dist(other.contact.ball.center, best.contact.ball.center) > best.contact.ball.radius
    ) for other in candidates):
        return None
    return best


def _missing_positions(frames: list[FrameObservation], seed: ShotContact,
                       velocity: Point) -> tuple[tuple[int, Point], ...]:
    width, height = seed.frame.image_size
    missing = []
    for frame in frames:
        predicted = project(seed.ball.center, velocity, frame.time - seed.time)
        if not (0 <= predicted[0] <= width and 0 <= predicted[1] <= height):
            continue
        if any(_matches_departure(seed.ball, ball, predicted) for ball in frame.balls):
            return ()
        missing.append((frame.index, predicted))
    return tuple(missing)


def _matches_departure(origin: Ball, ball: Ball, predicted: Point) -> bool:
    tolerance = min(short_release_tolerance(origin, predicted), max(0.025, 2.5 * origin.radius))
    return visible_ball(ball) and similar_ball_size(origin, ball) and dist(ball.center, predicted) <= tolerance
