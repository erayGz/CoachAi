# Technologies used in CoachAI

| Area | Technology | Role |
| --- | --- | --- |
| Web app | React, TypeScript, Vite, Tailwind CSS | Video selection, result screens, and guided practice |
| Browser storage | `localStorage` | Progress, training steps, and locally stored result metadata |
| API | Python, FastAPI, Pydantic, Uvicorn | Multipart uploads, validation, typed analysis responses, and the development server |
| Video | OpenCV | Decode frames, read presentation times, and crop around candidate contacts |
| Pose | Google MediaPipe Tasks · Pose Landmarker Lite | Estimate body landmarks in the video |
| Ball | Google MediaPipe Tasks · EfficientDet-Lite0 | Detect the `sports ball` class |
| Evaluation | Python `unittest` and local video runners | Check simulated cases, timing against labeled frames, and false feedback on controls |

The two Google models supply observations. CoachAI combines those observations with its own contact matching, ball tracking, measurements, and feedback rules. Feedback uses the available measurements and configured drills. Inference runs on the local CPU without a paid inference API. [Model setup and checksum policy](../backend/models/README.md) · [Google model documentation](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker)
