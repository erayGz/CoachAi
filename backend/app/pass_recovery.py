from bisect import bisect_left, bisect_right
from dataclasses import replace
from math import dist

from .contact_tracking import (
    FEET, Player, ball_search_regions as _pass_regions, merge_ball_observations, players_in, project, same_player,
    visible_ball,
)
from .kick_assessment import assess_kick, has_airborne_shot_evidence, has_fast_short_release
from .models import EstimatedKickResponse, PassingResult, PassingTarget
from .pass_detection import (
    PassEvidence, ReleaseIssue, TargetZone, UnverifiedPassError, build_pass_from_neighboring_contact, find_single_pass,
)
from .pass_ball_tracking import track_pass_ball
from .pass_foot_tracking import (
    FollowThroughReview, backtrack_follow_through_shoe, foot_patch_supports_turn, join_foot_tracks,
    track_shoe_near_ball,
)
from .pass_occlusion import OcclusionReview, review_backtracked_pass, review_pass_ball_occlusion, review_tracked_pass_contact
from .pass_temporal_contact import backtrack_pass_exit, backtrack_pass_release, verify_pass_contact
from .shot_detection import UnscorableShotError, find_single_contact, measure_shot
from .shot_recovery import _foot_regions, _outbound_ball_nearby, _pose_samples, recover_small_ball
from .shot_tracking import observe_ball_flight
from .shot_vision import (
    Ball, FrameObservation, InferenceRegion, Point, ShotVisionError, observe_pose_backwards, observe_video, scout_small_balls,
)
from .video_processing import VideoTimeline


def review_pass_contact(
    path: str, timeline: VideoTimeline, original: list[FrameObservation],
    seed: PassingResult | EstimatedKickResponse, target: PassingTarget | None,
) -> PassingResult | None:
    if not original or not 0 <= seed.contactFrameIndex < len(timeline.frame_times):
        return None
    when = timeline.frame_times[seed.contactFrameIndex]
    frame = min(original, key=lambda sample: abs(sample.time - when))
    if abs(frame.time - when) > 0.065:
        return None
    departure = seed.firstDepartureSeconds if isinstance(seed, EstimatedKickResponse) else seed.departureTimeSeconds
    toe_index = FEET[seed.kickingFoot][2]
    feet = [toe for player in players_in(frame) if (toe := player.pose.joint(toe_index)) is not None]
    nearby = [ball.center for sample in original if 0 <= when - sample.time <= 0.13
              for ball in sample.balls if visible_ball(ball)]
    anchor = min(((dist(ball, foot), ball) for ball in nearby for foot in feet), default=None)
    if anchor is None or anchor[0] > 0.08:
        return None
    window = (when - 0.045, when + 0.045)
    marked = target_zone(timeline, target)
    for width in (0.36, 0.45):
        region = InferenceRegion(anchor[1], max(0.0, when - 0.24), when + 0.28,
                                 width_fraction=width, ball_threshold=0.14, native_frame_rate=True)
        try:
            local = observe_video(path, timeline, region)
        except ShotVisionError:
            continue
        if not local:
            continue
        # Fill skipped timestamps from the native-rate scan and keep the full-view player track.
        by_index = {sample.index: sample for sample in local}
        by_index.update((sample.index, sample) for sample in original)
        frames = [by_index[index] for index in sorted(by_index)]
        native = _with_local_evidence(frames, local)
        try:
            recovered = find_single_pass(native, recover_flight=True, use_frame_edges=False,
                                         target=marked, contact_window=window)
        except UnverifiedPassError as error:
            if error.evidence in (PassEvidence.AMBIGUOUS_CONTACT, PassEvidence.CONTROL_TOUCH):
                return None
        else:
            if recovered.contactVerified and recovered.kickingFoot == seed.kickingFoot:
                return recovered

        merged = merge_ball_observations(frames, local)
        verified = verify_pass_contact(merged, seed.contactFrameIndex, seed.kickingFoot, departure)
        if verified is not None:
            contact, passer = verified
            result = build_pass_from_neighboring_contact(merged, contact, passer, marked)
            if result is not None:
                return result
    return None


