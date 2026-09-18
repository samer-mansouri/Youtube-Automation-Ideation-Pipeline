"""Public metrics parsing and transparent comparison signal calculation for YouTube metadata."""

from __future__ import annotations

import math
import re
import statistics
from datetime import datetime

from app.models.youtube import YouTubeComparisonSignals, YouTubeVideoMetadata

# Regex for ISO 8601 duration: e.g. PT1H2M30S, PT45S, P1DT2H, PT1M
ISO8601_DURATION_REGEX = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def parse_iso8601_duration(duration_str: str | None) -> int | None:
    """Parse an ISO 8601 duration string into total duration in seconds.

    Returns None if duration_str is None, empty, or unparseable.
    """
    if not duration_str or not isinstance(duration_str, str):
        return None

    duration_str = duration_str.strip().upper()
    match = ISO8601_DURATION_REGEX.match(duration_str)
    if not match:
        return None

    parts = match.groupdict()
    days = int(parts.get("days") or 0)
    hours = int(parts.get("hours") or 0)
    minutes = int(parts.get("minutes") or 0)
    seconds = int(parts.get("seconds") or 0)

    total_seconds = days * 86400 + hours * 3600 + minutes * 60 + seconds
    return total_seconds


def classify_short_heuristic(duration_seconds: int | None) -> bool | None:
    """Classify whether a video is heuristically a Short based solely on duration.

    CAUTION: A duration <= 60 seconds does NOT guarantee a video is a YouTube Short,
    nor does it verify a 9:16 vertical aspect ratio or Shorts feed placement.
    Returns None if duration is unknown.
    """
    if duration_seconds is None:
        return None
    return duration_seconds <= 60


def compute_comparison_signals(
    videos: list[YouTubeVideoMetadata],
    now: datetime,
    lookback_days: int = 90,
    min_age_days: float = 1.0,
) -> YouTubeComparisonSignals:
    """Compute transparent sampled comparison signals from a list of YouTube videos.

    Features include:
    - Median and log10-scaled view counts
    - Median lifetime views per day (lifetime-average rate, NOT current velocity)
    - Recent results count within lookback window
    - Channel diversity ratio
    - Outlier identification (IQR-based)
    - Identification of tiny-age videos using min_age_days denominator
    """
    sample_size = len(videos)
    if sample_size == 0:
        return YouTubeComparisonSignals(
            sample_size=0,
            valid_views_count=0,
            channel_diversity=0.0,
            limitations=[
                "Zero comparison videos found for this topic query.",
            ],
        )

    # 1. Inspect views and missing data
    videos_with_views: list[YouTubeVideoMetadata] = []
    missing_data_count = 0
    for v in videos:
        if v.view_count is not None:
            videos_with_views.append(v)
        else:
            missing_data_count += 1

    valid_views_count = len(videos_with_views)

    # 2. Identify outliers using IQR if sample size >= 4
    flagged_outliers_count = 0
    if valid_views_count >= 4:
        all_views = sorted(v.view_count for v in videos_with_views if v.view_count is not None)
        q1 = statistics.quantiles(all_views, n=4)[0]
        q3 = statistics.quantiles(all_views, n=4)[2]
        iqr = q3 - q1
        upper_bound = q3 + 1.5 * iqr

        for v in videos_with_views:
            if v.view_count is not None and v.view_count > upper_bound and iqr > 0:
                v.is_outlier = True
                flagged_outliers_count += 1

    # Non-outlier views for robust central tendency
    effective_videos = [v for v in videos_with_views if not v.is_outlier]
    if not effective_videos and videos_with_views:
        # If all were flagged, fallback to full valid set
        effective_videos = videos_with_views

    median_views: float | None = None
    log10_median_views: float | None = None
    if effective_videos:
        eff_views = [float(v.view_count) for v in effective_videos if v.view_count is not None]
        if eff_views:
            median_views = float(statistics.median(eff_views))
            log10_median_views = round(math.log10(max(0.0, median_views) + 1.0), 3)

    # 3. Views per day (lifetime-average rate)
    rates: list[float] = []
    tiny_age_count = 0
    recent_results_count = 0

    for v in videos:
        # Age calculation in days
        age_seconds = (now - v.published_at).total_seconds()
        age_days = max(0.0, age_seconds / 86400.0)

        # Recent count
        if age_days <= lookback_days:
            recent_results_count += 1

        # Tiny age flag
        if age_days < min_age_days:
            v.is_tiny_age = True
            tiny_age_count += 1

        # Rate calculation for non-outliers with views
        if v in effective_videos and v.view_count is not None:
            effective_age = max(age_days, min_age_days)
            rate = float(v.view_count) / effective_age
            rates.append(rate)

    median_lifetime_views_per_day: float | None = None
    if rates:
        median_lifetime_views_per_day = round(float(statistics.median(rates)), 2)

    # 4. Channel diversity
    unique_channels = {v.channel_id for v in videos if v.channel_id}
    channel_diversity = round(len(unique_channels) / sample_size, 3)

    # 5. Explicit limitations
    limitations = [
        f"Sample based on top {sample_size} search results for candidate query, not an exhaustive inventory.",
        "Relevance language filter does not guarantee English-only or globally representative results.",
        "Views per day is a lifetime-average rate, not current velocity (velocity requires repeated time-series snapshots).",
        "Public search results do not observe private YouTube analytics (retention, swipe-away rate, CTR, or subscriber distribution).",
        "Shorts heuristic is based strictly on duration <= 60s and does not verify 9:16 vertical ratio or Shorts feed inclusion.",
    ]
    if missing_data_count > 0:
        limitations.append(f"{missing_data_count} video(s) omitted public view statistics.")
    if flagged_outliers_count > 0:
        limitations.append(
            f"{flagged_outliers_count} viral outlier video(s) were flagged and excluded from median metrics."
        )
    if tiny_age_count > 0:
        limitations.append(
            f"{tiny_age_count} video(s) were younger than {min_age_days} day(s); minimum age denominator was applied to prevent rate explosion."
        )

    return YouTubeComparisonSignals(
        sample_size=sample_size,
        valid_views_count=valid_views_count,
        median_views=median_views,
        log10_median_views=log10_median_views,
        median_lifetime_views_per_day=median_lifetime_views_per_day,
        recent_results_count=recent_results_count,
        channel_diversity=channel_diversity,
        flagged_outliers_count=flagged_outliers_count,
        missing_data_count=missing_data_count,
        tiny_age_count=tiny_age_count,
        limitations=limitations,
    )
