"""Scoring reports (schema/report.schema.json): each report 0–100, a recipe's score the average
of its reports'. Distiller shows the same numbers; keep ReportScore in the app in step.

A measured report (Distiller timed the session's frames):
  performance  60 = 40 × min(average FPS, 60) / 60 + 20 × min(1% low, 45) / 45
  smoothness   20 = 20 × share of frames at 30 FPS or faster (the histogram's first six buckets)
  stability    10 = 10 unless it crashed
  rating       10 = 2 per star (0 to 5 stars)

An unmeasured report has only stability and rating, scaled from 20 to 100, so a game that
can't be measured (OpenGL) isn't held to 20 points; it's marked as not measured.

Ranking (which configuration to show first) also counts how many people reported it: `ranked`
is the average score pulled toward 50 as if it had RANK_WEIGHT extra reports of 50, so one
perfect report doesn't outrank hundreds of good ones, and the pull fades as reports come in.
The displayed score stays `rating`.
"""

from __future__ import annotations

import statistics

FPS_FULL = 60.0
LOW_FULL = 45.0
SMOOTH_BUCKETS = 6  # 120, 90, 60, 50, 40 and 30 fps or faster
RANK_PRIOR = 50.0
RANK_WEIGHT = 3


def report_score(report: dict) -> float:
    stability = 0.0 if report["crashed"] else 10.0
    rating = 2.0 * report["stars"]
    measured = report.get("measured")
    if not measured:
        return round((stability + rating) * 5, 1)
    performance = 40 * min(measured["fps_avg"], FPS_FULL) / FPS_FULL + 20 * min(measured["fps_1pct_low"], LOW_FULL) / LOW_FULL
    smoothness = 20 * min(100.0, sum(measured["histogram"][:SMOOTH_BUCKETS])) / 100
    return round(performance + smoothness + stability + rating, 1)


def ranked(scores: list[float]) -> float | None:
    """The scores' average pulled toward RANK_PRIOR by RANK_WEIGHT reports' worth."""
    if not scores:
        return None
    return round((RANK_PRIOR * RANK_WEIGHT + sum(scores)) / (RANK_WEIGHT + len(scores)), 1)


def summarize(reports: list[dict]) -> dict:
    """A recipe's (or game's) numbers: the average report score, the ranking number, average
    stars, how many reports and how many were measured, and the median of measured average
    frame rates."""
    if not reports:
        return {"reports": 0, "measured_reports": 0, "rating": None, "ranked": None, "stars": None, "median_fps": None}
    measured = [r["measured"]["fps_avg"] for r in reports if r.get("measured")]
    scores = [report_score(r) for r in reports]
    return {
        "reports": len(reports),
        "measured_reports": len(measured),
        "rating": round(statistics.mean(scores), 1),
        "ranked": ranked(scores),
        "stars": round(statistics.mean(r["stars"] for r in reports), 2),
        "median_fps": round(statistics.median(measured), 1) if measured else None,
    }