def review_final_pass_contact(
    path: str, timeline: VideoTimeline, original: list[FrameObservation], seed: PassingResult, target: PassingTarget | None,
) -> PassingResult:
    if seed.contactEvidence == "neighboring_frames" or (
        seed.actionAssessment or assess_kick(seed.ballFlight, seed.passingMechanics)
    ) != "ground_pass_like":
        return seed
    if seed.contactVerified and seed.departureTimeSeconds - seed.contactTimeSeconds <= 0.095:
        return seed

    estimate = seed.model_copy(update={
        "contactVerified": False, "passingMechanics": None, "releaseContactReviewed": True,
    })
    if seed.passerReference is None or len(seed.departureTrace) < 2:
        return _unconfirmed_release(estimate, seed.contactVerified)

    seeds = [(when, Ball(center, radius)) for when, center, radius in seed.departureTrace]
    window = InferenceRegion(
        seeds[0][1].center, max(0, seed.contactTimeSeconds - 0.09), seed.departureTimeSeconds + 0.31,
        width_fraction=0.36, ball_threshold=0.16, native_frame_rate=True,
    )
    try:
        local = observe_video(path, timeline, window)
    except ShotVisionError:
        return _unconfirmed_release(estimate, seed.contactVerified)
    if not local:
        return _unconfirmed_release(estimate, seed.contactVerified)

    by_index = {frame.index: frame for frame in local}
    by_index.update((frame.index, frame) for frame in original)
    frames = merge_ball_observations([by_index[index] for index in sorted(by_index)], local)
    hip, torso = seed.passerReference
    contact = backtrack_pass_release(frames, seeds, Player(frames[0], hip, torso), seed.kickingFoot)
    valid_contact = contact is not None and contact.contact.frame.index >= seed.contactFrameIndex
    if valid_contact and contact.contact.foot_verified:
        verified = build_pass_from_neighboring_contact(frames, contact.contact, contact.player, target_zone(timeline, target))
        if verified is not None:
            return verified

    contact_window = (seed.contactTimeSeconds - 0.05, seed.departureTimeSeconds + 0.025)
    hidden = review_pass_ball_occlusion(frames, contact_window)
    if hidden is not None:
        checked, hidden = _review_occluded_pass_pose(path, timeline, frames, contact_window, hidden, hip)
        if hidden.contact is not None:
            verified = build_pass_from_neighboring_contact(checked, *hidden.contact, target_zone(timeline, target))
            if verified is not None:
                return verified.model_copy(update={"ballOcclusionBridged": True})
        estimate = estimate.model_copy(update={
            "ballOcclusionBridged": True,
            "occludedSwingFoot": hidden.swing_foot,
            "occludedTrackedBallSamples": len(hidden.tracked_frames),
        })
        if hidden.estimated_window is not None and (valid_contact or not seed.contactVerified):
            first, last = hidden.estimated_window
            if last.index < estimate.departureFrameIndex:
                return estimate.model_copy(update={
                    "contactTimeSeconds": round(first.time, 3), "contactFrameIndex": first.index,
                    "kickingFoot": hidden.swing_foot or estimate.kickingFoot,
                    "occludedContactWindowSeconds": (first.time, last.time),
                })
    if not valid_contact:
        return _unconfirmed_release(estimate, seed.contactVerified)

    last_touch = contact.contact
    departure = last_touch.outgoing_ball[0][0]
    return estimate.model_copy(update={
        "contactTimeSeconds": round(last_touch.time, 3), "contactFrameIndex": last_touch.frame.index,
        "departureTimeSeconds": round(departure, 3),
        "departureFrameIndex": next(frame.index for frame in frames if frame.time == departure),
    })


def _unconfirmed_release(estimate: PassingResult, previously_verified: bool) -> PassingResult:
    if previously_verified:
        raise UnverifiedPassError(PassEvidence.NO_RELEASE, ReleaseIssue.FOOT_CONTACT)
    return estimate


