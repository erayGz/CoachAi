from bisect import bisect_left, bisect_right
from dataclasses import replace
from math import dist

from .models import PassingResult, PassingTarget
from .pass_detection import PassEvidence, TargetZone, UnverifiedPassError, find_single_pass
from .shot_recovery import _foot_regions, _outbound_ball_nearby, _pose_samples
from .shot_vision import FrameObservation, InferenceRegion, observe_video, scout_small_balls
from .video_processing import VideoTimeline


def recover_pass(
    video_path: str, timeline: VideoTimeline, original: list[FrameObservation], original_error: UnverifiedPassError,
    *, target: PassingTarget | None = None,
) -> PassingResult:
    if original_error.evidence == PassEvidence.AMBIGUOUS_CONTACT:
        raise original_error

    evidence = original_error.evidence
    recovered = []
    for region, when in _pass_foot_regions(original):
        region = replace(region, start=max(0, when - 0.30), end=when + 0.27,
                         width_fraction=0.32, ball_threshold=0.13)
        try:
            local = observe_video(video_path, timeline, region)
            recovered.append(find_single_pass(
                _with_local_evidence(original, local), recover_flight=True, target=target_zone(timeline, target),
                contact_window=(when - 0.22, when + 0.22),
            ))
        except UnverifiedPassError as error:
            evidence = max(evidence, error.evidence)
    if recovered or evidence == PassEvidence.AMBIGUOUS_CONTACT:
        return _choose_recovery(recovered, evidence)
    if evidence == PassEvidence.CONTROL_TOUCH:
        raise UnverifiedPassError(evidence)

    for region in _pass_regions(scout_small_balls(video_path, timeline)):
        try:
            frames = observe_video(video_path, timeline, region)
            recovered.append(find_single_pass(
                frames, recover_flight=True, use_frame_edges=False, target=target_zone(timeline, target, region),
            ))
        except UnverifiedPassError as error:
            if error.evidence == PassEvidence.AMBIGUOUS_CONTACT:
                raise
            evidence = max(evidence, error.evidence)
    return _choose_recovery(recovered, evidence)


def _choose_recovery(results: list[PassingResult], evidence: PassEvidence) -> PassingResult:
    if not results or evidence == PassEvidence.AMBIGUOUS_CONTACT:
        raise UnverifiedPassError(evidence)
    best = max(results, key=lambda item: item.trackedBallSamples)
    if any(abs(item.contactTimeSeconds - best.contactTimeSeconds) > 0.14 or item.kickingFoot != best.kickingFoot
           for item in results):
        raise UnverifiedPassError(PassEvidence.AMBIGUOUS_CONTACT)
    return best


def _pass_foot_regions(frames: list[FrameObservation]) -> list[tuple[InferenceRegion, float]]:
    # A gentle pass can have a smaller swing than the shot region finder expects.
    times = [frame.time for frame in frames]
    poses = [_pose_samples(frame) for frame in frames]
    hints = []
    for index, when in enumerate(times):
        if times[-1] - when < 0.07:
            break
        previous = bisect_right(times, when - 0.065, 0, index) - 1
        if previous < 0 or when - times[previous] > 0.13:
            continue
        samples = frames[bisect_left(times, when - 0.07):bisect_right(times, when + 0.07)]
        following = frames[bisect_left(times, when + 0.025):bisect_right(times, when + 0.27)]
        balls = [ball for sample in samples for ball in sample.balls if not ball.blurred and not ball.motion_only]
        if not balls:
            continue
        for hip, torso, feet in poses[index]:
            matches = [pose for pose in poses[previous]
                       if dist(hip, pose[0]) <= max(0.035, 0.60 * torso) and 0.65 <= pose[1] / torso <= 1.55]
            if len(matches) != 1:
                continue
            old_hip, _, old_feet = matches[0]
            for foot, old in zip(feet, old_feet):
                if foot is None or old is None:
                    continue
                swing = dist((foot[0] - hip[0], foot[1] - hip[1]), (old[0] - old_hip[0], old[1] - old_hip[1])) / torso
                if swing < 0.07:
                    continue
                ball = min(balls, key=lambda ball: dist(foot, ball.center))
                gap = dist(foot, ball.center)
                if gap <= ball.radius + 0.38 * torso:
                    closing = (dist(old, ball.center) - gap) / torso
                    outward = _outbound_ball_nearby(following, foot)
                    hints.append((not outward, gap / torso - 0.50 * swing - max(0, closing), when, foot))

    candidates = [(InferenceRegion(foot, when, when), when) for _, _, when, foot in sorted(hints)]
    candidates.extend(_foot_regions(frames))
    selected = []
    for region, when in candidates:
        if any(abs(when - other_time) <= 0.28 and dist(region.center, other.center) <= 0.10
               for other, other_time in selected):
            continue
        selected.append((region, when))
        if len(selected) == 2:
            break
    return selected


