import asyncio
from dataclasses import replace
from io import BytesIO
import unittest
from unittest.mock import patch

from fastapi import UploadFile
from starlette.datastructures import Headers

from app.first_touch import FirstTouchError, ReceptionEvidence, _track_outgoing, find_first_touch
from app.main import analyze_first_touch
from app.models import VideoMetadata
from app.shot_vision import Ball, FrameObservation, InferenceRegion
from app.video_processing import VideoTimeline


def reception_frames(mode="controlled"):
    frames = []
    for index in range(42):
        offset = index - 17
        position = (0.38 + 0.012 * offset, 0.52)
        if offset > 0 and mode == "controlled":
            position = (0.38 + 0.002 * min(offset, 3), 0.52)
        elif offset > 0 and mode == "got_away":
            position = (0.38 + 0.004 * offset, 0.52 + 0.012 * offset)
        elif offset > 0 and mode == "redirected":
            position = (0.38 - 0.023 * offset, 0.52)
        elif mode == "stationary":
            position = (0.38, 0.52)
        movement = 0.012 * offset if mode == "dribble" else 0
        foot_x = 0.38 + movement
        if mode == "brief_alignment":
            foot_x = 0.40 if offset < 0 else 0.38 + 0.012 * min(offset, 3)
        elif mode == "directed":
            movement = 0.010 * max(offset, 0)
            foot_x = 0.40 if offset < 0 else 0.38 + 0.012 * offset
        points = [None] * 33
        points[11] = points[12] = (0.37 + movement, 0.22)
        points[23] = points[24] = (0.37 + movement, 0.35)
        points[27] = points[31] = (0.43 + movement, 0.53)
        points[26] = (foot_x - 0.025, 0.43)
        points[28] = points[32] = (foot_x, 0.52)
        frames.append(FrameObservation(index, index / 30, tuple(points), (Ball(position, 0.009),)))
    return frames


