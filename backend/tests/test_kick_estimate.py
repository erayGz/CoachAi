import asyncio
import unittest
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch

from fastapi import UploadFile
from starlette.datastructures import Headers
from app.kick_estimate import estimate_kick, review_kick_estimate
from app.kick_review import build_frame_review
from app.main import analyze_passing, analyze_shooting
from app.models import VideoMetadata
from app.pass_detection import PassEvidence, UnverifiedPassError
from app.shot_detection import UnscorableShotError
from app.shot_vision import Ball, FrameObservation
from app.video_processing import VideoTimeline


def release_frames(scale=1.0, continued_control=False):
    frames = []
    for index in range(12):
        points = [None] * 33
        travel = max(0, index - 6) * 0.014
        toe = (0.32 if index < 6 else 0.352 + (travel if continued_control else 0.016))
        if index == 6:
            toe = 0.352
        points[11] = points[12] = (0.31 * scale, 0.24 * scale)
        points[23] = points[24] = (0.31 * scale, 0.37 * scale)
        points[28] = points[32] = (toe * scale, 0.52 * scale)
        ball = Ball(((0.36 + travel) * scale, 0.52 * scale), 0.008 * scale)
        frames.append(FrameObservation(index, index / 30, tuple(points), (ball,)))
    return frames


class EstimatedKickTests(unittest.TestCase):
    def test_ball_relative_threshold_keeps_same_contact_after_scaling(self):
        for scale in (0.5, 1.0):
            with self.subTest(scale=scale):
                result = estimate_kick([release_frames(scale)], 1280)
                self.assertIsNotNone(result)
                self.assertEqual(result.contactFrameIndex, 6)
                self.assertEqual(result.kickingFoot, "right")
                self.assertLess(result.contactTimeSeconds, result.firstDepartureSeconds)
                self.assertNotIn("techniqueScore", result.model_dump())

    def test_fixed_pixel_rule_depends_on_image_resolution(self):
        scans = [release_frames()]
        self.assertIsNone(estimate_kick(scans, 640, fixed_pixels=50))
        self.assertIsNotNone(estimate_kick(scans, 1920, fixed_pixels=50))

    def test_foot_moving_with_the_ball_does_not_count_as_departure(self):
        self.assertIsNone(estimate_kick([release_frames(continued_control=True)], 1280))

    def test_ball_motion_without_visible_pose_does_not_invent_contact(self):
        no_pose = [replace(frame, joints=()) for frame in release_frames()]
        self.assertIsNone(estimate_kick([no_pose], 1280))

    def test_one_missing_ball_observation_uses_the_observed_foot_window(self):
        frames = release_frames()
        frames[6] = replace(frames[6], balls=())
        result = estimate_kick([frames], 1280)
        self.assertIsNotNone(result)
        self.assertLessEqual(abs(result.contactFrameIndex - 6), 1)

    def test_both_upload_endpoints_can_return_an_unscored_estimate(self):
        frames = release_frames()
        timeline = VideoTimeline(VideoMetadata(durationSeconds=2, fps=30, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        no_release = UnverifiedPassError(PassEvidence.NO_RELEASE)
        with patch("app.main.extract_video_timeline", return_value=timeline), patch(
            "app.main.observe_video", return_value=frames,
        ), patch("app.kick_estimate.observe_video", return_value=frames,
        ), patch("app.main.find_single_pass", side_effect=no_release), patch("app.main.recover_pass", side_effect=no_release), patch(
            "app.main.find_single_contact", side_effect=UnscorableShotError("Missing contact"),
        ), patch("app.main.recover_shot", return_value=None):
            for endpoint in (analyze_passing, analyze_shooting):
                with self.subTest(endpoint=endpoint.__name__):
                    upload = UploadFile(BytesIO(b"fixture"), filename="sample.mp4",
                                        headers=Headers({"content-type": "video/mp4"}))
                    response = asyncio.run(endpoint(upload))
                    self.assertEqual(response.outcome, "contact_estimated")
                    self.assertNotIn("techniqueScore", response.model_dump())
                    self.assertEqual(response.frameReview.verification, "frame_estimate")
                    self.assertEqual(response.frameReview.contact.frameIndex, 6)

    def test_ball_track_triggers_only_one_native_review_window(self):
        frames = release_frames()
        timeline = VideoTimeline(VideoMetadata(durationSeconds=2, fps=60, width=1280, height=720,
                                               frameCount=len(frames), sampledFrameCount=0),
                                 tuple(frame.time for frame in frames))
        ball_only = [replace(frame, joints=()) for frame in frames]
        with patch("app.kick_estimate.observe_video", return_value=frames) as scan:
            result = review_kick_estimate("sample.mp4", timeline, [ball_only])
        self.assertIsNotNone(result)
        scan.assert_called_once()
        region = scan.call_args.args[2]
        self.assertTrue(region.native_frame_rate)
        self.assertLessEqual(region.end - region.start, 1)

    def test_frame_review_does_not_invent_departure(self):
        timeline = VideoTimeline(VideoMetadata(durationSeconds=2, fps=60, width=1280, height=720,
                                               frameCount=4, sampledFrameCount=0),
                                 (0.0, 0.0167, 0.0333, 0.0500))
        with patch("app.kick_review._thumbnails", return_value={1: "PRE", 2: "TOUCH", 3: "AFTER"}):
            review = build_frame_review("sample.mp4", timeline, 2, 0.05, "verified")
            missing = build_frame_review("sample.mp4", timeline, 2, None, "frame_estimate")
        self.assertEqual([review.before.frameIndex, review.contact.frameIndex, review.departure.frameIndex], [1, 2, 3])
        self.assertEqual(review.contact.jpegBase64, "TOUCH")
        self.assertEqual(missing.verification, "frame_estimate")
        self.assertIsNone(missing.departure)
