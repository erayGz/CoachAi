"""Check timing, action mistakes, and support-foot measurements on local video files."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import mimetypes
from pathlib import Path
import sys

import cv2
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import _analyze_pass_video, _analyze_video
from app.models import UploadedFileMetadata
from app.video_processing import extract_video_timeline


def build_cases(pass_manifest: Path, shot_manifest: Path, shot_root: Path):
    passing = json.loads(pass_manifest.read_text(encoding="utf-8-sig"))["clips"]
    shooting = json.loads(shot_manifest.read_text(encoding="utf-8-sig"))
    pass_cases = [
        {"file": pass_manifest.parent / row["file"], "lab": "passing", "group": "pass_pilot",
         "expected": "pass" if row["passContactIntervalSeconds"] is not None else "control",
         "contactSeconds": row["passContactIntervalSeconds"]}
        for row in passing
    ]
    shot_cases = [{**row, "file": shot_root / row["file"], "lab": "shooting", "group": "support_foot", "expected": "shot"}
                  for row in shooting]
    ground_pass = next((row["file"] for row in pass_cases if row["file"].name == "01-basic-passing.mp4"), None)
    free_kick = next((row["file"] for row in shot_cases if row["file"].name == "23_freekick.mp4"), None)
    if ground_pass is None or free_kick is None:
        raise ValueError("The cross controls require 01-basic-passing.mp4 and 23_freekick.mp4 in the manifests.")
    cross = [
        {"file": ground_pass, "lab": "shooting", "group": "cross_control", "expected": "pass"},
        {"file": free_kick, "lab": "passing", "group": "cross_control", "expected": "shot"},
    ]
    return [*pass_cases, *cross, *shot_cases]


def evaluate(case):
    file = case["file"]
    report = {**case, "file": file.name}
    upload = UploadedFileMetadata(filename=file.name, contentType=mimetypes.guess_type(file)[0] or "video/mp4",
                                  fileSizeBytes=file.stat().st_size)
    try:
        if case["lab"] == "passing":
            result = _analyze_pass_video(str(file), upload)
        else:
            timeline = extract_video_timeline(str(file))
            result = _analyze_video(str(file), upload, timeline=timeline)
    except HTTPException as error:
        return {**report, "status": error.status_code, "detail": error.detail, "techniqueIssued": False}

    payload = result.model_dump(mode="json")
    measurements = payload.get("shotMeasurements") or payload.get("passingMechanics") or {}
    when = payload.get("contactTimeSeconds", measurements.get("contactTimeSeconds"))
    relevant = {"status": 200, "outcome": payload.get("outcome"),
                "actionAssessment": payload.get("actionAssessment"), "contactTimeSeconds": when,
                "techniqueIssued": payload.get("techniqueScore") is not None, "techniqueScore": payload.get("techniqueScore"),
                "drillIssued": bool(payload.get("supportFootPractice") or payload.get("recommendedDrill") or payload.get("recommendedTraining")),
                "practiceMeasurement": payload.get("supportFootPractice"), "detail": payload.get("detail")}
    if review := payload.get("frameReview"):
        relevant["frameReview"] = {"verification": review["verification"], **{
            phase: {"frameIndex": item["frameIndex"], "timeSeconds": item["timeSeconds"],
                    "previewAvailable": item["jpegBase64"] is not None} if item else None
            for phase in ("before", "contact", "departure") for item in (review[phase],)
        }}
    if when is not None and (reference := case.get("contactSeconds")):
        relevant["timingErrorSeconds"] = round(max(reference[0] - when, when - reference[1], 0), 3)
    if when is not None and (reference := case.get("contactFrames")):
        closest = min(range(len(timeline.frame_times)), key=lambda index: abs(timeline.frame_times[index] - when))
        relevant["contactFrame"] = closest
        relevant["timingErrorFrames"] = max(reference[0] - closest, closest - reference[1], 0)
    practice = relevant["practiceMeasurement"]
    if practice and (reference := case.get("supportFootGapRange")):
        relevant["supportFootGapMatches"] = reference[0] <= practice["distanceTorsoLengths"] <= reference[1]
    return {**report, **relevant}


def summarize(results):
    passes = [row for row in results if row["group"] == "pass_pilot" and row["expected"] == "pass"]
    negatives = [row for row in results if row["group"] == "cross_control" or row["expected"] == "control"]
    shots = [row for row in results if row["group"] == "support_foot"]
    estimated = [row for row in passes if row.get("outcome") == "contact_estimated"]
    counts = Counter("correct" if row.get("timingErrorSeconds") == 0 else "wrong_time" if row["status"] == 200 else "rejected"
                     for row in passes if row not in estimated)
    false_scored = sum(row["techniqueIssued"] or row.get("drillIssued", False) for row in negatives)
    return {"passTiming": dict(counts), "estimatedPassContacts": len(estimated),
            "estimatedPassContactsInReference": sum(row.get("timingErrorSeconds") == 0 for row in estimated),
            "shotContactsInReference": sum(row.get("timingErrorFrames") == 0
                                           and row.get("outcome") != "contact_estimated" for row in shots),
            "estimatedShotContactsInReference": sum(row.get("timingErrorFrames") == 0
                                                    and row.get("outcome") == "contact_estimated" for row in shots),
            "shotPracticeMeasurements": sum(bool(row.get("practiceMeasurement")) for row in shots),
            "falseScoresOnControls": false_scored,
            "estimatedContactsOnControls": sum(row.get("outcome") == "contact_estimated" for row in negatives),
            "gatePassed": len(passes) == 10 and counts["correct"] >= 8 and false_scored == 0
            and all(row["status"] in {200, 422} for row in results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pass_manifest", type=Path)
    parser.add_argument("shot_manifest", type=Path)
    parser.add_argument("shot_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = []
        for result in pool.map(evaluate, build_cases(args.pass_manifest, args.shot_manifest, args.shot_root)):
            results.append(result)
            print(result["lab"], result["file"], result["status"], result.get("contactTimeSeconds"), flush=True)
    args.output.write_text(json.dumps({"summary": summarize(results), "cases": results}, indent=2) + "\n", encoding="utf-8")
    print(summarize(results), flush=True)


if __name__ == "__main__":
    main()
