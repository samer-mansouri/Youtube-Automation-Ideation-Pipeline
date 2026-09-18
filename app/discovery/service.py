"""Feed discovery service orchestrating RSS/Atom ingestion, academic triage, and candidate persistence."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import HttpUrl

from app.config import get_settings
from app.discovery.academic_filter import AcademicFilter, AcademicFilterResult
from app.discovery.feed_client import (
    FeedClient,
    ParsedFeedEntry,
)
from app.models.base import generate_candidate_id
from app.models.candidate import Candidate, CandidateProvenance, CandidateScore, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.storage.db import DatabaseManager
from app.storage.models import ProviderCacheModel
from app.storage.repository import CandidateRepository

logger = logging.getLogger(__name__)


def _default_clock() -> datetime:
    return datetime.now(UTC)


@dataclass
class FeedConfig:
    """Configuration definition for a single registered RSS/Atom feed."""

    name: str
    url: str
    category: str
    enabled: bool = True
    source_type: str = "institutional_release"
    source_priority: int = 3
    is_academic: bool = False


@dataclass
class FeedDiscoveryRunResult:
    """Summary of a feed discovery execution run."""

    run_id: str
    total_feeds_processed: int
    candidates_discovered: int
    candidates_persisted: int
    provider_results: list[ProviderResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class FeedDiscoveryService:
    """Manages feed ingestion lifecycle, academic triage, caching, and persistence."""

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        feeds_config_path: Path | str | None = None,
        academic_filter: AcademicFilter | None = None,
        client: FeedClient | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.db_manager = db_manager
        settings = get_settings()
        self.feeds_config_path = Path(feeds_config_path or settings.RSS_CONFIG_PATH)
        self.academic_filter = academic_filter or AcademicFilter()
        self.client = client or FeedClient()
        self._clock = clock or _default_clock

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def load_feed_configs(self) -> list[FeedConfig]:
        """Load and validate feed definitions from YAML registry."""
        path = self.feeds_config_path
        # Fallback to config/feeds.yml if config/rss_feeds.yml is not found
        if not path.exists():
            alt_path = Path("config/feeds.yml")
            if alt_path.exists():
                path = alt_path
            else:
                raise FileNotFoundError(f"Feed registry not found at '{path}' or '{alt_path}'")

        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if not isinstance(data, dict) or "feeds" not in data:
            raise ValueError(f"Invalid feed registry format in '{path}': missing 'feeds' list")

        configs: list[FeedConfig] = []
        for raw in data["feeds"]:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name", "")).strip()
            url = str(raw.get("url", "")).strip()
            category = str(raw.get("category", "future_science")).strip()
            enabled = bool(raw.get("enabled", True))
            source_type = str(raw.get("source_type", "institutional_release")).strip()
            source_priority = int(raw.get("source_priority", 3))
            is_academic = bool(raw.get("is_academic", name.startswith("arxiv")))

            # Restrict to valid HTTP/HTTPS URLs
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                logger.warning("Skipping feed '%s' with invalid URL: %s", name, url)
                continue

            configs.append(
                FeedConfig(
                    name=name,
                    url=url,
                    category=category,
                    enabled=enabled,
                    source_type=source_type,
                    source_priority=source_priority,
                    is_academic=is_academic,
                )
            )

        return configs

    def discover(
        self,
        run_id: str | None = None,
        max_entries_per_feed: int = 20,
        lookback_days: int | None = None,
        feed_names: list[str] | None = None,
    ) -> FeedDiscoveryRunResult:
        """Run discovery over enabled feeds with conditional caching, triage, and failure isolation."""
        run_id = run_id or f"run_disc_{uuid.uuid4().hex[:12]}"
        now = self.current_time()
        feed_configs = self.load_feed_configs()

        if feed_names:
            target_names = {n.strip().lower() for n in feed_names}
            feed_configs = [f for f in feed_configs if f.name.lower() in target_names]
        else:
            feed_configs = [f for f in feed_configs if f.enabled]

        total_discovered = 0
        total_persisted = 0
        provider_results: list[ProviderResult] = []
        errors: list[str] = []

        cutoff_date = now - timedelta(days=lookback_days) if lookback_days else None

        for feed in feed_configs:
            etag, last_modified = self._get_cached_headers(feed.name)

            fetch_result = self.client.fetch_and_parse(
                feed_name=feed.name,
                url=feed.url,
                etag=etag,
                last_modified=last_modified,
            )

            # Record diagnostic provider result
            if fetch_result.status == "not_modified":
                provider_results.append(
                    ProviderResult(
                        provider_name=f"rss:{feed.name}",
                        status=ProviderStatusEnum.OK,
                        latency_ms=fetch_result.latency_ms,
                        items_count=0,
                        metadata={"feed": feed.name, "http_status": 304, "status": "not_modified"},
                    )
                )
                continue

            if fetch_result.status == "error":
                err_msg = fetch_result.error_message or "Unknown fetch error"
                errors.append(f"{feed.name}: {err_msg}")
                provider_results.append(
                    ProviderResult(
                        provider_name=f"rss:{feed.name}",
                        status=ProviderStatusEnum.FAILED,
                        latency_ms=fetch_result.latency_ms,
                        items_count=0,
                        error_message=err_msg,
                        metadata={"feed": feed.name, "http_status": fetch_result.http_status},
                    )
                )
                continue

            # Update cached ETag / Last-Modified
            if fetch_result.etag or fetch_result.last_modified:
                self._update_cached_headers(
                    feed.name, fetch_result.etag, fetch_result.last_modified
                )

            # Ingest and triage entries
            valid_entries = 0
            for entry in fetch_result.entries:
                if valid_entries >= max_entries_per_feed:
                    break

                # Apply lookback filter: missing publication dates remain eligible
                if cutoff_date and entry.published_at and entry.published_at < cutoff_date:
                    continue

                total_discovered += 1
                candidate = self._process_entry(feed, entry, now)

                if candidate and self.db_manager:
                    try:
                        with self.db_manager.session() as session:
                            repo = CandidateRepository(session)
                            raw_sighting = {
                                "feed_name": feed.name,
                                "source_type": feed.source_type,
                                "source_priority": feed.source_priority,
                                "entry_id": entry.entry_id,
                            }
                            repo.upsert_candidate(candidate, raw_sighting=raw_sighting)
                        total_persisted += 1
                    except Exception as exc:
                        logger.error("Failed to persist candidate %s: %s", candidate.id, exc)
                        errors.append(f"Persistence error for {candidate.id}: {exc}")

                valid_entries += 1

            provider_results.append(
                ProviderResult(
                    provider_name=f"rss:{feed.name}",
                    status=ProviderStatusEnum.OK,
                    latency_ms=fetch_result.latency_ms,
                    items_count=valid_entries,
                    metadata={"feed": feed.name, "entries_parsed": len(fetch_result.entries)},
                )
            )

        return FeedDiscoveryRunResult(
            run_id=run_id,
            total_feeds_processed=len(feed_configs),
            candidates_discovered=total_discovered,
            candidates_persisted=total_persisted,
            provider_results=provider_results,
            errors=errors,
        )

    def _process_entry(
        self,
        feed: FeedConfig,
        entry: ParsedFeedEntry,
        timestamp: datetime,
    ) -> Candidate | None:
        """Apply academic triage, compute deterministic ID, and construct domain Candidate."""
        try:
            # Validate URL
            canonical_url = HttpUrl(entry.link)
        except Exception:
            return None

        # Evaluate academic triage
        filter_result: AcademicFilterResult = self.academic_filter.evaluate(
            title=entry.title,
            summary=entry.summary,
            source_name=feed.name,
            is_academic=feed.is_academic,
        )

        cand_id = generate_candidate_id(entry.link)

        # Base preliminary score: 50.0 adjusted by triage modifier, bounded [0, 100]
        base_score = 50.0
        adjusted_score = max(0.0, min(100.0, base_score + filter_result.score_modifier))

        status = ProcessingStatus.DISCOVERED
        rejection_reason = None

        if filter_result.decision == "promoted":
            status = ProcessingStatus.TRIAGED
        elif filter_result.decision == "rejected":
            status = ProcessingStatus.REJECTED
            rejection_reason = filter_result.reason

        score_details = CandidateScore(
            novelty=adjusted_score if filter_result.matched_positive else None,
            scientific_depth=adjusted_score if feed.is_academic else None,
            composite_score=adjusted_score,
            score_explanations={"academic_filter": filter_result.reason},
        )

        provenance = [
            CandidateProvenance(
                provider_name="rss",
                provider_item_id=entry.entry_id,
                retrieved_at=timestamp,
                raw_metadata={
                    "feed_name": feed.name,
                    "source_type": feed.source_type,
                    "source_priority": feed.source_priority,
                    "academic_filter": filter_result.to_dict(),
                },
            )
        ]

        return Candidate(
            id=cand_id,
            provider="rss",
            source=feed.name,
            canonical_url=canonical_url,
            title=entry.title,
            summary=entry.summary,
            category=feed.category,
            status=status,
            published_at=entry.published_at,
            retrieved_at=timestamp,
            preliminary_score=adjusted_score,
            enriched_score=None,
            score_details=score_details,
            rejection_reason=rejection_reason,
            provenance=provenance,
        )

    def _get_cached_headers(self, feed_name: str) -> tuple[str | None, str | None]:
        """Retrieve stored ETag and Last-Modified headers for a feed."""
        if not self.db_manager:
            return None, None
        try:
            with self.db_manager.session() as session:
                cache_key = f"feed_cache_{feed_name}"
                record = session.get(ProviderCacheModel, cache_key)
                if record and record.cache_identity_json:
                    import json

                    meta = json.loads(record.cache_identity_json)
                    return meta.get("etag"), meta.get("last_modified")
        except Exception:
            pass
        return None, None

    def _update_cached_headers(
        self,
        feed_name: str,
        etag: str | None,
        last_modified: str | None,
    ) -> None:
        """Store ETag and Last-Modified headers for conditional caching."""
        if not self.db_manager or (not etag and not last_modified):
            return
        try:
            with self.db_manager.session() as session:
                import json

                cache_key = f"feed_cache_{feed_name}"
                now = self.current_time()
                identity_json = json.dumps({"etag": etag, "last_modified": last_modified})

                existing = session.get(ProviderCacheModel, cache_key)
                if existing:
                    existing.cache_identity_json = identity_json
                    existing.fetched_at = now
                    existing.expires_at = now + timedelta(days=7)
                else:
                    record = ProviderCacheModel(
                        cache_key=cache_key,
                        provider="rss",
                        query_hash=feed_name,
                        cache_identity_json=identity_json,
                        response_data_json="{}",
                        fetched_at=now,
                        expires_at=now + timedelta(days=7),
                    )
                    session.add(record)
        except Exception as exc:
            logger.debug("Failed to store feed cache headers: %s", exc)

    def ingest_fixtures(
        self,
        fixture_files: list[tuple[str, Path, str, bool]],
        run_id: str | None = None,
    ) -> FeedDiscoveryRunResult:
        """Ingest feed bytes directly from offline XML fixtures without any network activity.

        fixture_files: list of tuples (feed_name, file_path, category, is_academic)
        """
        run_id = run_id or f"run_fix_{uuid.uuid4().hex[:12]}"
        now = self.current_time()
        total_discovered = 0
        total_persisted = 0
        provider_results: list[ProviderResult] = []
        errors: list[str] = []

        import feedparser

        for feed_name, file_path, category, is_academic in fixture_files:
            if not file_path.exists():
                errors.append(f"Fixture file not found: {file_path}")
                continue

            with open(file_path, "rb") as f:
                content_bytes = f.read()

            parsed = feedparser.parse(content_bytes)
            entries = self.client._normalize_entries(parsed.entries)

            feed_config = FeedConfig(
                name=feed_name,
                url=f"https://fixtures.local/{feed_name}.xml",
                category=category,
                enabled=True,
                source_type="preprint" if is_academic else "institutional_release",
                source_priority=1,
                is_academic=is_academic,
            )

            valid_entries = 0
            for entry in entries:
                total_discovered += 1
                candidate = self._process_entry(feed_config, entry, now)
                if candidate and self.db_manager:
                    with self.db_manager.session() as session:
                        repo = CandidateRepository(session)
                        raw_sighting = {
                            "feed_name": feed_name,
                            "fixture_file": str(file_path.name),
                            "is_academic": is_academic,
                        }
                        repo.upsert_candidate(candidate, raw_sighting=raw_sighting)
                    total_persisted += 1
                valid_entries += 1

            provider_results.append(
                ProviderResult(
                    provider_name=f"rss_fixture:{feed_name}",
                    status=ProviderStatusEnum.OK,
                    latency_ms=0.0,
                    items_count=valid_entries,
                    metadata={"fixture": file_path.name, "entries_parsed": len(entries)},
                )
            )

        return FeedDiscoveryRunResult(
            run_id=run_id,
            total_feeds_processed=len(fixture_files),
            candidates_discovered=total_discovered,
            candidates_persisted=total_persisted,
            provider_results=provider_results,
            errors=errors,
        )

    def check_feed_health(self, live: bool = False) -> list[dict[str, Any]]:
        """Validate configured feeds. Offline format validation by default; live HTTP check requires explicit opt-in."""
        configs = self.load_feed_configs()
        results: list[dict[str, Any]] = []

        now = self.current_time().isoformat()

        for feed in configs:
            report: dict[str, Any] = {
                "name": feed.name,
                "url": feed.url,
                "category": feed.category,
                "enabled": feed.enabled,
                "is_academic": feed.is_academic,
                "checked_at": now,
                "is_live_check": live,
            }

            parsed = urlparse(feed.url)
            is_valid_format = parsed.scheme in ("http", "https") and bool(parsed.netloc)
            report["format_valid"] = is_valid_format

            if not is_valid_format:
                report["status"] = "invalid_url_format"
                report["accessible"] = False
                results.append(report)
                continue

            if not live:
                report["status"] = "offline_validated"
                report["accessible"] = True
                results.append(report)
                continue

            # Live opt-in check (strictly requires live=True)
            try:
                client = self.client._get_client()
                try:
                    resp = client.head(feed.url, headers={"User-Agent": self.client.user_agent})
                    # Some servers return 405 for HEAD, fall back to GET
                    if resp.status_code == 405:
                        resp = client.get(feed.url, headers={"User-Agent": self.client.user_agent})
                    report["http_status"] = resp.status_code
                    report["accessible"] = resp.status_code < 400
                    report["etag_supported"] = bool(resp.headers.get("etag"))
                    report["status"] = (
                        "healthy" if resp.status_code < 400 else f"http_{resp.status_code}"
                    )
                finally:
                    if self.client._external_client is None:
                        client.close()
            except Exception as exc:
                report["status"] = f"error_{type(exc).__name__}"
                report["accessible"] = False
                report["error"] = str(exc)

            results.append(report)

        return results
