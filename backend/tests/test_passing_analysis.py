import asyncio
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.main import analyze_passing
from app.contact_tracking import Player, players_in
from app.models import PassingTargetArrival, ShotBallFlight, VideoMetadata
from app.pass_ball_tracking import match_image_patch
from app.pass_detection import (
    PassEvidence, ReleaseIssue, UnverifiedPassError, _connected_departure, _is_settling_touch, find_single_pass,
)
from app.pass_feedback import build_passing_feedback
from app.pass_occlusion import (
    _foot_follows_ball_change, _supported_velocity_change, review_pass_ball_occlusion, review_tracked_pass_contact,
    OcclusionReview, review_backtracked_pass, separate_pass_feet,
)
from app.pass_follow_up import summarize_pass_follow_up
from app.pass_foot_tracking import FootPatchMatch, foot_patch_supports_turn, join_foot_tracks
from app.pass_recovery import _pass_regions, _restore_pass_trace
from app.pass_temporal_contact import backtrack_pass_exit, backtrack_pass_release, verify_pass_contact
from app.pass_shoe_ranking import rank_shoe_candidates
from app.shot_detection import Flight, ShotContact
from app.shot_recovery import SmallBallRecovery
from app.shot_vision import Ball, FrameObservation, InferenceRegion
from app.video_processing import VideoTimeline


def pass_frames(*, receiver=True, receiver_visible_from=0, control=True, moving_control=False):
    def pose(hip, right_toe):
        points = [None] * 33
        points[11] = points[12] = (hip, 0.21)
        points[23] = points[24] = (hip, 0.34)
        points[27] = points[31] = (hip - 0.025, 0.55)
        points[28] = points[32] = (right_toe, 0.55)
        return tuple(points)

    frames = []
    for index in range(55):
        offset = index - 20
        kicker = pose(0.32, 0.318 if offset < 0 else 0.377 + min(offset, 6) * 0.002)
        partner = pose(0.65, 0.66)
        progress = min(max(0, offset), 13) if control else max(0, offset)
        touch_travel = 0.006 * min(6, max(0, offset - 13)) if moving_control else 0
        ball = Ball((0.38 + 0.018 * progress + touch_travel, 0.55), 0.010)
        # Alternate pose order to ensure roles are associated by position, never by index.
        poses = (kicker, partner) if index % 2 else (partner, kicker)
        receiver_visible = receiver and index >= receiver_visible_from
        frames.append(FrameObservation(index, index / 30, () if receiver_visible else kicker, (ball,),
                                       person_count=2 if receiver_visible else 1,
                                       alternate_poses=poses if receiver_visible else ()))
    return frames


