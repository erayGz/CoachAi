"""Evaluate First Touch on locally stored videos with manually marked contact windows."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from math import isfinite
import mimetypes
from pathlib import Path
import sys

import cv2
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import _analyze_first_touch
from app.models import UploadedFileMetadata


def evaluate_clip(case: dict, root: Path, tolerance: float) -> dict:
    path = root / case["file"]
    reference = case["contactSeconds"]
    expected_foot = case.get("foot")
    result = {**case}
    try:
        upload = UploadedFileMetadata(filename=path.name, contentType=mimetypes.guess_type(path)[0] or "video/mp4",
                                      fileSizeBytes=path.stat().st_size)
        reception = _analyze_first_touch(str(path), upload)
    except OSError as error:
        return {**result, "assessment": "error", "detail": str(error)}
    except HTTPException as error:
        assessment = "error"
        if error.status_code == 422:
            assessment = "true_negative" if reference is None else "missed_contact"
        return {**result, "status": error.status_code, "assessment": assessment, "detail": error.detail}

    when = reception.contactTimeSeconds
    result.update(status=200, outcome=reception.outcome, predictedSeconds=when, predictedFoot=reception.receivingFoot)
    if reception.frameReview is not None:
        result["predictedFrame"] = reception.frameReview.contact.frameIndex
    if reference is None:
        return {**result, "assessment": "false_positive"}
    start, end = reference
    offset = round(when - min(max(when, start), end), 3)
    return {**result, "timingErrorSeconds": offset, "footMatches": expected_foot == reception.receivingFoot if expected_foot else None,
            "assessment": "correct_time" if abs(offset) <= tolerance else "wrong_time"}


def read_cases(manifest: Path) -> list[dict]:
    cases = json.loads(manifest.read_text(encoding="utf-8-sig"))["clips"]
    if not cases or len({case["file"] for case in cases}) != len(cases):
        raise ValueError("The manifest must contain unique clips.")
    for case in cases:
        reference = case["contactSeconds"]
        if reference is not None and (len(reference) != 2 or not all(isfinite(x) for x in reference)
                                      or not 0 <= reference[0] <= reference[1]):
            raise ValueError(f"Invalid contact interval for {case['file']}.")
        if case.get("foot") not in (None, "left", "right") or (reference is None and case.get("foot")):
            raise ValueError(f"Invalid receiving foot for {case['file']}.")
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("video_root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tolerance", type=float, default=0.1, help="Seconds outside the manual interval (default 0.1)")
    args = parser.parse_args()
    if not isfinite(args.tolerance) or args.tolerance < 0:
        parser.error("--tolerance must be a non-negative number of seconds")
    cases = read_cases(args.manifest)
    cv2.setNumThreads(1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = []
        for item in pool.map(lambda case: evaluate_clip(case, args.video_root, args.tolerance), cases):
            results.append(item)
            print(Path(item["file"]).name, item["assessment"], item.get("predictedSeconds"), flush=True)
    summary = dict(Counter(item["assessment"] for item in results))
    args.output.write_text(json.dumps({"toleranceSeconds": args.tolerance, "counts": summary, "clips": results}, indent=2) + "\n",
                           encoding="utf-8")
    print(summary, flush=True)
    return int(summary.get("error", 0) > 0)


if __name__ == "__main__":
    raise SystemExit(main())