def recover_pass(
    video_path: str, timeline: VideoTimeline, original: list[FrameObservation], original_error: UnverifiedPassError,
    *, target: PassingTarget | None = None, scans: list[list[FrameObservation]] | None = None,
    scout_observations: list[FrameObservation] | None = None,
) -> PassingResult:
    if original_error.evidence == PassEvidence.AMBIGUOUS_CONTACT:
        raise original_error

    if original_error.evidence == PassEvidence.NO_RELEASE:
        try:
            gentle = find_single_pass(original, target=target_zone(timeline, target), gentle_only=True)
        except UnverifiedPassError as error:
            if error.evidence == PassEvidence.AMBIGUOUS_CONTACT:
                raise
        else:
            if not _has_full_frame_shot(original):
                return gentle

    failure = original_error
    recovered = []
    for region, when in _pass_foot_regions(original):
        region = replace(region, start=max(0, when - 0.30), end=when + 0.27,
                         width_fraction=0.32, ball_threshold=0.13)
        try:
            local = observe_video(video_path, timeline, region)
            merged = _with_local_evidence(original, local)
            if scans is not None:
                scans.append(merged)
            recovered.append(find_single_pass(
                merged, recover_flight=True, target=target_zone(timeline, target),
                contact_window=(when - 0.22, when + 0.22),
            ))
        except UnverifiedPassError as error:
            failure = max(failure, error, key=lambda problem: problem.priority)
    if recovered or failure.evidence == PassEvidence.AMBIGUOUS_CONTACT:
        return _choose_recovery(recovered, failure)
    if failure.evidence == PassEvidence.CONTROL_TOUCH:
        raise failure

    scout = scout_small_balls(video_path, timeline)
    if scout_observations is not None:
        scout_observations.extend(scout)
    for region in _pass_regions(scout):
        try:
            frames = observe_video(video_path, timeline, region)
            if scans is not None:
                scans.append(frames)
            candidate = find_single_pass(
                frames, recover_flight=True, use_frame_edges=False, target=target_zone(timeline, target, region),
            )
            recovered.append(_restore_pass_trace(candidate, timeline, region))
        except UnverifiedPassError as error:
            if error.evidence == PassEvidence.AMBIGUOUS_CONTACT:
                raise
            failure = max(failure, error, key=lambda problem: problem.priority)
    if recovered or failure.evidence > PassEvidence.NO_RELEASE:
        return _choose_recovery(recovered, failure)
    if _has_full_frame_shot(original):
        raise failure

    try:
        small_ball = recover_small_ball(video_path, timeline, original, scout=scout)
    except UnscorableShotError as error:
        raise UnverifiedPassError(PassEvidence.AMBIGUOUS_CONTACT) from error
    if small_ball is None:
        raise failure
    frames, contact, _measurements = small_ball.result
    if not contact.foot_verified:
        raise failure

    # A second contact check narrows the retry. Pass rules still verify its release.
    try:
        candidate = find_single_pass(
            frames, recover_flight=True, use_frame_edges=False, target=target_zone(timeline, target, small_ball.region),
            contact_window=(contact.time - 0.085, contact.time + 0.085),
        )
    except UnverifiedPassError as error:
        raise max(failure, error, key=lambda problem: problem.priority) from None
    if candidate.kickingFoot != contact.foot:
        raise failure
    candidate = _restore_pass_trace(candidate, timeline, small_ball.region)
    if candidate.departureFrameIndex > candidate.contactFrameIndex:
        return candidate

    # A contact selected a frame later still needs a real ball observation after it.
    departure_times = {when for when, ball in contact.outgoing_ball if not ball.blurred and not ball.motion_only}
    departure = next((frame for frame in frames
                      if frame.index > candidate.contactFrameIndex and frame.time in departure_times), None)
    if departure is None:
        raise failure
    return candidate.model_copy(update={
        "departureFrameIndex": departure.index, "departureTimeSeconds": round(departure.time, 3),
    })


