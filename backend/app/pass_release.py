from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import dist
from statistics import median

from .contact_tracking import (
    FEET, Foot, Player, ball_fits_pose, dot, foot_ball_distance, offset, players_in, project,
    same_player, scale, similar_ball_size, visible_ball,
)
from .models import EstimatedKickResponse
from .pass_detection import _retains_ball
from .shot_detection import ShotContact, _ball_stays_with_foot, _foot_drive
from .shot_vision import Ball, FrameObservation, Point


@dataclass(frozen=True)
class SlowRelease:
    cost: float
    frame: FrameObservation
    departure: FrameObservation
    foot: Foot
    ball: Ball


def estimate_slow_pass_release(frames: list[FrameObservation]) -> EstimatedKickResponse | None:
    """Use a sustained, slow release as evidence for an approximate contact."""
    times = [frame.time for frame in frames]
    people = {frame.time: players_in(frame) for frame in frames}
    candidates = []
    for index, frame in enumerate(frames):
        if not people[frame.time]:
            continue
        before = frames[bisect_left(times, frame.time - 0.29, 0, index):bisect_right(times, frame.time - 0.065, 0, index)]
        following = frames[index + 1:bisect_right(times, frame.time + 0.46, index + 1)]
        if len(before) < 2 or len(following) < 4:
            continue
        for ball in frame.balls:
            if not visible_ball(ball) or ball.confidence < 0.31:
                continue
            previous = _nearby_ball_history(before, ball)
            if len(previous) < 2:
                continue
            track = _track_ball(frame, ball, following)
            if len(track) < 5:
                continue
            end, finish = track[-1]
            displacement = offset(finish.center, ball.center)
            travel = dist(displacement, (0, 0))
            elapsed = end.time - frame.time
            if travel < 1.55 * ball.radius or elapsed < 0.14:
                continue
            direction = scale(displacement, 1 / travel)
            prior_speed = median(dot(offset(ball.center, item.center), direction) / (frame.time - time)
                                 for time, item in previous)
            if travel / elapsed < max(0.07, 1.35 * prior_speed):
                continue
            progress = [dot(offset(item.center, ball.center), direction) for _, item in track]
            if sum(right - left >= 0.12 * ball.radius for left, right in zip(progress, progress[1:])) < 3:
                continue
            for player in people[frame.time]:
                candidate = _match_release(frame, ball, track, player, frames, times, people, direction)
                if candidate is not None:
                    candidates.append(candidate)

    best = min(candidates, key=lambda item: item.cost, default=None)
    if best is None or any(item.cost <= best.cost + 0.20 and (
        item.foot != best.foot or abs(item.frame.time - best.frame.time) > 0.14
        or dist(item.ball.center, best.ball.center) > 2 * best.ball.radius
    ) for item in candidates):
        return None
    return EstimatedKickResponse(
        contactTimeSeconds=round(best.frame.time, 3), contactFrameIndex=best.frame.index,
        firstDepartureSeconds=round(best.departure.time, 3), kickingFoot=best.foot,
    )


def _nearby_ball_history(frames: list[FrameObservation], ball: Ball) -> list[tuple[float, Ball]]:
    previous = []
    for frame in frames:
        matches = [item for item in frame.balls if visible_ball(item) and item.confidence >= 0.30
                   and similar_ball_size(ball, item) and dist(ball.center, item.center) <= 1.65 * ball.radius]
        if len(matches) == 1:
            previous.append((frame.time, matches[0]))
    return previous


def _track_ball(
    frame: FrameObservation, ball: Ball, following: list[FrameObservation],
) -> list[tuple[FrameObservation, Ball]]:
    track = [(frame, ball)]
    velocity = (0.0, 0.0)
    limit = max(0.010, 0.76 * ball.radius)
    for later in following:
        previous_frame, previous = track[-1]
        gap = later.time - previous_frame.time
        if gap > 0.095:
            break
        if gap <= 0:
            continue
        expected = project(previous.center, velocity, gap)
        matches = []
        for item in later.balls:
            if not visible_ball(item) or item.confidence < 0.27 or not similar_ball_size(ball, item):
                continue
            error = dist(expected, item.center)
            if error <= limit:
                cost = error / limit + 0.60 * abs(1 - item.radius / ball.radius) - 0.32 * item.confidence
                matches.append((cost, item))
        matches.sort(key=lambda match: match[0])
        if not matches:
            continue
        if len(matches) > 1 and matches[1][0] - matches[0][0] < 0.16:
            break
        observed = matches[0][1]
        velocity = scale(offset(observed.center, previous.center), 1 / gap)
        track.append((later, observed))
    return track


def _match_release(
    frame: FrameObservation, ball: Ball, track: list[tuple[FrameObservation, Ball]], player: Player,
    frames: list[FrameObservation], times: list[float], people: dict[float, list[Player]], direction: Point,
) -> SlowRelease | None:
    if not ball_fits_pose(ball, player.torso):
        return None
    feet = sorted((foot_ball_distance(player.pose, ball, foot), foot) for foot in FEET)
    gap, foot = feet[0]
    if gap > 1.12 * ball.radius or feet[1][0] - gap < 0.30 * ball.radius:
        return None
    separated = []
    for later, observed in track[1:]:
        role = same_player(people[later.time], player)
        if role is not None and foot_ball_distance(role.pose, observed, foot) >= observed.radius + 0.08 * role.torso:
            separated.append(later)
    if len(separated) < 2 or separated[0].time - frame.time > 0.16:
        return None
    poses = [role.pose for sample in frames if abs(sample.time - frame.time) <= 0.25
             and (role := same_player(people[sample.time], player)) is not None]
    if _foot_drive(poses, foot, frame.time, direction) < 0.06 * player.torso:
        return None
    outgoing = tuple((sample.time, observed) for sample, observed in track[1:])
    contact = ShotContact(frame.time, foot, player.pose, ball, direction, outgoing_ball=outgoing)
    if _ball_stays_with_foot(poses, contact) or _retains_ball(times, people, list(outgoing), contact, player):
        return None

    departure = separated[0]
    cost = 3 * (departure.time - frame.time) + 0.40 * gap / ball.radius - 0.10 * ball.confidence
    return SlowRelease(cost, frame, departure, foot, ball)
