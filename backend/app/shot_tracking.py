from collections.abc import Iterator
from dataclasses import dataclass, replace
from math import atan2, degrees, dist

from .contact_tracking import visible_ball
from .contact_tracking import dot as _dot, offset as _offset, project as _project, scale as _scale
from .models import ShotBallFlight
from .shot_detection import (
    CONTACT_REACH_TORSO_RATIO, FEET, INTERPOLATED_CONTACT_REACH_RADII, MAX_CONTACT_INTERPOLATION_GAP,
    ShotContact, _closest_foot, _joint_center, _unique_foot_crossing,
)
from .shot_vision import Ball, FrameObservation, Point


CONTACT_POSE_WINDOW = 0.13
CONTACT_JOINTS = tuple(index for ankle, _, toe in FEET.values() for index in (ankle, toe))


@dataclass(frozen=True)
class FlightTrack:
    start: float
    ball: Ball
    velocity: Point
    cost: float
    observations: tuple[tuple[float, Ball], ...]


def observe_ball_flight(frames: list[FrameObservation], contact: ShotContact) -> ShotBallFlight | None:
    """Measure the visible part of the selected ball's initial path in image coordinates."""
    return summarize_ball_flight(observed_ball_path(frames, contact))


def summarize_ball_flight(outgoing: list[tuple[float, Ball]]) -> ShotBallFlight | None:
    if len(outgoing) < 3 or outgoing[-1][0] - outgoing[0][0] < 0.055:
        return None
    first_time, first = outgoing[0]
    last_time, last = outgoing[-1]
    second = outgoing[1][1]
    dx, dy = _offset(second.center, first.center)
    return ShotBallFlight(
        sampleCount=len(outgoing),
        observedSeconds=round(last_time - first_time, 3),
        imageDirectionDegrees=round(degrees(atan2(-dy, dx)), 1),
        projectedTravelBallDiameters=round(dist(first.center, last.center) / (2 * first.radius), 2),
    )


def observed_ball_path(frames: list[FrameObservation], contact: ShotContact) -> list[tuple[float, Ball]]:
    seeds = [(time, ball) for time, ball in contact.outgoing_ball
             if time >= contact.time and visible_ball(ball)]
    return extend_ball_observations(frames, seeds, until=contact.time + 0.60)


def extend_ball_observations(
    frames: list[FrameObservation], seeds: list[tuple[float, Ball]], *, until: float,
) -> list[tuple[float, Ball]]:
    outgoing = list(seeds)
    if len(outgoing) < 2:
        return outgoing
    for frame in frames:
        time, previous = outgoing[-1]
        gap = frame.time - time
        if gap <= 0:
            continue
        if gap > 0.10 or frame.time > until:
            break
        prior_time, prior = outgoing[-2]
        velocity = _scale(_offset(previous.center, prior.center), 1 / (time - prior_time))
        expected = _project(previous.center, velocity, gap)
        tolerance = max(1.4 * previous.radius, 0.009, 0.28 * dist(previous.center, expected))
        matches = [
            ball for ball in frame.balls if visible_ball(ball)
            and 0.55 <= ball.radius / previous.radius <= 1.65
            and dist(ball.center, expected) <= tolerance
            and _dot(_offset(ball.center, previous.center), velocity) > 0
        ]
        if len(matches) > 1:
            break
        if matches:
            outgoing.append((frame.time, matches[0]))

    return outgoing


def flight_tracks(frames: list[FrameObservation], radius: float | None = None, *, short_motion: bool = False) -> Iterator[FlightTrack]:
    """Link three distinct observations using timestamps and approximately constant image velocity."""
    if radius is None:
        candidates = [tuple(ball for ball in frame.balls if not ball.motion_only) for frame in frames]
    else:
        candidates = [tuple(ball for ball in frame.balls if 0.30 <= ball.radius / radius <= 2.2) for frame in frames]
    for i, frame in enumerate(frames):
        for j in range(i + 1, len(frames)):
            gap = frames[j].time - frame.time
            if gap > 0.095:
                break
            if gap < 0.018:
                continue
            for first in candidates[i]:
                for second in candidates[j]:
                    if not 0.42 <= second.radius / first.radius <= 2.4:
                        continue
                    velocity = _scale(_offset(second.center, first.center), 1 / gap)
                    speed = dist(velocity, (0, 0))
                    if not (0.055 if short_motion else 0.24) <= speed <= 2.2:
                        continue
                    for k in range(j + 1, len(frames)):
                        elapsed = frames[k].time - frames[j].time
                        if elapsed > 0.11:
                            break
                        if gap + elapsed < 0.065:
                            continue
                        predicted = _project(second.center, velocity, elapsed)
                        for third in candidates[k]:
                            residual = dist(third.center, predicted)
                            tolerance = max(0.005, 0.95 * first.radius, 0.12 * speed * elapsed)
                            if residual > tolerance or not 0.42 <= third.radius / first.radius <= 2.4:
                                continue
                            confidence = (first.confidence + second.confidence + third.confidence) / 3
                            travel = _offset(third.center, first.center)
                            minimum_travel = max(0.005, 1.15 * first.radius) if short_motion else max(0.018, 2 * first.radius)
                            if _dot(travel, velocity) <= 0 or dist(travel, (0, 0)) < minimum_travel:
                                continue
                            yield FlightTrack(frame.time, first, _scale(travel, 1 / (gap + elapsed)),
                                              residual / tolerance - confidence,
                                              ((frame.time, first), (frames[j].time, second), (frames[k].time, third)))