class PassingAnalysisTests(unittest.TestCase):
    def test_pass_trace_uses_full_frame_coordinates_after_cropped_inference(self):
        seed = find_single_pass(pass_frames(receiver=False)).model_copy(update={
            "departureTrace": ((0.8, (0.50, 0.30), 0.02),),
            "passerReference": ((0.40, 0.20), 0.1),
        })
        timeline = VideoTimeline(VideoMetadata(durationSeconds=2, fps=30, width=1000, height=600,
                                               frameCount=60, sampledFrameCount=0), ())
        region = InferenceRegion((0.6, 0.3), 0, 1, width_fraction=0.4, keep_crop_coordinates=True)
        result = _restore_pass_trace(seed, timeline, region)

        _, (x, y), radius = result.departureTrace[0]
        self.assertAlmostEqual(x, 0.6)
        self.assertAlmostEqual(y, 0.222)
        self.assertAlmostEqual(radius, 0.008)
        hip, torso = result.passerReference
        self.assertAlmostEqual(hip[0], 0.56)
        self.assertAlmostEqual(hip[1], 0.182)
        self.assertAlmostEqual(torso, 0.04)

    def test_backtracking_from_separation_ignores_the_first_control(self):
        samples = []
        for frame in pass_frames(receiver=False):
            step = max(0, frame.index - 20)
            center = 0.38 + 0.017 * step
            pose = list(frame.joints)
            toe = 0.377 if frame.index < 14 or 19 <= frame.index <= 20 else 0.36 if step else 0.328
            pose[28] = pose[32] = (toe, 0.55)
            samples.append(replace(frame, joints=tuple(pose), balls=(Ball((center, 0.55), 0.015),)))
        player, = players_in(samples[16])
        seeds = [(samples[index].time, samples[index].balls[0]) for index in (21, 22)]
        evidence = backtrack_pass_release(samples, seeds, player, "right")

        self.assertIsNotNone(evidence)
        self.assertEqual(evidence.contact.frame.index, 20)
        self.assertTrue(evidence.contact.foot_verified)

        background = Player(samples[16], (0.50, 0.34), 0.028)
        larger_ball = [(time, replace(ball, radius=0.019)) for time, ball in seeds]
        closer = [replace(frame, balls=(replace(frame.balls[0], radius=0.019),)) for frame in samples]
        evidence = backtrack_pass_release(closer, larger_ball, background, "right")
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence.player.hip, player.hip)
        self.assertEqual(evidence.contact.frame.index, 20)

        hidden = [replace(frame, balls=()) if frame.index in (19, 20) else frame for frame in samples]
        evidence = backtrack_pass_release(hidden, seeds, player, "right")
        self.assertTrue(evidence is None or not evidence.contact.foot_verified)

    def test_neighboring_contact_distinguishes_a_missing_touch_from_a_ball_passing_the_foot(self):
        for touched in (True, False):
            with self.subTest(touched=touched):
                frames = []
                for frame in pass_frames(receiver=False):
                    offset = frame.index - 20
                    x = (0.38 + 0.018 * max(0, offset)) if touched else (0.38 + 0.010 * offset)
                    ball = Ball((x, 0.55), 0.015)
                    frames.append(replace(frame, balls=() if offset in (0, 1) else (ball,)))

                verified = verify_pass_contact(frames, 20, "right", 22 / 30)

                if touched:
                    self.assertIsNotNone(verified)
                    contact, _ = verified
                    self.assertEqual(contact.frame.index, 20)
                    self.assertEqual(contact.foot, "right")
                    self.assertGreaterEqual(len(contact.outgoing_ball), 3)
                else:
                    self.assertIsNone(verified)

    def test_occlusion_links_a_ball_without_assuming_it_hit_the_foot(self):
        for touched, hidden, verified in ((True, (20,), True), (True, (20, 21), True), (False, (20, 21), False)):
            with self.subTest(touched=touched, hidden=hidden):
                samples = [
                    replace(frame, balls=() if frame.index in hidden else (
                        Ball((0.38 + (0.018 * max(0, frame.index - 20) if touched
                                      else 0.010 * (frame.index - 20)), 0.55), 0.015),
                    ))
                    for frame in pass_frames(receiver=False)
                ]
                evidence = review_pass_ball_occlusion(samples, (19.5 / 30, 21.5 / 30))
                self.assertIsNotNone(evidence)
                self.assertEqual((evidence.before[0].index, evidence.after[0].index), (19, hidden[-1] + 1))
                self.assertEqual(evidence.contact is not None, verified)
                if verified:
                    self.assertEqual(evidence.contact[0].frame.index, 20)
                    contact, player = evidence.contact
                    self.assertTrue(_foot_follows_ball_change(samples, contact, player, (1.0, 0.0)))
                    self.assertFalse(_foot_follows_ball_change(samples, contact, player, (-1.0, 0.0)))

    def test_occluded_pass_requires_a_distinct_swing_and_both_feet_in_neighboring_poses(self):
        for support_moves, missing_joint in ((False, False), (True, False), (False, True)):
            with self.subTest(support_moves=support_moves, missing_joint=missing_joint):
                source = []
                for frame in pass_frames(receiver=False):
                    joints = list(frame.joints)
                    if support_moves and frame.index >= 20:
                        joints[27] = joints[31] = (0.350, 0.55)
                    if missing_joint and frame.index >= 20:
                        joints[31] = None
                    ball = Ball((0.38 + 0.018 * max(0, frame.index - 20), 0.55), 0.015)
                    source.append(replace(frame, joints=tuple(joints), balls=() if frame.index == 20 else (ball,)))

                ball = Ball((0.38, 0.55), 0.015)
                swing = separate_pass_feet(source, ball, 20 / 30, (1.0, 0.0))
                evidence = review_pass_ball_occlusion(source, (19.5 / 30, 21.5 / 30))
                self.assertIsNotNone(evidence)
                if support_moves or missing_joint:
                    self.assertIsNone(swing)
                    self.assertIsNone(evidence.contact)
                else:
                    self.assertEqual(swing, "right")
                    self.assertEqual(evidence.swing_foot, "right")
                    self.assertIsNotNone(evidence.contact)

    def test_hidden_pass_alignment_checks_both_ball_paths_and_both_feet(self):
        for mismatch, support_visible in ((False, True), (True, True), (False, False)):
            with self.subTest(mismatch=mismatch, support_visible=support_visible):
                samples = []
                for frame in pass_frames(receiver=False):
                    step = frame.index - 20
                    ball_x = 0.38 + 0.018 * max(0, step)
                    if step > 0 and mismatch:
                        ball_x += 0.018
                    joints = list(frame.joints)
                    if step == 0 and not support_visible:
                        joints[27] = joints[31] = None
                    samples.append(replace(frame, joints=tuple(joints), balls=() if step == 0 else (
                        Ball((ball_x, 0.55), 0.015),
                    )))

                evidence = review_pass_ball_occlusion(samples, (19.5 / 30, 20.5 / 30))
                self.assertIsNotNone(evidence)
                if mismatch or not support_visible:
                    self.assertEqual(evidence.aligned_frames, ())
                    self.assertIsNone(evidence.contact)
                else:
                    self.assertEqual(evidence.aligned_frames, (20,))
                    self.assertEqual(evidence.contact[0].frame.index, 20)

    def test_two_aligned_hidden_frames_still_leave_contact_uncertain(self):
        frames = [replace(frame, balls=() if frame.index in (20, 21) else (
            Ball((0.38 + 0.012 * max(0, frame.index - 20), 0.55), 0.015),
        )) for frame in pass_frames(receiver=False)]

        evidence = review_pass_ball_occlusion(frames, (19.5 / 30, 21.5 / 30))
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence.aligned_frames, (20, 21))
        self.assertIsNone(evidence.contact)

    def test_backtracked_exit_reaches_earlier_ball_observations_without_confirming_a_hidden_foot(self):
        frames = [replace(frame, joints=(), balls=() if frame.index == 20 else (
            Ball((0.38 + 0.012 * (frame.index - 20), 0.55), 0.015),
        )) for frame in pass_frames(receiver=False)]
        anchor, ball = frames[21], frames[21].balls[0]
        window = (17 / 30, 21 / 30)
        path = backtrack_pass_exit(frames, anchor, ball, (0.36, 0), window)
        self.assertEqual([frame.index for frame, _ in path], [19, 18, 17])
        bridge = OcclusionReview((frames[19], frames[19].balls[0]), (anchor, ball), (0.07, 0),
                                 (0.36, 0), 20 / 30)
        result = review_backtracked_pass(frames, bridge, path, window)
        self.assertEqual(result.backtracked_frames, (19, 18, 17))
        self.assertIsNone(result.contact)

        competing = replace(frames[19], balls=(*frames[19].balls, Ball((0.371, 0.55), 0.015)))
        crowded = [competing if frame.index == competing.index else frame for frame in frames]
        self.assertEqual(backtrack_pass_exit(crowded, anchor, ball, (0.36, 0), window), [])

    def test_foot_patch_has_to_continue_into_the_turn_with_consistent_direction(self):
        earlier = FootPatchMatch(10, 11, (0.50, 0.60), (0.52, 0.60), 0.40, 0.44)
        later = FootPatchMatch(11, 12, (0.52, 0.60), (0.54, 0.60), 0.44, 0.48)
        arrival, departure, radius = (0.08, 0.0), (0.48, 0.0), 0.02
        self.assertTrue(foot_patch_supports_turn((earlier, later), arrival, departure, 0.46, radius))
        self.assertFalse(foot_patch_supports_turn((earlier,), arrival, departure, 0.46, radius))
        self.assertFalse(foot_patch_supports_turn((earlier, later), arrival, departure, 0.53, radius))
        switched = replace(later, before=(0.56, 0.60), after=(0.58, 0.60))
        self.assertFalse(foot_patch_supports_turn((earlier, switched), arrival, departure, 0.46, radius))
        opposite = replace(later, after=(0.50, 0.60))
        self.assertFalse(foot_patch_supports_turn((earlier, opposite), arrival, departure, 0.46, radius))

    def test_late_shoe_track_only_joins_when_both_frames_agree_with_the_early_patch(self):
        early = FootPatchMatch(10, 11, (0.50, 0.60), (0.52, 0.60), 0.40, 0.44)
        middle = FootPatchMatch(11, 12, (0.52, 0.60), (0.54, 0.60), 0.44, 0.48)
        last = FootPatchMatch(12, 13, (0.54, 0.60), (0.56, 0.60), 0.48, 0.52)
        self.assertEqual(join_foot_tracks((early,), (early, middle, last), 0.03), (early, middle, last))
        self.assertEqual(join_foot_tracks((early,), (middle, last), 0.03), ())
        wrong_patch = replace(early, before=(0.50, 0.64))
        self.assertEqual(join_foot_tracks((early,), (wrong_patch, middle, last), 0.03), ())

    def test_trained_shoe_ranker_orders_candidates_using_appearance_and_flow(self):
        before = np.zeros((120, 160, 3), dtype=np.uint8)
        after = np.zeros_like(before)
        patch = np.random.default_rng(42).integers(50, 230, (25, 25, 3), dtype=np.uint8)
        before[48:73, 38:63] = patch
        after[48:73, 58:83] = patch
        after[48:73, 105:130] = 100

        ranked = rank_shoe_candidates(
            before, after, (50 / 160, 60 / 160), Ball((0.23, 0.38), 0.10), Ball((0.355, 0.38), 0.10),
            [("right", (117 / 160, 60 / 160)), ("left", (70 / 160, 60 / 160))], (70 / 160, 60 / 160),
        )
        self.assertEqual([item.foot for item in ranked], ["left", "right"])
        self.assertGreater(ranked[0].score, ranked[1].score)

    def test_short_ball_match_rejects_an_equally_good_second_patch(self):
        radius, half = 8, 8
        mask = np.full((2 * half + 1, 2 * half + 1), 255, dtype=np.uint8)
        pattern = np.random.default_rng(42).integers(35, 230, (17, 17, 3), dtype=np.uint8)
        earlier = np.zeros((80, 80, 3), dtype=np.uint8)
        earlier[32:49, 32:49] = pattern
        next_frame = np.zeros_like(earlier)
        next_frame[32:49, 42:59] = pattern

        self.assertEqual(match_image_patch(earlier, next_frame, (40, 40), radius, mask), (50, 40))
        next_frame[32:49, 22:39] = pattern
        self.assertIsNone(match_image_patch(earlier, next_frame, (40, 40), radius, mask))

    def test_short_ball_track_does_not_choose_between_two_nearby_contact_frames(self):
        frames = [replace(frame, balls=() if frame.index in (20, 21) else (
            Ball((0.38 + 0.012 * max(0, frame.index - 20), 0.55), 0.015),
        )) for frame in pass_frames(receiver=False)]
        window = (19.5 / 30, 21.5 / 30)
        evidence = review_pass_ball_occlusion(frames, window)
        self.assertIsNotNone(evidence)

        track = ((20, Ball((0.38, 0.55), 0.015, motion_only=True)),
                 (21, Ball((0.392, 0.55), 0.015, motion_only=True)))
        reviewed = review_tracked_pass_contact(frames, evidence, track, window)

        self.assertEqual(reviewed.tracked_frames, (20, 21))
        self.assertEqual(reviewed.tracked_contact_frames, (20, 21))
        self.assertEqual(tuple(frame.index for frame in reviewed.estimated_window), (20, 21))
        self.assertIsNone(reviewed.contact)
        static = ((20, track[0][1]), (21, track[0][1]))
        uncertain = review_tracked_pass_contact(frames, evidence, static, window)
        self.assertIsNone(uncertain.estimated_window)
        self.assertIsNone(uncertain.contact)

    def test_unconfirmed_swing_informs_feedback_without_awarding_a_score(self):
        result = find_single_pass(pass_frames(receiver=False)).model_copy(update={
            "contactVerified": False, "ballOcclusionBridged": True, "occludedSwingFoot": "right",
            "occludedTrackedBallSamples": 3, "occludedContactWindowSeconds": (0.5, 0.52),
        })
        report = build_passing_feedback(result, target_marked=False, second_player_visible=False)
        self.assertIn("The right foot swung toward the ball while the left foot stayed steadier.", report.aiCoachFeedback)
        self.assertIn("I followed the ball's appearance through 3 more frames.", report.aiCoachFeedback)
        self.assertIn("The estimated contact is at 0.500–0.520 s.", report.aiCoachFeedback)
        self.assertIsNone(report.techniqueScore)
        self.assertIsNone(report.overallScore)

    def test_occluded_contact_needs_a_speed_change_or_turn(self):
        radius = 0.02
        self.assertIsNone(_supported_velocity_change((0.55, 0.02), (0.50, -0.02), radius))
        self.assertIsNotNone(_supported_velocity_change((0.18, 0.0), (0.55, 0.0), radius))
        self.assertIsNotNone(_supported_velocity_change((0.0, 0.55), (0.55, 0.0), radius))

    def test_pass_has_contact_and_control_by_second_player(self):
        result = find_single_pass(pass_frames())
        self.assertEqual(result.outcome, "completed_pass")
        self.assertEqual(result.kickingFoot, "right")
        self.assertAlmostEqual(result.contactTimeSeconds, 20 / 30, delta=0.04)
        self.assertEqual(result.contactFrameIndex, 20)
        self.assertTrue(result.contactVerified)
        self.assertLess(result.contactFrameIndex, result.departureFrameIndex)
        self.assertAlmostEqual(result.receptionTimeSeconds, 33 / 30, delta=0.04)
        self.assertLess(result.departureFrameIndex, result.receptionFrameIndex)
        self.assertGreaterEqual(result.trackedBallSamples, 3)

    def test_ball_leaving_without_reception_is_reported_as_release(self):
        for video in (pass_frames(receiver=False), pass_frames(control=False)):
            result = find_single_pass(video)
            self.assertEqual(result.outcome, "release_verified")
            self.assertLessEqual(result.contactTimeSeconds, result.departureTimeSeconds)
            self.assertNotIn("receptionTimeSeconds", result.model_dump())
            self.assertIsNotNone(result.ballFlight)
            self.assertIsNotNone(result.passingMechanics)

    def test_slow_release_returns_estimate_only_after_both_verified_checks_fail(self):
        frames = [replace(frame, balls=(Ball((0.38 + 0.005 * max(frame.index - 20, 0), 0.55), 0.010),))
                  for frame in pass_frames(receiver=False)]
        timeline = VideoTimeline(VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        for clearance in (PassEvidence.NO_RELEASE, PassEvidence.CONTROL_TOUCH):
            upload = UploadFile(BytesIO(b"fixture"), filename="slow-pass.mp4",
                                headers=Headers({"content-type": "video/mp4"}))
            with self.subTest(clearance=clearance), patch("app.main.extract_video_timeline", return_value=timeline), patch(
                "app.main.observe_video", return_value=frames,
            ), patch("app.main.find_single_pass", side_effect=UnverifiedPassError(PassEvidence.NO_RELEASE)), patch(
                "app.main.recover_pass", side_effect=UnverifiedPassError(clearance),
            ), patch("app.main._estimated_kick", return_value=None), patch("app.kick_review._thumbnails", return_value={}):
                if clearance == PassEvidence.CONTROL_TOUCH:
                    with self.assertRaises(HTTPException) as failure:
                        asyncio.run(analyze_passing(upload))
                    self.assertEqual(failure.exception.status_code, 422)
                else:
                    result = asyncio.run(analyze_passing(upload))
                    self.assertEqual(result.outcome, "contact_estimated")
                    self.assertEqual(result.kickingFoot, "right")
                    self.assertEqual(result.frameReview.verification, "frame_estimate")
                    self.assertGreater(result.frameReview.departure.timeSeconds, result.contactTimeSeconds)
                    self.assertNotIn("techniqueScore", result.model_dump())

    def test_gentle_ground_pass_verifies_contact_before_a_crop_retry(self):
        frames = []
        for frame in pass_frames(receiver=False):
            step = frame.index - 20
            joints = list(frame.joints)
            toe = 0.377 + 0.008 * max(-3, min(step, 2))
            joints[28] = joints[32] = (toe, 0.55)
            frames.append(replace(frame, joints=tuple(joints), balls=(Ball((0.38 + 0.006 * max(step, 0), 0.55), 0.01),)))
        with self.assertRaises(UnverifiedPassError):
            find_single_pass(frames)
        metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                 frameCount=len(frames), sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
        uploaded = UploadFile(BytesIO(b"fixture"), filename="pass.mp4",
                              headers=Headers({"content-type": "video/mp4"}))
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=frames
        ), patch("app.pass_recovery.scout_small_balls") as scout, patch("app.kick_review._thumbnails", return_value={}):
            result = asyncio.run(analyze_passing(uploaded))
        scout.assert_not_called()
        self.assertTrue(result.contactVerified)
        # The foot remains in reach from the last stationary observation to the first moving one.
        self.assertIn(result.contactFrameIndex, (20, 21))
        self.assertEqual(result.kickingFoot, "right")
        self.assertGreater(result.departureFrameIndex, result.contactFrameIndex)
        self.assertEqual(result.actionAssessment, "ground_pass_like")
        self.assertIsNotNone(result.techniqueScore)

        # A second physical release still needs a separate clip.
        repeated = [replace(frame, index=frame.index + 60, time=frame.time + 2.0) for frame in frames]
        with self.assertRaises(UnverifiedPassError) as error:
            find_single_pass(frames + repeated, gentle_only=True)
        self.assertEqual(error.exception.evidence, PassEvidence.AMBIGUOUS_CONTACT)

        # Moving the player's whole pose with the ball keeps it under their control.
        carried = []
        for frame in frames:
            shift = 0.006 * max(0, frame.index - 22)
            joints = tuple((point[0] + shift, point[1]) if point else None for point in frame.joints)
            carried.append(replace(frame, joints=joints))
        with self.assertRaises(UnverifiedPassError):
            find_single_pass(carried, gentle_only=True)

    def test_one_departure_sample_requires_a_real_frame_exit(self):
        for exit_x in (0.96, 0.88):
            with self.subTest(exit_x=exit_x):
                frames = []
                for frame in pass_frames(receiver=False):
                    joints = tuple((point[0] + 0.39, point[1]) if point else None for point in frame.joints)
                    balls = ()
                    if frame.index <= 21:
                        balls = (Ball((0.77 if frame.index <= 20 else exit_x, 0.55), 0.01),)
                    frames.append(replace(frame, joints=joints, balls=balls))
                if exit_x == 0.96:
                    result = find_single_pass(frames)
                    self.assertEqual(result.outcome, "release_verified")
                    self.assertEqual(result.trackedBallSamples, 1)
                    self.assertIsNotNone(result.passingMechanics)
                    self.assertIsNone(result.ballFlight)
                with self.assertRaises(UnverifiedPassError):
                    find_single_pass(frames, use_frame_edges=exit_x != 0.96)

    def test_ball_path_alone_cannot_score_technique(self):
        base = find_single_pass(pass_frames())
        result = build_passing_feedback(
            base.model_copy(update={"passingMechanics": None, "initialPathStraightness": 1}),
            target_marked=False, second_player_visible=True,
        )
        self.assertEqual(result.outcomeBonus, 0)
        self.assertIsNone(result.techniqueScore)
        self.assertIsNone(result.overallScore)
        self.assertEqual(result.technicalBreakdown, [])

    def test_estimated_frame_keeps_release_and_withholds_technique_feedback(self):
        pass_result = find_single_pass(pass_frames())
        result = build_passing_feedback(pass_result.model_copy(update={"contactVerified": False}),
                                        target_marked=False, second_player_visible=True)

        self.assertEqual(result.outcome, "completed_pass")
        self.assertIsNone(result.techniqueScore)
        self.assertIsNone(result.overallScore)
        self.assertIsNone(result.recommendedDrill)
        self.assertIn("estimated the contact frame", result.aiCoachFeedback)

    def test_support_foot_outlier_keeps_the_release_and_withholds_the_score(self):
        frames = [replace(frame, balls=(replace(frame.balls[0], radius=0.015),))
                  for frame in pass_frames(receiver=False)]
        original = find_single_pass(frames)
        baseline = build_passing_feedback(original, target_marked=False, second_player_visible=False)
        self.assertEqual(baseline.techniqueScore, 100)
        pose = list(frames[original.contactFrameIndex].joints)
        pose[27] = pose[31] = (0.24, 0.55)
        frames[original.contactFrameIndex] = replace(frames[original.contactFrameIndex], joints=tuple(pose))
        report = build_passing_feedback(find_single_pass(frames), target_marked=False, second_player_visible=False)

        self.assertEqual(report.contactFrameIndex, original.contactFrameIndex)
        self.assertEqual(report.outcome, "release_verified")
        self.assertEqual(report.actionAssessment, "ground_pass_like")
        self.assertIsNone(report.techniqueScore)
        self.assertIsNone(report.overallScore)
        self.assertIsNone(report.recommendedDrill)
        self.assertEqual(report.technicalBreakdown, [])
        self.assertIn("tracked the ball leaving your right foot", report.aiCoachFeedback)
        self.assertIn("upper body appeared mostly upright", report.aiCoachFeedback)
        self.assertIn("couldn't verify your support foot", report.aiCoachFeedback)

    def test_upward_ball_path_explains_unscored_release(self):
        release = find_single_pass(pass_frames(receiver=False)).model_copy(update={
            "ballFlight": ShotBallFlight(sampleCount=4, observedSeconds=0.125, imageDirectionDegrees=19,
                                         projectedTravelBallDiameters=2.8),
            "targetArrival": PassingTargetArrival(timeSeconds=1.1, frameIndex=33),
        })
        report = build_passing_feedback(release, target_marked=True, second_player_visible=False)

        self.assertEqual(report.actionAssessment, "uncertain")
        self.assertIsNone(report.techniqueScore)
        self.assertIsNone(report.overallScore)
        self.assertEqual(report.outcomeBonus, 0)
        self.assertIn("leaving your right foot", report.aiCoachFeedback)
        self.assertIn("moved upward in the camera view", report.aiCoachFeedback)
        self.assertIn("reached the marked target", report.aiCoachFeedback)

    def test_follow_up_distinguishes_a_bounce_from_incomplete_and_rising_tracks(self):
        rise = (0.50, 0.49, 0.475, 0.46)
        descent = (0.465, 0.475, 0.49, 0.51)
        bounce = (0.496, 0.491)
        for heights, gap, expected in (
            (rise + descent + bounce, 0, "possible_bounce"),
            (rise + descent, 0, "descent"),
            (rise + descent + bounce, 0.2, None),
            (rise + (0.452, 0.446, 0.44, 0.435, 0.42), 0, None),
        ):
            with self.subTest(gap=gap, expected=expected):
                samples = [
                    (i / 25 + (gap if i >= 5 else 0), Ball((0.2 + 0.01 * i, y), 0.012))
                    for i, y in enumerate(heights)
                ]
                evidence = summarize_pass_follow_up(samples)
                self.assertEqual(evidence.motion if evidence else None, expected)

        release = find_single_pass(pass_frames(receiver=False)).model_copy(update={
            "ballFlight": ShotBallFlight(sampleCount=4, observedSeconds=0.125, imageDirectionDegrees=19,
                                         projectedTravelBallDiameters=2.8),
            "ballFollowUp": summarize_pass_follow_up([
                (i / 25, Ball((0.2 + 0.01 * i, y), 0.012)) for i, y in enumerate(rise + descent + bounce)
            ]),
        })
        report = build_passing_feedback(release, target_marked=False, second_player_visible=True)
        self.assertEqual(report.actionAssessment, "uncertain")
        self.assertIsNone(report.techniqueScore)
        self.assertIsNone(report.overallScore)
        self.assertIn("consistent with a bounce", report.aiCoachFeedback)

    def test_support_foot_gap_only_recovers_when_surrounding_landmarks_agree(self):
        for altered_at, extra_change, expected in (
            (19, None, 100),
            (21, None, 100),
            (19, (29, None), None),
            (19, (29, (0.25, 0.55)), None),
            (20, None, None),
        ):
            with self.subTest(altered_at=altered_at, extra_change=extra_change):
                frames = []
                for frame in pass_frames(receiver=False):
                    joints = list(frame.joints)
                    joints[29] = joints[31]
                    if frame.index == altered_at:
                        joints[27] = None
                        if extra_change is not None:
                            joint, point = extra_change
                            joints[joint] = point
                    frames.append(replace(frame, joints=tuple(joints), balls=(replace(frame.balls[0], radius=0.015),)))

                result = find_single_pass(frames)
                report = build_passing_feedback(result, target_marked=False, second_player_visible=False)
                self.assertEqual(report.contactFrameIndex, 20)
                self.assertEqual(result.supportFootGapVerified, expected is not None)
                self.assertEqual(report.techniqueScore, expected)
                self.assertEqual(report.overallScore, expected)
                self.assertIn("surrounding frames" if expected is not None else "unscored", report.aiCoachFeedback)

    def test_shot_like_release_cannot_award_pass_technique_or_target_bonus(self):
        base = find_single_pass(pass_frames(receiver=False))
        shot = base.model_copy(update={
            "ballFlight": ShotBallFlight(sampleCount=5, observedSeconds=0.15, imageDirectionDegrees=35,
                                         projectedTravelBallDiameters=5),
            "passingMechanics": base.passingMechanics.model_copy(update={"preContactSwingTorsoLengths": 1.2}),
            "targetArrival": PassingTargetArrival(timeSeconds=1.1, frameIndex=33),
        })
        result = build_passing_feedback(shot, target_marked=True, second_player_visible=False)
        self.assertEqual(result.actionAssessment, "shot_like")
        self.assertEqual(result.outcome, "release_verified")
        self.assertIsNone(result.techniqueScore)
        self.assertEqual(result.outcomeBonus, 0)
        self.assertIsNone(result.recommendedDrill)

        estimated = shot.model_copy(update={
            "actionAssessment": "shot_like", "contactVerified": False, "passingMechanics": None,
        })
        report = build_passing_feedback(estimated, target_marked=True, second_player_visible=False)
        self.assertEqual(report.actionAssessment, "shot_like")
        self.assertIsNone(report.techniqueScore)
        self.assertEqual(report.outcomeBonus, 0)

    def test_pose_window_can_verify_a_departure_with_one_prior_observation(self):
        frames = [replace(frame, balls=()) if frame.index < 20 and frame.index != 17 else frame
                  for frame in pass_frames(receiver=False)]
        with self.assertRaises(UnverifiedPassError):
            find_single_pass(frames)
        result = find_single_pass(frames, contact_window=(0.55, 0.80))
        self.assertEqual(result.outcome, "release_verified")
        self.assertAlmostEqual(result.contactTimeSeconds, 20 / 30, delta=0.04)
        regional = find_single_pass(frames, recover_flight=True)
        self.assertAlmostEqual(regional.contactTimeSeconds, 20 / 30, delta=0.04)

    def test_sparse_approach_cannot_validate_two_isolated_departure_samples(self):
        frame_indices = {17, 20, 21, 22}
        frames = [frame if frame.index in frame_indices else replace(frame, balls=())
                  for frame in pass_frames(receiver=False)]
        with self.assertRaises(UnverifiedPassError) as error:
            find_single_pass(frames, contact_window=(0.55, 0.80))
        self.assertEqual(error.exception.evidence, PassEvidence.NO_RELEASE)
        with self.assertRaises(UnverifiedPassError):
            find_single_pass(frames, recover_flight=True)

    def test_pose_window_can_verify_a_gentle_one_touch_redirection(self):
        frames = [
            replace(frame, balls=(Ball((0.38 + abs(frame.index - 20) * 0.0038, 0.55), 0.01),))
            for frame in pass_frames(receiver=False)
        ]
        result = find_single_pass(frames, contact_window=(0.60, 0.74))
        self.assertEqual(result.outcome, "release_verified")
        self.assertAlmostEqual(result.contactTimeSeconds, 20 / 30, delta=0.04)

    def test_connected_departure_requires_three_samples_without_a_gap(self):
        frames = pass_frames(receiver=False)
        observed = [(frames[index].time, frames[index].balls[0]) for index in (22, 24, 25)]
        broken = [(frames[index].time, frames[index].balls[0]) for index in (22, 26, 27)]
        self.assertTrue(_connected_departure(observed))
        self.assertFalse(_connected_departure(broken))

    def test_two_comparably_supported_contacts_are_ambiguous(self):
        first = pass_frames(receiver=False)
        second = [replace(frame, index=frame.index + 60, time=frame.time + 2) for frame in first]
        with self.assertRaises(UnverifiedPassError) as error:
            find_single_pass(first + second)
        self.assertEqual(error.exception.evidence, PassEvidence.AMBIGUOUS_CONTACT)

    def test_arriving_ball_slowing_near_feet_is_distinct_from_a_new_release(self):
        ball = Ball((0.38, 0.55), 0.01)
        first = replace(ball, center=(0.393, 0.55))
        slow = replace(ball, center=(0.405, 0.55))
        fast = replace(ball, center=(0.440, 0.55))
        flight = Flight(0.60, 0.64, ball, (1, 0), "tracked", ((0.64, first), (0.68, slow)))
        self.assertTrue(_is_settling_touch(flight, (0.75, 0), 0.13))
        self.assertFalse(_is_settling_touch(flight._replace(outgoing=((0.64, first), (0.68, fast))), (0.75, 0), 0.13))

    def test_continuing_to_carry_the_ball_prevents_a_pass_result(self):
        frames = pass_frames(receiver=False, control=False)
        continued = []
        for frame in frames:
            if frame.index >= 23:
                ball = frame.balls[0]
                dx = ball.center[0] - 0.409
                joints = tuple((point[0] + dx, point[1]) if point else None for point in frame.joints)
                frame = replace(frame, joints=joints)
            continued.append(frame)
        with self.assertRaises(UnverifiedPassError) as error:
            find_single_pass(continued)
        self.assertEqual(error.exception.evidence, PassEvidence.CONTROL_TOUCH)

    def test_verified_control_adds_bonus_to_body_score(self):
        base = find_single_pass(pass_frames())
        mechanics = base.passingMechanics.model_copy(update={"torsoTiltDegrees": 45})
        result = build_passing_feedback(
            base.model_copy(update={"passingMechanics": mechanics, "initialPathStraightness": 0.1}),
            target_marked=False, second_player_visible=True,
        )
        self.assertEqual([metric.label for metric in result.technicalBreakdown],
                         ["Support-foot placement", "Body posture"])
        self.assertEqual(result.techniqueScore, 80)
        self.assertEqual(result.outcomeBonus, 5)
        self.assertEqual(result.overallScore, 85)

    def test_receiver_can_enter_after_the_passers_contact(self):
        result = find_single_pass(pass_frames(receiver_visible_from=28))
        self.assertEqual(result.outcome, "completed_pass")
        self.assertAlmostEqual(result.receptionTimeSeconds, 33 / 30, delta=0.04)

    def test_receiver_can_slow_the_ball_without_stopping_it(self):
        response = find_single_pass(pass_frames(moving_control=True))
        self.assertAlmostEqual(response.receptionTimeSeconds, 33 / 30, delta=0.04)

    def test_pass_failure_reports_missing_ball(self):
        frames = [replace(frame, balls=()) for frame in pass_frames()]
        with self.assertRaises(UnverifiedPassError) as error:
            find_single_pass(frames)
        self.assertEqual(error.exception.evidence, PassEvidence.NO_BALL)

    def test_release_feedback_distinguishes_missing_ball_path_pose_and_foot_contact(self):
        complete = pass_frames(receiver=False)
        without_path = [replace(frame, balls=()) if frame.index != 21 else frame for frame in complete]
        without_pose = [replace(frame, joints=()) for frame in complete]
        without_nearby_foot = [
            replace(frame, joints=tuple((point[0] - 0.20, point[1]) if point else None for point in frame.joints))
            for frame in complete
        ]
        for frames, issue, clue in (
            (without_path, ReleaseIssue.BALL_PATH, "follow the same ball"),
            (without_pose, ReleaseIssue.PLAYER_POSE, "measure the player's pose"),
            (without_nearby_foot, ReleaseIssue.FOOT_CONTACT, "clear foot contact"),
        ):
            with self.subTest(issue=issue):
                with self.assertRaises(UnverifiedPassError) as error:
                    find_single_pass(frames)
                self.assertEqual(error.exception.evidence, PassEvidence.NO_RELEASE)
                self.assertEqual(error.exception.release_issue, issue)
                self.assertIn(clue, str(error.exception))

    def test_retry_uses_the_moving_ball_over_a_stationary_spare(self):
        scout = [FrameObservation(index, index / 8, (), (
            Ball((0.1, 0.2), 0.01, confidence=0.90),
            Ball((0.4 + index * 0.015, 0.3), 0.01, confidence=0.30),
        )) for index in range(8)]
        regions = _pass_regions(scout)
        self.assertEqual(len(regions), 2)
        self.assertTrue(all(region.center[0] > 0.4 for region in regions))

    def test_pass_upload_retries_a_small_ball_and_reports_visible_evidence(self):
        for control in (True, False):
            with self.subTest(control=control):
                frames = pass_frames(control=control)
                metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                         frameCount=len(frames), sampledFrameCount=0)
                timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
                upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4",
                                    headers=Headers({"content-type": "video/mp4"}))
                with patch("app.main.extract_video_timeline", return_value=timeline), patch(
                    "app.main.observe_video", return_value=[replace(frame, balls=()) for frame in frames],
                ), patch("app.pass_recovery._pass_foot_regions", return_value=[]), patch(
                    "app.pass_recovery.scout_small_balls", return_value=frames[::4],
                ), patch(
                    "app.pass_recovery.observe_video", return_value=frames,
                ) as observe:
                    result = asyncio.run(analyze_passing(upload))
                    self.assertEqual(result.outcome, "completed_pass" if control else "release_verified")
                self.assertEqual(observe.call_count, 2)

    def test_passing_retries_shared_small_ball_contact_without_running_another_scout(self):
        frames = pass_frames(receiver=False)
        original = [replace(frame, balls=()) for frame in frames]
        scout_frames = frames[::4]
        metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                 frameCount=len(frames), sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
        region = InferenceRegion((0.5, 0.30), 0.0, 1.5, keep_crop_coordinates=True)
        for seed, foot, verified, shot_like, accepted in (
            (20, "right", True, False, True), (20, "left", True, False, False),
            (20, "right", False, False, False), (34, "right", True, False, False),
            (20, "right", True, True, False),
        ):
            with self.subTest(seed=seed, foot=foot, verified=verified, shot_like=shot_like):
                frame = frames[seed]
                outgoing = tuple((sample.time, sample.balls[0]) for sample in frames[seed + 1:seed + 5])
                contact = ShotContact(frame.time, foot, frame, frame.balls[0], (1, 0),
                                      foot_verified=verified, outgoing_ball=outgoing)
                recovery = SmallBallRecovery(region, (frames, contact, None))
                upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4",
                                    headers=Headers({"content-type": "video/mp4"}))
                with patch("app.main.extract_video_timeline", return_value=timeline), patch(
                    "app.main.observe_video", return_value=original,
                ), patch("app.pass_recovery._pass_foot_regions", return_value=[]), patch(
                    "app.pass_recovery._pass_regions", return_value=[],
                ), patch("app.pass_recovery.scout_small_balls", return_value=scout_frames) as scout, patch(
                    "app.pass_recovery.recover_small_ball", return_value=recovery,
                ) as recover, patch("app.main._estimated_kick", return_value=None), patch(
                    "app.pass_recovery._has_full_frame_shot", return_value=shot_like,
                ), patch(
                    "app.kick_review._thumbnails", return_value={},
                ):
                    if accepted:
                        result = asyncio.run(analyze_passing(upload))
                        self.assertEqual(result.outcome, "release_verified")
                        self.assertLessEqual(abs(result.contactFrameIndex - frame.index), 2)
                        self.assertEqual(result.frameReview.contact.frameIndex, result.contactFrameIndex)
                        self.assertLess(result.frameReview.before.frameIndex, result.frameReview.contact.frameIndex)
                        self.assertGreater(result.frameReview.departure.frameIndex, result.frameReview.contact.frameIndex)
                        self.assertEqual(result.frameReview.verification, "verified")
                    else:
                        with self.assertRaises(HTTPException) as error:
                            asyncio.run(analyze_passing(upload))
                        self.assertEqual(error.exception.status_code, 422)
                scout.assert_called_once()
                if shot_like:
                    recover.assert_not_called()
                else:
                    self.assertIs(recover.call_args.kwargs["scout"], scout_frames)

    def test_upload_uses_a_foot_window_when_full_frame_ball_evidence_is_incomplete(self):
        frames = pass_frames(receiver=False)
        metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                 frameCount=len(frames), sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
        upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4",
                            headers=Headers({"content-type": "video/mp4"}))
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=[replace(frame, balls=()) for frame in frames],
        ), patch("app.pass_recovery.scout_small_balls") as scout, patch(
            "app.pass_recovery.observe_video", return_value=frames,
        ) as observe:
            result = asyncio.run(analyze_passing(upload))
        self.assertEqual(result.outcome, "release_verified")
        self.assertAlmostEqual(result.contactTimeSeconds, 20 / 30, delta=0.04)
        self.assertLessEqual(observe.call_args.args[2].end - observe.call_args.args[2].start, 0.58)
        scout.assert_not_called()

    def test_upload_uses_passing_endpoint_and_removes_temporary_file(self):
        frames = pass_frames()
        metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                 frameCount=len(frames), sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
        upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4", headers=Headers({"content-type": "video/mp4"}))
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=frames,
        ) as observe:
            response = asyncio.run(analyze_passing(upload))
        self.assertEqual(response.outcome, "completed_pass")
        self.assertFalse(Path(observe.call_args.args[0]).exists())

    def test_solo_player_gets_a_technique_score_with_or_without_target(self):
        frames = [replace(frame, balls=(replace(frame.balls[0], radius=0.015),))
                  for frame in pass_frames(receiver=False)]
        metadata = VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                 frameCount=len(frames), sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame.time for frame in frames))
        target = json.dumps({"x": 0.614, "y": 0.55 * 1280 / 720, "timeSeconds": 33 / 30})
        wrong_target = json.dumps({"x": 0.9, "y": 0.55 * 1280 / 720, "timeSeconds": 33 / 30})
        wrong_time = json.dumps({"x": 0.614, "y": 0.55 * 1280 / 720, "timeSeconds": 24 / 30})
        cases = ((None, "release_verified"), (target, "target_reached"),
                 (wrong_target, "release_verified"), (wrong_time, "release_verified"))
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=frames,
        ):
            for mark, expected in cases:
                with self.subTest(mark=mark):
                    upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4",
                                        headers=Headers({"content-type": "video/mp4"}))
                    result = asyncio.run(analyze_passing(upload, mark))
                    self.assertEqual(result.outcome, expected)
                    self.assertFalse(result.secondPlayerDetected)
                    self.assertIn("couldn't verify that another player received", result.aiCoachFeedback)
                    self.assertIsNotNone(result.techniqueScore)
                    self.assertTrue(result.technicalBreakdown)
                    self.assertEqual(result.techniqueScore, 100)
                    self.assertEqual(result.overallScore, 100)
                    self.assertIsNone(result.recommendedDrill)
                    self.assertEqual(result.outcomeBonus, 5 if mark == target else 0)
                    if mark == target:
                        self.assertEqual(result.targetArrival.frameIndex, 33)
                    else:
                        self.assertIsNone(result.targetArrival)

    def test_invalid_target_returns_bad_request(self):
        upload = UploadFile(BytesIO(b"fixture"), filename="pass.mp4", headers=Headers({"content-type": "video/mp4"}))
        with self.assertRaises(HTTPException) as error:
            asyncio.run(analyze_passing(upload, '{"x":2,"y":0.5,"timeSeconds":1}'))
        self.assertEqual(error.exception.status_code, 400)
        self.assertTrue(upload.file.closed)

    def test_invalid_upload_retains_bad_request(self):
        file = UploadFile(BytesIO(b"not a video"), filename="pass.txt", headers=Headers({"content-type": "text/plain"}))
        with self.assertRaises(HTTPException) as error:
            asyncio.run(analyze_passing(file))
        self.assertEqual(error.exception.status_code, 400)
