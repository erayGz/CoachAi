import asyncio
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.main import analyze_passing
from app.models import PassingTargetArrival, ShotBallFlight, VideoMetadata
from app.pass_detection import (
    PassEvidence, UnverifiedPassError, _connected_departure, _is_settling_touch, find_single_pass,
)
from app.pass_feedback import build_passing_feedback
from app.pass_recovery import _pass_regions
from app.shot_detection import Flight
from app.shot_vision import Ball, FrameObservation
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
    def test_pass_has_contact_and_control_by_second_player(self):
        result = find_single_pass(pass_frames())
        self.assertEqual(result.outcome, "completed_pass")
        self.assertEqual(result.kickingFoot, "right")
        self.assertAlmostEqual(result.contactTimeSeconds, 20 / 30, delta=0.04)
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
        self.assertEqual(result.outcomeBonus, 5)
        self.assertIsNone(result.techniqueScore)
        self.assertIsNone(result.overallScore)
        self.assertEqual(result.technicalBreakdown, [])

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
                    self.assertIn("did not detect a second player", result.aiCoachFeedback)
                    self.assertIsNotNone(result.techniqueScore)
                    self.assertTrue(result.technicalBreakdown)
                    self.assertEqual(result.techniqueScore, 100)
                    self.assertEqual(result.overallScore, 100)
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