def recover_occluded_pass(
    path: str, timeline: VideoTimeline, original: list[FrameObservation], scout: list[FrameObservation],
    target: PassingTarget | None,
) -> PassingResult | None:
    # Scout the earlier part of the track. A partially hidden ball can have a smaller scout box.
    anchor = None
    for i, frame in enumerate(scout):
        plausible = [(ball, following) for ball in frame.balls if visible_ball(ball) and ball.confidence >= 0.28
                     for sample in scout[i + 1:] if 0.06 <= sample.time - frame.time <= 0.26
                     for following in sample.balls if visible_ball(following) and following.confidence >= 0.18
                     and 0.55 * ball.radius <= following.radius <= 2.20 * ball.radius
                     and ball.radius < dist(ball.center, following.center) <= 1.7 * (sample.time - frame.time)]
        if plausible:
            first, following = plausible[0]
            anchor = (frame, first, following)
            break
    if anchor is None:
        return None

    frame, first, following = anchor
    center = tuple((start + end) / 2 for start, end in zip(first.center, following.center))
    frames = original
    for point, width in ((first.center, 0.34), (center, 0.52)):
        region = InferenceRegion(point, max(0, frame.time - 0.20), frame.time + 0.46,
                                 width_fraction=width, ball_threshold=0.16, native_frame_rate=True)
        try:
            local = observe_video(path, timeline, region)
        except ShotVisionError:
            continue
        by_index = {sample.index: sample for sample in local}
        by_index.update((sample.index, sample) for sample in frames if sample.index not in by_index
                        or sample.person_count >= by_index[sample.index].person_count)
        selected = [by_index[index] for index in sorted(by_index)]
        frames = merge_ball_observations(merge_ball_observations(selected, frames), local)

    contact_window = (frame.time - 0.045, frame.time + 0.145)
    reviewed = review_pass_ball_occlusion(frames, contact_window)
    if reviewed is None:
        return None
    checked, reviewed = _review_occluded_pass_pose(path, timeline, frames, contact_window, reviewed)
    if reviewed.contact is not None:
        verified = build_pass_from_neighboring_contact(checked, *reviewed.contact, target_zone(timeline, target))
        if verified is not None:
            return verified.model_copy(update={"ballOcclusionBridged": True})
    issue = ReleaseIssue.BACKTRACKED_CONTACT if reviewed.backtracked_frames else ReleaseIssue.OCCLUDED_CONTACT
    if reviewed.foot_patch_matches:
        issue = (ReleaseIssue.BACKTRACKED_SHOE_TURN if reviewed.foot_patch_turn_aligned
                 else ReleaseIssue.BACKTRACKED_SHOE_GAP)
    if reviewed.follow_through_matches and not reviewed.foot_tracks_joined:
        issue = ReleaseIssue.BACKTRACKED_SHOE_UNJOINED
    if reviewed.shoe_ranking and not reviewed.foot_patch_turn_aligned:
        issue = ReleaseIssue.BACKTRACKED_SHOE_RANKED
    raise UnverifiedPassError(PassEvidence.NO_RELEASE, issue)