class FirstTouchTests(unittest.TestCase):
    def test_receiving_and_losing_the_ball_are_distinct(self):
        for expected in ("controlled", "got_away"):
            with self.subTest(expected=expected):
                received = find_first_touch(reception_frames(expected))
                self.assertEqual(received.outcome, expected)
                self.assertEqual(received.foot, "right")
                self.assertLessEqual(abs(received.contact.index - 17), 1)
                self.assertGreater(received.follow_up.index, received.contact.index)

    def test_guided_touch_can_keep_moving_in_the_incoming_direction(self):
        reception = find_first_touch(reception_frames("directed"))
        self.assertEqual(reception.outcome, "directed")
        self.assertLessEqual(abs(reception.contact.index - 17), 1)

    def test_a_clear_one_touch_redirection_can_accelerate_the_ball(self):
        reception = find_first_touch(reception_frames("redirected"))
        self.assertEqual(reception.outcome, "redirected")
        self.assertLess(reception.speed_reduction, -0.15)
        self.assertLessEqual(abs(reception.contact.index - 17), 1)

    def test_a_weak_observation_can_continue_a_supported_ball_track(self):
        frames = reception_frames()
        for index in range(20, 23):
            ball = replace(frames[index].balls[0], confidence=0.15)
            distractor = Ball((ball.center[0] + 0.023, ball.center[1]), ball.radius, confidence=0.16)
            frames[index] = replace(frames[index], balls=(ball, distractor))
        self.assertEqual(find_first_touch(frames).outcome, "controlled")

    def test_verified_touch_can_show_stance_with_an_unclear_ball_outcome(self):
        frames = reception_frames()[:23]
        frames[21] = replace(frames[21], balls=())
        reception = find_first_touch(frames)
        self.assertEqual(reception.outcome, "unclear")
        self.assertIsNotNone(reception.stance.receivingKneeBendDegrees)
        self.assertIsNone(reception.stance.oppositeKneeBendDegrees)
        self.assertIsNone(reception.separation)

    def test_support_ankle_outlier_withholds_stance_without_losing_the_reception(self):
        frames = reception_frames()
        for i, frame in enumerate(frames):
            points = list(frame.joints)
            points[25] = (0.405, 0.445)
            frames[i] = replace(frame, joints=tuple(points))
        normal = find_first_touch(frames)
        self.assertIsNotNone(normal.stance.qualityScore)

        pose = list(frames[normal.contact.index].joints)
        pose[27] = (0.48, 0.53)
        frames[normal.contact.index] = replace(frames[normal.contact.index], joints=tuple(pose))
        result = find_first_touch(frames)

        self.assertEqual(result.contact.index, normal.contact.index)
        self.assertEqual(result.outcome, normal.outcome)
        self.assertIsNone(result.stance.qualityScore)
        self.assertIsNone(result.stance.torsoLeanDegrees)
        self.assertIn("verified the touch", result.stance.feedback)

    def test_stationary_ball_straight_miss_and_dribble_are_rejected(self):
        for mode in ("stationary", "straight", "dribble", "brief_alignment"):
            for contextual in (False, True):
                with self.subTest(mode=mode, contextual=contextual), self.assertRaises(FirstTouchError):
                    find_first_touch(reception_frames(mode), contextual=contextual)

    def test_regional_track_keeps_ball_size_when_its_direction_changes(self):
        frames = reception_frames("redirected")
        contact = frames[17]
        ball = contact.balls[0]
        after = [replace(frame, balls=(frame.balls[0], Ball((0.38 + 0.012 * (frame.index - 17), 0.52), 0.005)))
                 for frame in frames[18:21]]

        trail = _track_outgoing(contact, ball, after, (0.36, 0), prefer_ball_size=True)

        self.assertEqual([observed for _, observed in trail], [frame.balls[0] for frame in after])

    def test_regional_recheck_accepts_a_slow_approach_with_visible_ball_motion(self):
        def shrink(point):
            return (0.25 * point[0], 0.25 * point[1]) if point is not None else None

        frames = []
        for frame in reception_frames():
            ball = frame.balls[0]
            frames.append(replace(frame, time=1.25 * frame.time, joints=tuple(map(shrink, frame.joints)),
                                  balls=(replace(ball, center=shrink(ball.center), radius=0.25 * ball.radius),)))
        with self.assertRaises(FirstTouchError):
            find_first_touch(frames)

        reception = find_first_touch(frames, contextual=True)

        self.assertEqual(reception.contact.index, 17)
        self.assertEqual(reception.outcome, "controlled")

    def test_ball_too_large_for_the_detected_skeleton_is_rejected(self):
        frames = [replace(frame, balls=(Ball((0.38 + 0.038 * min(frame.index - 17, 0), 0.52), 0.09),))
                  for frame in reception_frames()]

        with self.assertRaises(FirstTouchError) as failure:
            find_first_touch(frames, contextual=True)

        self.assertEqual(failure.exception.evidence, ReceptionEvidence.RECEIVER_OR_APPROACH_UNCLEAR)

    def test_slow_feed_uses_the_first_receiver_on_the_verified_ball_path(self):
        frames = []
        for frame in reception_frames():
            offset = frame.index - 17
            x = 0.38 + (0.0013 * offset if offset <= 0 else 0.011 * min(offset, 7))
            toe = 0.367 + 0.008 * min(max(offset, -5), 4)
            first = list(frame.joints)
            first[27] = first[31] = (0.31, 0.53)
            first[28] = first[32] = (toe, 0.52)
            second = [(point[0] + 0.20, point[1]) if point is not None else None for point in frame.joints]
            second[28] = second[32] = (0.457, 0.52)
            frames.append(replace(frame, time=frame.index / 25, balls=(Ball((x, 0.52), 0.020),),
                                  alternate_poses=(tuple(first), tuple(second))))

        later = find_first_touch([replace(frame, alternate_poses=frame.alternate_poses[1:]) for frame in frames])
        first = find_first_touch(frames)

        self.assertEqual(later.contact.index, 24)
        self.assertEqual(first.contact.index, 17)
        self.assertEqual(first.foot, "right")

    def test_descending_ball_rebounds_at_lifted_foot_and_floor_bounce_is_rejected(self):
        for lifted in (True, False):
            with self.subTest(lifted=lifted):
                frames = []
                for frame in reception_frames():
                    offset = frame.index - 17
                    y = 0.47 + (0.012 * offset if offset <= 0 else -0.004 * min(offset, 4))
                    joints = list(frame.joints)
                    joints[11] = joints[12] = (0.37, 0.275)
                    joints[28] = joints[32] = (0.38, 0.497 if lifted else 0.53)
                    frames.append(replace(frame, joints=tuple(joints), balls=(Ball((0.38, y), 0.016),)))
                if lifted:
                    reception = find_first_touch(frames)
                    self.assertEqual(reception.contact.index, 17)
                    self.assertEqual(reception.foot, "right")
                    self.assertEqual(reception.outcome, "redirected")
                else:
                    with self.assertRaises(FirstTouchError):
                        find_first_touch(frames)

    def test_failed_checks_report_the_missing_evidence(self):
        cases = (
            (reception_frames("stationary"), ReceptionEvidence.INCOMING_TRACK_MISSING),
            ([replace(frame, joints=()) for frame in reception_frames()], ReceptionEvidence.RECEIVER_OR_APPROACH_UNCLEAR),
            (reception_frames()[:18], ReceptionEvidence.BALL_RESPONSE_UNCLEAR),
        )
        for frames, expected in cases:
            with self.subTest(expected=expected), self.assertRaises(FirstTouchError) as failure:
                find_first_touch(frames)
            self.assertEqual(failure.exception.evidence, expected)

    def test_failed_wide_scan_rechecks_the_receiving_player(self):
        frames = reception_frames()
        timeline = VideoTimeline(VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        upload = UploadFile(BytesIO(b"fixture"), filename="wide.mp4",
                            headers=Headers({"content-type": "video/mp4"}))
        incomplete = [replace(frame, joints=()) if frame.index >= 18 else frame for frame in frames]
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", side_effect=[incomplete, frames],
        ) as observe, patch("app.main.scout_small_balls") as scout, patch("app.kick_review._thumbnails", return_value={}):
            result = asyncio.run(analyze_first_touch(upload))
        self.assertEqual(result.frameReview.contact.frameIndex, 17)
        self.assertEqual(observe.call_count, 2)
        self.assertFalse(observe.call_args.args[2].keep_crop_coordinates)
        scout.assert_not_called()

    def test_scout_retries_regional_pose_and_ball_at_original_scale(self):
        frames = reception_frames()
        timeline = VideoTimeline(VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        upload = UploadFile(BytesIO(b"fixture"), filename="wide.mp4",
                            headers=Headers({"content-type": "video/mp4"}))
        full = [replace(frame, joints=(), balls=()) for frame in frames]
        region = InferenceRegion((0.5, 0.3), 0, 1.4, width_fraction=0.70, keep_crop_coordinates=True)

        def verify(observations, *, contextual=False):
            if observations is frames:
                raise FirstTouchError(ReceptionEvidence.RECEIVER_OR_APPROACH_UNCLEAR)
            return find_first_touch(observations, contextual=contextual)

        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", side_effect=[full, frames],
        ) as observe, patch("app.main.scout_small_balls", return_value=[]), patch(
            "app.main._pass_regions", return_value=(region,),
        ), patch("app.main.find_first_touch", side_effect=verify), patch("app.kick_review._thumbnails", return_value={}):
            result = asyncio.run(analyze_first_touch(upload))

        self.assertEqual(observe.call_count, 2)
        self.assertEqual(result.receivingFoot, "right")
        self.assertEqual(result.frameReview.contact.frameIndex, 17)

    def test_upload_returns_first_touch_feedback_and_original_timestamps(self):
        frames = reception_frames()
        timeline = VideoTimeline(VideoMetadata(durationSeconds=len(frames) / 30, fps=30, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        upload = UploadFile(BytesIO(b"fixture"), filename="receive.mp4",
                            headers=Headers({"content-type": "video/mp4"}))
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=frames,
        ), patch("app.kick_review._thumbnails", return_value={}):
            result = asyncio.run(analyze_first_touch(upload))
        self.assertEqual(result.outcome, "controlled")
        self.assertEqual(result.receivingFoot, "right")
        self.assertAlmostEqual(result.stance.torsoLeanDegrees, 0)
        self.assertGreater(result.stance.receivingKneeBendDegrees, 0)
        self.assertIsNone(result.stance.oppositeKneeBendDegrees)
        self.assertEqual(result.frameReview.verification, "verified")
        self.assertLess(result.frameReview.contact.frameIndex, result.frameReview.departure.frameIndex)
        self.assertTrue(upload.file.closed)

    def test_self_juggle_is_a_reception_when_ball_returns_to_the_foot(self):
        frames = reception_frames()
        for i, frame in enumerate(frames):
            step = i - 17
            # The earlier touch lifts the ball and it falls back to the same foot.
            height = -0.084 + 0.00084 * (step + 10) ** 2 if step <= 0 else -0.013 * step
            ball = replace(frame.balls[0], center=(0.38, 0.52 + height))
            points = list(frame.joints)
            points[25] = (0.405, 0.445)
            points[27] = (0.40, 0.54)
            frames[i] = replace(frame, joints=tuple(points), balls=(ball,))
        reception = find_first_touch(frames)
        self.assertEqual(reception.foot, "right")
        self.assertLessEqual(abs(reception.contact.index - 17), 1)
        self.assertIsNotNone(reception.stance.qualityScore)

    def test_short_follow_up_can_support_a_contact_without_scoring_the_outcome(self):
        reception = find_first_touch(reception_frames()[:19])
        self.assertEqual(reception.contact.index, 17)
        self.assertEqual(reception.outcome, "unclear")
        self.assertIsNotNone(reception.stance.receivingKneeBendDegrees)

    def test_wall_return_can_follow_an_earlier_touch_by_the_same_player(self):
        frames = reception_frames()
        positions = (0.38, 0.368, 0.356, 0.344, 0.332, 0.320, 0.308, 0.296, 0.284)
        for i, x in enumerate(positions):
            frame = frames[i]
            frames[i] = replace(frame, balls=(replace(frame.balls[0], center=(x, 0.52)),))
        reception = find_first_touch(frames)
        self.assertEqual(reception.contact.index, 17)
        self.assertEqual(reception.foot, "right")

    def test_stance_score_uses_contact_pose_independently_of_the_ball_outcome(self):
        receptions = []
        for mode in ("controlled", "got_away"):
            frames = reception_frames(mode)
            for i, frame in enumerate(frames):
                points = list(frame.joints)
                points[25] = (0.405, 0.445)
                frames[i] = replace(frame, joints=tuple(points))
            receptions.append(find_first_touch(frames))
        controlled, got_away = receptions
        self.assertNotEqual(controlled.outcome, got_away.outcome)
        self.assertIsNotNone(controlled.stance.qualityScore)
        self.assertEqual(controlled.stance.qualityScore, got_away.stance.qualityScore)

    def test_fast_incoming_ball_can_be_linked_across_two_missing_frames(self):
        frames = reception_frames()
        for i in range(10, 17):
            frame = frames[i]
            ball = replace(frame.balls[0], center=(0.38 + 0.029 * (i - 17), 0.52))
            frames[i] = replace(frame, balls=() if i in (13, 14) else (ball,))
        reception = find_first_touch(frames)
        self.assertEqual(reception.contact.index, 17)
        self.assertEqual(reception.foot, "right")