def _with_local_evidence(
    original: list[FrameObservation], local: list[FrameObservation],
) -> list[FrameObservation]:
    # Local detections are restored to the original coordinate space by observe_video.
    by_index = {frame.index: frame for frame in local}
    merged = []
    for frame in original:
        refined = by_index.get(frame.index)
        if refined is None:
            merged.append(frame)
            continue
        balls = tuple(
            ball for ball in frame.balls
            if not any(dist(ball.center, close.center) <= max(ball.radius, close.radius) for close in refined.balls)
        )
        pose = refined if refined.joints or refined.alternate_poses else frame
        merged.append(replace(pose, balls=refined.balls + balls))
    return merged


def target_zone(
    timeline: VideoTimeline, target: PassingTarget | None, region: InferenceRegion | None = None,
) -> TargetZone | None:
    if target is None:
        return None
    width, height = timeline.metadata.width, timeline.metadata.height
    x, y = target.x * width, target.y * height
    left, top, right, bottom = region.bounds(width, height) if region else (0, 0, width, height)
    if not (left <= x <= right and top <= y <= bottom):
        return None
    edge = max(right - left, bottom - top)
    return TargetZone(((x - left) / edge, (y - top) / edge), 0.04 * max(width, height) / edge, target.timeSeconds)


def _pass_regions(frames: list[FrameObservation]) -> tuple[InferenceRegion, ...]:
    # Rank regions with several nearby observations of a similarly sized ball.
    # Give more weight to motion so a ball sitting off to the side is less likely to drive the retry.
    times = [frame.time for frame in frames]
    best = None
    for frame in frames:
        window = frames[bisect_left(times, frame.time - 0.72):bisect_right(times, frame.time + 0.72)]
        for ball in frame.balls:
            if ball.blurred:
                continue
            support = []
            for sample in window:
                nearby = [
                    candidate for candidate in sample.balls
                    if not candidate.blurred and 0.50 <= candidate.radius / ball.radius <= 2.1
                    and dist(candidate.center, ball.center) <= 0.115
                ]
                if nearby:
                    support.append(max(nearby, key=lambda candidate: candidate.confidence))
            if len(support) < 3:
                continue
            travel = max(dist(candidate.center, ball.center) for candidate in support)
            score = sum(candidate.confidence for candidate in support) * min(1.0, travel / 0.045)
            if score > 0 and (best is None or score > best[0]):
                best = (score, frame.time, ball.center)

    if best is None:
        return ()
    _, when, (x, y) = best
    start, end = max(0, when - 1.10), when + 1.65
    # Keep the wider context, then give the player nearest the ball more of the frame.
    return (
        InferenceRegion((x, y - 0.03), start, end, width_fraction=0.36, ball_threshold=0.15,
                        keep_crop_coordinates=True),
        InferenceRegion((x, y - 0.035), start, end, width_fraction=0.16, ball_threshold=0.12,
                        keep_crop_coordinates=True),
    )