def track_local_contact(frames: list[FrameObservation], anchor_time: float) -> ShotContact | None:
    """Join a detected ball at rest to a local flight and an independently observed kick."""
    matches = []
    for i, frame in enumerate(frames):
        if abs(frame.time - anchor_time) > 0.48:
            continue
        contact_min, contact_max = frame.time - 0.012, frame.time + 0.32
        # A flight can only lead to a contact pose within this union of pose windows.
        possible_poses = [sample for sample in frames
                          if contact_min - CONTACT_POSE_WINDOW - 1e-9 <= sample.time
                          <= contact_max + CONTACT_POSE_WINDOW + 1e-9]
        for ball in frame.balls:
            if ball.motion_only or ball.blurred or ball.confidence < 0.18:
                continue
            if not _foot_can_reach_ball(possible_poses, ball):
                continue
            rest_radius = max(0.007, 0.9 * ball.radius)
            if not any(0.025 <= frame.time - prior.time <= 0.20
                       and any(not candidate.motion_only and not candidate.blurred
                               and 0.5 <= candidate.radius / ball.radius <= 2
                               and dist(candidate.center, ball.center) <= rest_radius for candidate in prior.balls)
                       for prior in frames[:i]):
                continue
            nearby = [after for after in frames[i + 1:] if after.time - frame.time <= 0.49]
            # Restrict the search to where this ball could travel before the next three observations.
            nearby = [replace(after, balls=tuple(
                candidate for candidate in after.balls
                if rest_radius < dist(candidate.center, ball.center) <= min(0.24, 2.2 * (after.time - frame.time))
            )) for after in nearby]
            for track in flight_tracks(nearby, ball.radius):
                velocity = track.velocity
                backtrack = _dot(_offset(track.ball.center, ball.center), velocity) / _dot(velocity, velocity)
                when = track.start - backtrack
                if not 0.015 <= backtrack <= 0.24 or not contact_min <= when <= contact_max:
                    continue
                residual = dist(ball.center, _project(track.ball.center, velocity, -backtrack))
                if residual > max(0.008, ball.radius):
                    continue
                if any(when + 0.06 < after.time <= track.start + 0.09
                       and any(not candidate.motion_only and not candidate.blurred
                               and dist(candidate.center, ball.center) <= rest_radius for candidate in after.balls)
                       for after in frames[i + 1:]):
                    continue
                direction = _scale(velocity, 1 / dist(velocity, (0, 0)))
                window = [sample for sample in frames if abs(sample.time - when) <= CONTACT_POSE_WINDOW]
                start, end = max(frame.time, when - 0.035), when + 0.035
                foot = (_closest_foot(window, start, end, ball, direction, "occluded")
                        or _unique_foot_crossing(window, start, end, ball, direction))
                if foot is not None:
                    foot_cost, contact = foot
                    cost = foot_cost + 0.25 * track.cost + 10 * residual - 0.2 * ball.confidence
                    matches.append((cost, replace(contact, outgoing_ball=track.observations)))

    if not matches:
        return None
    matches.sort(key=lambda match: match[0])
    cost, best = matches[0]
    for other_cost, other in matches[1:]:
        if other_cost - cost > 0.15:
            break
        if (abs(best.time - other.time) > 0.12 or best.foot != other.foot
                or dist(best.ball.center, other.ball.center) > max(0.02, 2 * best.ball.radius)):
            return None
    return best


def _foot_can_reach_ball(frames: list[FrameObservation], ball: Ball) -> bool:
    """Keep any anchor a later direct or interpolated foot contact could use."""
    epsilon = 1e-9
    for frame in frames:
        hip, shoulder = _joint_center(frame, 23, 24), _joint_center(frame, 11, 12)
        if hip is None or shoulder is None:
            continue
        reach = ball.radius + CONTACT_REACH_TORSO_RATIO * dist(hip, shoulder)
        if any((point := frame.joint(joint)) is not None and dist(point, ball.center) <= reach + epsilon
               for joint in CONTACT_JOINTS):
            return True

    reach = INTERPOLATED_CONTACT_REACH_RADII * ball.radius
    for before, after in zip(frames, frames[1:]):
        if after.time - before.time > MAX_CONTACT_INTERPOLATION_GAP:
            continue
        for joint in CONTACT_JOINTS:
            origin, finish = before.joint(joint), after.joint(joint)
            if origin is None or finish is None or origin == finish:
                continue
            step = _offset(finish, origin)
            fraction = _dot(_offset(ball.center, origin), step) / _dot(step, step)
            if 0 < fraction < 1 and dist(ball.center, _project(origin, step, fraction)) <= reach + epsilon:
                return True
    return False