def _review_occluded_pass_pose(
    path: str, timeline: VideoTimeline, frames: list[FrameObservation], contact_window: tuple[float, float],
    review: OcclusionReview, hip: Point | None = None,
) -> tuple[list[FrameObservation], OcclusionReview]:
    if review.contact is not None:
        return frames, review
    when = review.crossover
    before, ball = review.before
    center = project(ball.center, review.arrival, when - before.time)
    # Look up and behind the outgoing ball so a crop contains the torso as well as both feet.
    if hip is not None and dist(hip, center) <= 0.23:
        point = ((center[0] + hip[0]) / 2, hip[1] - 0.025)
        width = max(0.26, min(0.44, 2.5 * dist(hip, center)))
    else:
        dx = review.departure[0] / max(0.10, dist(review.departure, (0.0, 0.0)))
        point = (center[0] - 0.13 * dx, center[1] - 0.10)
        width = 0.45
    region = InferenceRegion(point, max(0.0, when - 0.16), review.after[0].time + 0.10,
                             width_fraction=width, native_frame_rate=True)
    try:
        local = observe_video(path, timeline, region)
    except ShotVisionError:
        return frames, review
    if not local:
        return frames, review

    # Use one view for the close-range pose track, while keeping the existing ball observations.
    by_index = {frame.index: replace(frame, balls=()) for frame in local}
    by_index.update((frame.index, frame) for frame in frames if frame.index not in by_index)
    focused = merge_ball_observations([by_index[index] for index in sorted(by_index)], frames)
    checked = review_pass_ball_occlusion(focused, contact_window)
    if checked is None or (review.swing_foot is not None and checked.swing_foot not in (review.swing_foot, None)):
        return frames, replace(review, swing_foot=None)
    if checked.contact is None and checked.swing_foot is not None:
        first, first_ball = checked.before
        tracked = track_pass_ball(path, timeline, first.index, first_ball, checked.after[0].index)
        checked = review_tracked_pass_contact(focused, checked, tracked, contact_window)
    if checked.contact is None and checked.swing_foot is None:
        last, last_ball = checked.after
        backtrace = backtrack_pass_exit(focused, last, last_ball, checked.departure, contact_window)
        if len(backtrace) >= 2:
            # Start after the follow-through begins, with extra room for a partly cropped torso.
            reverse_region = replace(region, center=(point[0], point[1] - 0.06 * width),
                                     width_fraction=min(0.55, width + 0.06), end=last.time + 0.18)
            try:
                reverse = observe_pose_backwards(path, timeline, reverse_region)
            except ShotVisionError:
                reverse = []
            if reverse:
                by_index = {frame.index: frame for frame in focused}
                by_index.update((frame.index, replace(frame, balls=by_index[frame.index].balls))
                                for frame in reverse if frame.index in by_index)
                backwards = [by_index[index] for index in sorted(by_index)]
                # The ball trace comes from detector observations, with poses taken from the reverse scan.
                samples = [(by_index[frame.index], ball) for frame, ball in backtrace]
                checked = review_backtracked_pass(backwards, checked, samples, contact_window)
                if checked.contact is not None:
                    focused = backwards
            if checked.contact is None:
                patches = track_shoe_near_ball(path, [(last, last_ball), *backtrace], checked.departure)
                anchor = next((frame for frame in reverse if frame.index == last.index), None)
                follow_through = FollowThroughReview()
                if anchor is not None and patches:
                    early_ball = next((ball for frame, ball in backtrace if frame.index == patches[-1].after_index), None)
                    follow_through = backtrack_follow_through_shoe(path, timeline, anchor, last_ball, patches[-1], early_ball)
                late = follow_through.matches
                joined = join_foot_tracks(patches, late, last_ball.radius)
                checked = replace(
                    checked, foot_patch_matches=patches, follow_through_matches=late, foot_tracks_joined=bool(joined),
                    shoe_ranking=follow_through.ranked_shoes,
                    ranked_shoe_turn_aligned=bool(follow_through.ranked_shoes) and foot_patch_supports_turn(
                        late, checked.arrival, checked.departure, checked.crossover, last_ball.radius,
                    ),
                    foot_patch_turn_aligned=foot_patch_supports_turn(
                        joined or patches, checked.arrival, checked.departure, checked.crossover, last_ball.radius,
                    ),
                )
    if checked.contact is not None:
        contact, passer = checked.contact
        # The crop can exclude a second player who was close enough to touch the ball.
        competing = any(other.near_feet(contact.ball) and same_player([other], passer) is None
                        for frame in frames if frame.index == contact.frame.index for other in players_in(frame))
        if competing:
            return frames, replace(review, contact=None, swing_foot=None)
    if (checked.contact is not None or checked.swing_foot is not None
            or checked.backtracked_frames or checked.foot_patch_matches):
        return focused, checked
    return frames, review


def _restore_pass_trace(result: PassingResult, timeline: VideoTimeline, region: InferenceRegion) -> PassingResult:
    if not region.keep_crop_coordinates:
        return result
    width, height = timeline.metadata.width, timeline.metadata.height
    left, top, right, bottom = region.bounds(width, height)
    edge = max(width, height)
    crop_scale = max(right - left, bottom - top) / edge

    def restore(point: Point) -> Point:
        return (left / edge + crop_scale * point[0], top / edge + crop_scale * point[1])

    reference = result.passerReference
    return result.model_copy(update={
        "departureTrace": tuple((when, restore(center), radius * crop_scale)
                                for when, center, radius in result.departureTrace),
        "passerReference": (restore(reference[0]), reference[1] * crop_scale) if reference is not None else None,
    })


def _has_full_frame_shot(frames: list[FrameObservation]) -> bool:
    # A tight crop can hide the trajectory that ruled out a pass in the original view.
    try:
        contact = find_single_contact(frames)
        mechanics = measure_shot(frames, contact) if contact.foot_verified else None
    except UnscorableShotError:
        return False
    if mechanics is None:
        return False
    flight = observe_ball_flight(frames, contact)
    if flight is None:
        return has_fast_short_release(contact, mechanics, frames=frames)
    return (assess_kick(flight, mechanics) == "shot_like"
            or has_airborne_shot_evidence(frames, contact, flight, mechanics))


def _choose_recovery(results: list[PassingResult], failure: UnverifiedPassError) -> PassingResult:
    if not results or failure.evidence == PassEvidence.AMBIGUOUS_CONTACT:
        raise failure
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
