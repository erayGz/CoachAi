from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from math import dist

from .models import EstimatedKickResponse
from .shot_detection import FEET, Foot, _approach_velocity, _dot, _joint_center, _offset, _project, _scale
from .shot_tracking import FlightTrack, flight_tracks
from .shot_vision import FrameObservation, InferenceRegion, Point, ShotVisionError, observe_video
from .video_processing import VideoTimeline


@dataclass(frozen=True)
class Pose:
    hip: Point
    torso: float
    joints: FrameObservation

    def foot(self, side: Foot) -> Point | None:
        ankle, _, toe = FEET[side]
        return self.joints.joint(toe) or self.joints.joint(ankle)


@dataclass(frozen=True)
class Candidate:
    cost: float
    frame: FrameObservation
    first_departure: float
    foot: Foot
    origin: Point
    diameter: float


def estimate_kick(
    scans: list[list[FrameObservation]], image_edge_pixels: int, *, fixed_pixels: float | None = None,
) -> EstimatedKickResponse | None:
    """Estimate a contact window from one visible departure, with scores reserved for verified contacts."""
    candidate = _best_candidate(scans, image_edge_pixels, fixed_pixels)
    return _result(candidate) if candidate is not None else None


def review_kick_estimate(
    path: str, timeline: VideoTimeline, scans: list[list[FrameObservation]],
) -> EstimatedKickResponse | None:
    edge = max(timeline.metadata.width, timeline.metadata.height)
    initial = _best_candidate(scans, edge, None)
    seed = (initial.frame.time, initial.origin) if initial else _departure_seed(scans)
    if seed is None:
        return None
    when, origin = seed
    region = InferenceRegion(origin, max(0, when - 0.50), min(timeline.metadata.durationSeconds, when + 0.50),
                             width_fraction=0.36, ball_threshold=0.16, native_frame_rate=True)
    try:
        observations = observe_video(path, timeline, region)
    except ShotVisionError:
        observations = []
    refined = _best_candidate([observations], edge, None)
    if refined is not None and abs(refined.frame.time - when) <= 0.18:
        if initial and (refined.foot != initial.foot or abs(refined.frame.time - initial.frame.time) > 0.12):
            return None
        return _result(refined)
    return _result(initial) if initial is not None else None


def _best_candidate(
    scans: list[list[FrameObservation]], image_edge_pixels: int, fixed_pixels: float | None,
) -> Candidate | None:
    candidates = [candidate for frames in scans for candidate in _scan(frames, image_edge_pixels, fixed_pixels)]
    if not candidates:
        return None
    best = min(candidates, key=lambda item: item.cost)
    if any(item.cost <= best.cost + 0.20 and (
        abs(item.frame.time - best.frame.time) > 0.13 or item.foot != best.foot
        or dist(item.origin, best.origin) > max(0.025, 2 * best.diameter)
    ) for item in candidates):
        return None
    return best


def _result(candidate: Candidate) -> EstimatedKickResponse:
    return EstimatedKickResponse(
        contactTimeSeconds=round(candidate.frame.time, 3),
        contactFrameIndex=candidate.frame.index,
        firstDepartureSeconds=round(candidate.first_departure, 3),
        kickingFoot=candidate.foot,
    )


def _departure_seed(scans: list[list[FrameObservation]]) -> tuple[float, Point] | None:
    proposals = []
    for frames in scans:
        clean = [replace(frame, balls=tuple(ball for ball in frame.balls
                                           if not ball.motion_only and not ball.blurred)) for frame in frames]
        for track in flight_tracks(clean, short_motion=True):
            if track.start < 0.045 or dist(track.ball.center, track.observations[-1][1].center) < 3 * track.ball.radius:
                continue
            center = _project(track.ball.center, track.velocity, -0.065)
            width, height = frames[0].image_size
            if 0 <= center[0] <= width and 0 <= center[1] <= height:
                proposals.append((track.cost, max(0, track.start - 0.065), center))
    best = min(proposals, default=None)
    return (best[1], best[2]) if best else None


