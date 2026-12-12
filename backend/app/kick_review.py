from base64 import b64encode
from bisect import bisect_left
from typing import Literal

import cv2

from .models import KickFrameReview, KickReviewFrame
from .video_processing import VideoTimeline


def build_frame_review(
    path: str, timeline: VideoTimeline, contact_index: int, departure_time: float | None,
    verification: Literal["verified", "frame_estimate"],
) -> KickFrameReview | None:
    times = timeline.frame_times
    if not 0 <= contact_index < len(times):
        return None
    before_index = bisect_left(times, times[contact_index], 0, contact_index) - 1
    departure_index = None
    if departure_time is not None and departure_time > times[contact_index] + 0.001:
        closest = bisect_left(times, departure_time, contact_index + 1)
        neighbors = range(max(contact_index + 1, closest - 1), min(len(times), closest + 1))
        closest = min(neighbors, key=lambda index: abs(times[index] - departure_time), default=None)
        if closest is not None and abs(times[closest] - departure_time) <= 0.002:
            departure_index = closest
    images = _thumbnails(path, {index for index in (before_index, contact_index, departure_index)
                               if index is not None and index >= 0})

    def frame(index: int) -> KickReviewFrame:
        return KickReviewFrame(frameIndex=index, timeSeconds=round(times[index], 4), jpegBase64=images.get(index))

    return KickFrameReview(verification=verification, before=frame(before_index) if before_index >= 0 else None,
                           contact=frame(contact_index),
                           departure=frame(departure_index) if departure_index is not None else None)


def _thumbnails(path: str, indexes: set[int]) -> dict[int, str]:
    capture = cv2.VideoCapture(path)
    images = {}
    try:
        if not capture.isOpened():
            return images
        for index in range(max(indexes) + 1):
            if not capture.grab():
                break
            if index not in indexes:
                continue
            readable, image = capture.retrieve()
            if not readable:
                continue
            scale = min(1.0, 320 / max(image.shape[:2]))
            if scale < 1:
                image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            encoded, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if encoded:
                images[index] = b64encode(data).decode("ascii")
    except cv2.error:
        pass
    finally:
        capture.release()
    return images