def _scan(frames: list[FrameObservation], edge: int, fixed_pixels: float | None):
    frames = [replace(frame, balls=tuple(ball for ball in frame.balls
                                        if not ball.motion_only and not ball.blurred and ball.radius > 0)) for frame in frames]
    times = [frame.time for frame in frames]
    poses = [_poses(frame) for frame in frames]
    for track in flight_tracks(frames, short_motion=True):
        last_time, last = track.observations[-1]
        radius = track.ball.radius
        threshold = fixed_pixels / edge if fixed_pixels is not None else 2.25 * 2 * radius
        direction = _scale(track.velocity, 1 / dist((0, 0), track.velocity))
        for index in range(bisect_left(times, track.start - 0.14), bisect_right(times, track.start - 0.018)):
            frame = frames[index]
            origin = _project(track.ball.center, track.velocity, frame.time - track.start)
            ball = min((ball for ball in frame.balls if 0.55 <= ball.radius / radius <= 1.65
                        and dist(origin, ball.center) <= max(radius, 0.004)),
                       key=lambda ball: dist(origin, ball.center), default=None)
            if ball is not None:
                origin = ball.center
                before = frames[bisect_left(times, frame.time - 0.20):index]
                incoming = _approach_velocity(before, frame.time, ball)
                if incoming is not None and dist(_project(origin, incoming, last_time - frame.time), last.center) < 1.25 * radius:
                    continue
                if _already_departing(before, frame, origin, track):
                    continue
            elif track.start - frame.time > 0.105:
                continue
            if dist(origin, last.center) < threshold:
                continue
            for pose in poses[index]:
                for side in FEET:
                    point = pose.foot(side)
                    if point is None or dist(origin, point) > radius + min(0.11 * pose.torso, radius):
                        continue
                    if ball is None and any(0.55 <= item.radius / radius <= 1.65
                                            and dist(point, item.center) <= max(4 * radius, 0.40 * pose.torso)
                                            for item in frame.balls):
                        continue
                    if not _moves_away(times, poses, pose, side, frame.time, track, direction):
                        continue
                    cost = dist(origin, point) / (radius + 0.10 * pose.torso) + track.cost * 0.25
                    cost += (0.45 if ball is None else 0) + 2.5 * (track.start - frame.time)
                    yield Candidate(cost, frame, track.start, side, origin, 2 * radius)


def _already_departing(before: list[FrameObservation], frame: FrameObservation, origin: Point, track: FlightTrack) -> bool:
    for previous in reversed(before):
        gap = frame.time - previous.time
        if gap > 0.075:
            break
        expected = _project(origin, track.velocity, -gap)
        if any(0.55 <= ball.radius / track.ball.radius <= 1.65
               and dist(ball.center, expected) <= min(0.75 * track.ball.radius, 0.35 * dist(origin, expected))
               for ball in previous.balls):
            return True
    return False


def _poses(frame: FrameObservation) -> list[Pose]:
    result = []
    for joints in frame.alternate_poses or (frame.joints,):
        player = replace(frame, joints=joints)
        hip = _joint_center(player, 23, 24)
        shoulder = _joint_center(player, 11, 12)
        if hip is not None and shoulder is not None and (torso := dist(hip, shoulder)) >= 0.027:
            result.append(Pose(hip, torso, player))
    return result


def _matching_pose(poses: list[Pose], reference: Pose) -> Pose | None:
    matches = [pose for pose in poses if dist(pose.hip, reference.hip) <= max(0.022, 0.45 * reference.torso)
               and 0.70 <= pose.torso / reference.torso <= 1.45]
    return matches[0] if len(matches) == 1 else None


def _moves_away(times, poses, reference: Pose, side: Foot, when: float, track: FlightTrack, direction: Point) -> bool:
    last_time, last = track.observations[-1]
    end_index = bisect_left(times, last_time)
    final_pose = _matching_pose(poses[end_index], reference)
    final_foot = final_pose.foot(side) if final_pose else None
    if final_foot is None or dist(final_foot, last.center) < 2.5 * track.ball.radius:
        return False
    after_offset = _offset(final_foot, final_pose.hip)
    start = bisect_left(times, when - 0.12)
    end = bisect_right(times, when - 0.025)
    for index in range(start, end):
        earlier = _matching_pose(poses[index], reference)
        prior_foot = earlier.foot(side) if earlier else None
        if prior_foot is not None:
            relative_swing = _offset(after_offset, _offset(prior_foot, earlier.hip))
            if _dot(relative_swing, direction) >= max(0.45 * track.ball.radius, 0.06 * reference.torso):
                return True
    return False
