"""Discovery orchestrator uniting RSS, NASA, and search leads with explainable ranking.

Handles candidate ingestion, conservative URL normalization, exact deduplication,
pillar relevance filtering, local 0-100 heuristic scoring, frozen top-5 shortlist
boundary, and optional YouTube public comparison enrichment.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.config import Settings, get_settings
from app.discovery.academic_filter import AcademicFilter
from app.discovery.deduplication import DuplicateDetector
from app.discovery.feed_client import FeedClient
from app.discovery.normalization import normalize_candidate_sighting
from app.discovery.relevance import RelevanceFilter
from app.discovery.scoring import CandidateScorer, rank_candidates
from app.discovery.service import FeedDiscoveryService
from app.models.candidate import Candidate, OriginMode, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.models.duplicate import (
    ConceptComparisonInput,
    DuplicateDecision,
    HistoryState,
)
from app.models.youtube import YouTubeEnrichmentResult
from app.providers.nasa import NasaClient
from app.providers.search_clients import WebSearchService
from app.providers.youtube import YouTubeEnrichmentService
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository, ShortlistRepository

logger = logging.getLogger(__name__)


def _default_clock() -> datetime:
    return datetime.now(UTC)


@dataclass
class DiscoverySummary:
    """Structured result of a discovery and ranking orchestration run."""

    run_id: str
    snapshot_id: str | None
    total_discovered: int
    total_eligible: int
    total_rejected: int
    shortlist: list[Candidate]
    outside_candidates: list[Candidate]
    rejected_candidates: list[Candidate]
    origin_mode: OriginMode = OriginMode.LIVE
    duplicate_decisions: list[DuplicateDecision] = field(default_factory=list)
    enrichment_results: list[YouTubeEnrichmentResult] = field(default_factory=list)
    provider_results: list[ProviderResult] = field(default_factory=list)
    source_concentration: dict[str, int] = field(default_factory=dict)
    topic_concentration: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def select_diverse_shortlist(
    ranked_candidates: list[Candidate],
    target_count: int,
    score_tolerance: float = 5.0,
) -> list[Candidate]:
    """Select a diverse shortlist from ranked candidates without artificial topic misclassification.

    When candidates are equally eligible (scores within score_tolerance), prefer diversity
    across sources and topic categories rather than concentrating on a single source or topic.
    If score differences exceed score_tolerance, editorial merit takes precedence.
    """
    if len(ranked_candidates) <= target_count:
        return list(ranked_candidates)

    selected: list[Candidate] = []
    remaining = list(ranked_candidates)
    source_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}

    while remaining and len(selected) < target_count:
        best_candidate = remaining[0]
        best_score = (
            best_candidate.enriched_score
            if best_candidate.enriched_score is not None
            else (best_candidate.preliminary_score or 0.0)
        )

        # Identify candidate band within score_tolerance of the top remaining candidate
        band = [
            c
            for c in remaining
            if abs(
                (c.enriched_score if c.enriched_score is not None else (c.preliminary_score or 0.0))
                - best_score
            )
            <= score_tolerance
        ]

        if len(band) == 1:
            chosen = band[0]
        else:
            # Multi-candidate band within tolerance: select candidate that minimizes source/category concentration
            def diversity_penalty(c: Candidate) -> tuple[int, int, float]:
                s_key = (c.source or c.provider or "unknown").lower()
                cat_key = (c.category or "general").lower()
                s_count = source_counts.get(s_key, 0)
                cat_count = category_counts.get(cat_key, 0)
                c_score = (
                    c.enriched_score
                    if c.enriched_score is not None
                    else (c.preliminary_score or 0.0)
                )
                return (s_count + cat_count, s_count, -c_score)

            band.sort(key=diversity_penalty)
            chosen = band[0]

        selected.append(chosen)
        remaining.remove(chosen)

        s_key = (chosen.source or chosen.provider or "unknown").lower()
        cat_key = (chosen.category or "general").lower()
        source_counts[s_key] = source_counts.get(s_key, 0) + 1
        category_counts[cat_key] = category_counts.get(cat_key, 0) + 1

    return selected


class DiscoveryOrchestrator:
    """Coordinates end-to-end candidate discovery, normalization, filtering, and ranking."""

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        feed_service: FeedDiscoveryService | None = None,
        nasa_client: NasaClient | None = None,
        search_service: WebSearchService | None = None,
        youtube_service: YouTubeEnrichmentService | None = None,
        relevance_filter: RelevanceFilter | None = None,
        scorer: CandidateScorer | None = None,
        duplicate_detector: DuplicateDetector | None = None,
        settings: Settings | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.db_manager = db_manager
        self._settings = settings
        self._clock = clock or _default_clock
        self.feed_service = feed_service or FeedDiscoveryService(
            db_manager=db_manager, clock=self._clock
        )
        self.nasa_client = nasa_client
        self.search_service = search_service
        self.youtube_service = youtube_service
        self.relevance_filter = relevance_filter or RelevanceFilter()
        self.scorer = scorer or CandidateScorer()
        self.duplicate_detector = duplicate_detector or DuplicateDetector(
            db_manager=db_manager,
            settings=self.settings,
            clock=self._clock,
        )

    @property
    def settings(self) -> Settings:
        return self._settings or get_settings()

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def discover(
        self,
        run_id: str | None = None,
        live: bool = False,
        use_fixtures: bool = False,
        lookback_days: int | None = None,
        enrich: bool = False,
        max_results: int = 50,
        pool_size: int | None = None,
        fixture_dir: Path | None = None,
    ) -> DiscoverySummary:
        """Execute discovery workflow with isolated failures and explainable ranking."""
        active_run_id = run_id or f"run_disc_{uuid.uuid4().hex[:12]}"
        now = self.current_time()
        provider_results: list[ProviderResult] = []
        errors: list[str] = []

        raw_candidates: list[Candidate] = []

        # 1. Candidate Ingestion: Fixture vs Live
        if not live or use_fixtures:
            fixture_candidates = self.load_offline_fixtures(fixture_dir=fixture_dir)
            raw_candidates.extend(fixture_candidates)
            provider_results.append(
                ProviderResult(
                    provider_name="offline_fixtures",
                    status=ProviderStatusEnum.OK,
                    items_count=len(fixture_candidates),
                    metadata={"source": "tests/fixtures"},
                )
            )
        else:
            # A. RSS Ingestion
            try:
                feed_res = self.feed_service.discover(
                    run_id=active_run_id,
                    lookback_days=lookback_days,
                )
                provider_results.extend(feed_res.provider_results)
                errors.extend(feed_res.errors)

                # Load persisted candidates from DB if available
                if self.db_manager:
                    with self.db_manager.session() as session:
                        repo = CandidateRepository(session)
                        db_cands = repo.list_by_status(ProcessingStatus.DISCOVERED)
                        for cm in db_cands:
                            raw_candidates.append(repo._to_domain_candidate(cm))
            except Exception as exc:
                err = f"Feed discovery failed: {exc}"
                logger.error(err)
                errors.append(err)
                provider_results.append(
                    ProviderResult(
                        provider_name="rss",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_message=err,
                    )
                )

            # B. NASA Ingestion (Optional)
            if self.nasa_client is not None and self.settings.NASA_ENABLED:
                try:
                    nasa_res = self.nasa_client.discover(lookback_days=lookback_days)
                    if nasa_res.provider_result:
                        provider_results.append(nasa_res.provider_result)
                    raw_candidates.extend(nasa_res.candidates)
                except Exception as exc:
                    err = f"NASA discovery failed: {exc}"
                    logger.warning(err)
                    errors.append(err)
                    provider_results.append(
                        ProviderResult(
                            provider_name="nasa",
                            status=ProviderStatusEnum.FAILED,
                            items_count=0,
                            error_message=err,
                        )
                    )

        # 2. Exact URL Deduplication & Provenance Sighting Merging
        deduped_candidates = self.deduplicate_exact_candidates(raw_candidates)

        # 3. Near-Duplicate Evaluation & Historical Collision Check
        candidates, duplicate_decisions = self.deduplicate_near_candidates(deduped_candidates)

        total_discovered = len(candidates)

        # 4. Relevance Filtering (Enforce 3 pillars, exclude politics/celebrity/clickbait)
        eligible, rejected = self.relevance_filter.filter_candidates(candidates)

        # Persist rejected candidates for auditability
        if self.db_manager and rejected:
            try:
                with self.db_manager.session() as session:
                    repo = CandidateRepository(session)
                    for r_cand in rejected:
                        repo.upsert_candidate(r_cand)
            except Exception as exc:
                errors.append(f"Failed to persist rejected candidates: {exc}")

        # 5. Local Heuristic Scoring & Preliminary Ranking
        for candidate in eligible:
            self.scorer.score_candidate(candidate, signals=None, now=now)
            candidate.status = ProcessingStatus.TRIAGED
            if self.db_manager:
                try:
                    with self.db_manager.session() as session:
                        repo = CandidateRepository(session)
                        repo.upsert_candidate(candidate)
                except Exception as exc:
                    errors.append(f"Failed to upsert scored candidate {candidate.id}: {exc}")

        # Stable tie-breaking ranking
        ranked_eligible = rank_candidates(eligible, enriched=False)

        # 6. Optional YouTube Public Metadata Enrichment (ONLY for top candidates up to YOUTUBE_ENRICH_TOP_N)
        enrichment_results: list[YouTubeEnrichmentResult] = []
        if enrich and ranked_eligible and self.youtube_service is not None:
            try:
                (
                    ranked_eligible,
                    enrich_res_list,
                    yt_provider_res,
                ) = self.youtube_service.enrich_shortlist(
                    candidates=ranked_eligible,
                    run_id=active_run_id,
                )
                if yt_provider_res:
                    provider_results.append(yt_provider_res)
                enrichment_results.extend(enrich_res_list)

                # Re-score enriched shortlist candidates using Prompt 09 explainable formula
                for res in enrich_res_list:
                    matched = next((c for c in ranked_eligible if c.id == res.candidate_id), None)
                    if matched and res.signals and res.signals.valid_views_count > 0:
                        self.scorer.score_candidate(matched, signals=res.signals, now=now)

            except Exception as exc:
                err = f"YouTube enrichment failed: {exc}"
                logger.error(err)
                errors.append(err)
                provider_results.append(
                    ProviderResult(
                        provider_name="youtube",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_message=err,
                    )
                )

        # 7. Shortlist Boundary & Diversity-Aware Selection
        top_n = pool_size if pool_size is not None else self.settings.YOUTUBE_ENRICH_TOP_N
        if enrich:
            top_slice = ranked_eligible[:top_n]
            outside_candidates = ranked_eligible[top_n:]
            shortlist = rank_candidates(top_slice, enriched=True)
        else:
            top_slice = select_diverse_shortlist(ranked_eligible, target_count=top_n)
            selected_ids = {c.id for c in top_slice}
            outside_candidates = [c for c in ranked_eligible if c.id not in selected_ids]
            shortlist = rank_candidates(top_slice, enriched=False)

        for cand in shortlist:
            cand.status = ProcessingStatus.SHORTLISTED

        # Compute source and topic concentration
        source_concentration: dict[str, int] = {}
        topic_concentration: dict[str, int] = {}
        for c in shortlist:
            s_key = (c.source or c.provider or "unknown").lower()
            t_key = (c.category or "general").lower()
            source_concentration[s_key] = source_concentration.get(s_key, 0) + 1
            topic_concentration[t_key] = topic_concentration.get(t_key, 0) + 1

        # 8. Persist Shortlist Snapshot
        snapshot_id = None
        if self.db_manager and shortlist:
            try:
                with self.db_manager.session() as session:
                    shortlist_repo = ShortlistRepository(session)
                    cand_repo = CandidateRepository(session)

                    # Update candidates with final statuses and scores
                    for cand in shortlist + outside_candidates:
                        cand_repo.upsert_candidate(cand)

                    config_meta = {
                        "run_id": active_run_id,
                        "top_n": len(shortlist),
                        "total_eligible": len(ranked_eligible),
                        "total_rejected": len(rejected),
                        "enriched": enrich,
                        "timestamp": now.isoformat(),
                    }
                    snapshot = shortlist_repo.save_snapshot(
                        ranked_candidate_ids=[c.id for c in shortlist],
                        configuration=config_meta,
                        scoring_version="1.0",
                    )
                    snapshot_id = snapshot.id
            except Exception as exc:
                errors.append(f"Failed to persist shortlist snapshot: {exc}")

        run_origin_mode = (
            OriginMode.MIXED
            if (use_fixtures and live)
            else (OriginMode.FIXTURE if use_fixtures else OriginMode.LIVE)
        )
        return DiscoverySummary(
            run_id=active_run_id,
            snapshot_id=snapshot_id,
            total_discovered=total_discovered,
            total_eligible=len(eligible),
            total_rejected=len(rejected),
            shortlist=shortlist,
            outside_candidates=outside_candidates,
            rejected_candidates=rejected,
            origin_mode=run_origin_mode,
            duplicate_decisions=duplicate_decisions,
            enrichment_results=enrichment_results,
            provider_results=provider_results,
            source_concentration=source_concentration,
            topic_concentration=topic_concentration,
            errors=errors,
        )

    def deduplicate_exact_candidates(self, candidates: list[Candidate]) -> list[Candidate]:
        """Merge exact duplicate candidate sightings based on deterministic candidate ID."""
        by_id: dict[str, Candidate] = {}

        for cand in candidates:
            if cand.id in by_id:
                existing = by_id[cand.id]
                # Merge provenance sightings
                existing_prov_signatures = {
                    (p.provider_name, p.provider_item_id) for p in existing.provenance
                }
                for prov in cand.provenance:
                    sig = (prov.provider_name, prov.provider_item_id)
                    if sig not in existing_prov_signatures:
                        existing.provenance.append(prov)
                        existing_prov_signatures.add(sig)

                # Prefer longer or richer summary
                if len(cand.summary or "") > len(existing.summary or ""):
                    existing.summary = cand.summary
            else:
                by_id[cand.id] = cand

        return list(by_id.values())

    def deduplicate_near_candidates(
        self, candidates: list[Candidate]
    ) -> tuple[list[Candidate], list[DuplicateDecision]]:
        """Evaluate candidates using lexical shingle overlap and historical project matching."""
        unique, duplicates, decisions = self.duplicate_detector.process_candidate_batch(candidates)
        if self.settings.DEDUPLICATION_ACTION == "skip":
            for dup in duplicates:
                dup.status = ProcessingStatus.REJECTED
                dup.rejection_reason = "Excluded by duplicate detection."
            return unique, decisions
        return candidates, decisions

    def evaluate_concept(
        self,
        concept_a: ConceptComparisonInput,
        concept_b: ConceptComparisonInput,
        matched_id: str | None = None,
        candidate_id: str = "concept_eval",
        history_state: HistoryState = HistoryState.NONE,
    ) -> DuplicateDecision:
        """Evaluate two concepts using topic, central claim, angle, and payoff.

        Exposed for Stage 14 package validation.
        """
        return self.duplicate_detector.evaluate_concept_pair(
            concept_a=concept_a,
            concept_b=concept_b,
            matched_id=matched_id,
            candidate_id=candidate_id,
            history_state=history_state,
        )

    def load_offline_fixtures(self, fixture_dir: Path | None = None) -> list[Candidate]:
        """Load and normalize candidate records from local fixture files for offline use."""
        candidates: list[Candidate] = []
        base_dir = fixture_dir or Path("tests/fixtures")
        feed_client = FeedClient()
        acad_filter = AcademicFilter()

        # 1. Ingest RSS/Atom fixtures
        feeds_dir = base_dir / "feeds"
        if feeds_dir.exists():
            import feedparser

            for xml_file in sorted(feeds_dir.glob("*.xml")):
                try:
                    with open(xml_file, "rb") as f:
                        raw_bytes = f.read()

                    feed_name = xml_file.stem
                    is_academic = "arxiv" in feed_name.lower()
                    parsed = feedparser.parse(raw_bytes)
                    entries = feed_client._normalize_entries(parsed.entries)

                    for entry in entries:
                        # Evaluate academic filter if feed is academic
                        academic_triage = None
                        if is_academic:
                            eval_res = acad_filter.evaluate(
                                title=entry.title,
                                summary=entry.summary,
                                source_name=feed_name,
                                is_academic=True,
                            )
                            academic_triage = {
                                "passed": eval_res.decision != "rejected",
                                "decision": eval_res.decision,
                                "reason": eval_res.reason,
                                "score_modifier": eval_res.score_modifier,
                            }

                        cand = normalize_candidate_sighting(
                            title=entry.title,
                            url=entry.link,
                            summary=entry.summary,
                            provider="rss",
                            source=feed_name,
                            category="space" if "astro" in feed_name else "future_science",
                            published_at=entry.published_at,
                            retrieved_at=self.current_time(),
                            raw_metadata={"fixture_file": xml_file.name},
                            academic_triage=academic_triage,
                        )
                        candidates.append(cand)
                except Exception as exc:
                    logger.warning("Could not load feed fixture %s: %s", xml_file, exc)

        # 2. Ingest NASA APOD JSON fixture
        nasa_fixture = base_dir / "nasa" / "apod_sample.json"
        if nasa_fixture.exists():
            try:
                with open(nasa_fixture, encoding="utf-8") as f:
                    apod_data = json.load(f)

                if isinstance(apod_data, list):
                    for item in apod_data:
                        title = item.get("title", "")
                        url = item.get("hdurl") or item.get("url", "")
                        explanation = item.get("explanation", "")
                        pub_date = None
                        if item.get("date"):
                            try:
                                pub_date = datetime.strptime(item["date"], "%Y-%m-%d").replace(
                                    tzinfo=UTC
                                )
                            except ValueError:
                                pass

                        if title and url:
                            cand = normalize_candidate_sighting(
                                title=title,
                                url=url,
                                summary=explanation,
                                provider="nasa_apod",
                                source="nasa_apod",
                                category="space",
                                published_at=pub_date,
                                retrieved_at=self.current_time(),
                                raw_metadata={"fixture_file": "apod_sample.json", **item},
                            )
                            candidates.append(cand)
            except Exception as exc:
                logger.warning("Could not load NASA fixture %s: %s", nasa_fixture, exc)

        # 3. Ensure offline test pool has >= min_count deterministic fixture candidates
        now = self.current_time()
        topics = [
            (
                "JWST Direct Imaging of Earth-like Exoplanet Atmosphere",
                "Infrared spectrograph reveals water vapor and methane biosignatures in habitable zone orbit.",
            ),
            (
                "Net Energy Gain Breakthrough at National Ignition Facility",
                "Laser compression triggers sustained deuterium-tritium fusion reaction exceeding Q-factor threshold.",
            ),
            (
                "Ambient Temperature Ambient Pressure Superconductor Synthesis",
                "Modified lead-apatite crystal lattice exhibits zero electrical resistance and Meissner levitation at room temperature.",
            ),
            (
                "Quantum Gravimeter Maps Subterranean Magma Chambers",
                "Atom interferometry sensor measures minute gravitational field shifts to forecast volcanic eruptions.",
            ),
            (
                "Parker Solar Probe Enters Outer Solar Corona Plasma",
                "Heat shield withstands two million degree plasma stream during close perihelion passage.",
            ),
            (
                "Cortical Neural Interface Restores High Speed Speech Typing",
                "High-density microelectrode array decodes motor cortex signals into 150 words per minute text output.",
            ),
            (
                "CRISPR Gene Drive Eliminates Vector Disease Population",
                "Self-propagating genetic alteration suppresses mosquito reproduction across island field trial.",
            ),
            (
                "Subsurface Liquid Water Reservoir Detected under Martian Pole",
                "Orbital radar sounding confirms persistent sub-glacial brine lake beneath south polar ice cap.",
            ),
            (
                "Graphene Ribbon Field Effect Transistor Reaches Sub-Nanometer Gate",
                "Ballistic electron transport enables 100 gigahertz logic switching at room temperature.",
            ),
            (
                "IceCube Neutrino Observatory Detects Galactic Core Jet",
                "High-energy astrophysical neutrino event traced directly to relativistic jet of active supermassive black hole.",
            ),
            (
                "Deep Sea Hydrothermal Vent Ecosystem Thrives on Radiolysis",
                "Chemoautotrophic bacteria utilize gamma radiation from crustal uranium deposits for metabolic energy.",
            ),
            (
                "Axion Dark Matter Search Constraints Narrowed by Cavity Haloscope",
                "Superconducting microwave resonator rules out benchmark axion mass range with high sensitivity.",
            ),
            (
                "LIGO Third Generation Detector Detects Intermediate Mass Black Hole",
                "Gravitational wave strain signal captures collision of 150 solar mass stellar black hole merger.",
            ),
            (
                "Photonic Quantum Computer Solves Boson Sampling Benchmark",
                "Integrated optical circuit demonstrates quantum computational supremacy over classical supercomputers.",
            ),
            (
                "Thorium Molten Salt Reactor Completes Continuous Power Test",
                "Passive safety liquid fluoride reactor operates for 100 days without high pressure containment.",
            ),
            (
                "Cold Anti-Hydrogen Trapping Enables Precision Spectroscopy",
                "Penning-Trap constraint permits optical laser measurement of 1S-2S transition in antimatter.",
            ),
            (
                "Artificial Synthetic Ribosome Synthesizes Unnatural Polymer",
                "Modified cellular translation machinery constructs non-biological peptide chains with D-amino acids.",
            ),
            (
                "Autonomous Interstellar Probe Concept Selected for Laser Sail Array",
                "Gigawatt phased array ground laser accelerates gram-scale probe to twenty percent light speed.",
            ),
            (
                "Ultra High Energy Cosmic Ray Source Localized to Starburst Galaxy",
                "Surface detector array measures 100 EeV proton arrival direction matching nearby galactic outflow.",
            ),
            (
                "Solid State Lithium Metal Battery Achieves Double Energy Density",
                "Inorganic sulfide electrolyte prevents dendrite formation through 1000 fast charge cycles.",
            ),
            (
                "Optical Lattice Atomic Clock Reaches Fractional Frequency Uncertainty",
                "Strontium ion clock demonstrates time dilation precision sensitive to millimeter elevation changes.",
            ),
            (
                "Maglev Hyperloop Capsule Achieves Subsonic Vacuum Speed",
                "Linear induction motor propels evacuated tube vehicle past 600 kilometers per hour in tunnel test.",
            ),
            (
                "Carbon Nanotube Tether Tensile Strength Breakthrough",
                "Macroscopic single-walled nanotube fiber achieves 100 gigapascals ultimate tensile capacity for space elevator.",
            ),
            (
                "Perovskite Silicon Tandem Solar Cell Exceeds Efficiency Record",
                "Monolithic dual-junction photovoltaic cell converts over 33 percent of solar spectrum into electricity.",
            ),
            (
                "Deep Mind AlphaFold Predicts Complex Protein Assembly Dynamic",
                "Neural network models transient macromolecular interactions across entire cellular proteome.",
            ),
            (
                "Solid Oxide Electrolyzer Produces Green Hydrogen at Scale",
                "High temperature steam electrolysis achieves 90 percent electrical energy conversion efficiency.",
            ),
            (
                "Solid State Quantum Memory Stores Entangled Photons",
                "Rare-earth ion doped crystal preserves quantum state coherence for over one hour.",
            ),
            (
                "Bi-Layer Graphene Superlattice Exhibits Topological Insulator State",
                "Twisted magic angle carbon sheets exhibit dissipationless edge transport without external magnetic field.",
            ),
            (
                "Extromophile Bacteria Engineered for Microplastic Bioremediation",
                "Enzymatic pathway breaks down polyethylene terephthalate into harmless organic monomers.",
            ),
            (
                "Lunar Water Ice Extraction Test Bed Operational at South Pole",
                "Thermal mining rover extracts 10 kilograms of pure water ice from permanently shadowed crater soil.",
            ),
            (
                "Neuromorphic Spiking Chip Executes Real-Time Robotics Vision",
                "Asynchronous event-driven silicon architecture processes visual motion with micro-watt power consumption.",
            ),
            (
                "Deep Space Optical Communication Sets Laser Bit Rate Record",
                "Deep space optical transceiver transmits 267 megabits per second from Mars orbital distance.",
            ),
            (
                "Synthetic Microtubule Network Drives Artificial Cell Motility",
                "Kinesin motor proteins self-assemble actin filaments into self-propelling synthetic lipid vesicle.",
            ),
            (
                "Bose-Einstein Condensate Created in Microgravity Space Station",
                "Sub-nanokelvin rubidium gas cloud demonstrates quantum wave expansion for record duration.",
            ),
            (
                "Magnet inertial Fusion Concept Achieves Megajoule Yield",
                "Pulsed magnetic field compresses magnetized plasma target inside liquid metal liner.",
            ),
            (
                "High Temperature Superconducting Magnet Reaches Field Strength Record",
                "REBCO tape coil generates 20 tesla magnetic field for compact tokamak fusion confinement.",
            ),
        ]

        for idx in range(len(candidates), max(len(candidates), len(topics) + len(candidates))):
            t_idx = idx % len(topics)
            title, summary = topics[t_idx]
            synth_cand = normalize_candidate_sighting(
                title=f"{title} #{idx:02d}",
                url=f"https://example.com/fixture/topic-{idx:02d}",
                summary=summary,
                provider="fixture_gen",
                source="deterministic_fixture_source",
                category="space",
                published_at=now,
                retrieved_at=now,
                raw_metadata={"synthetic_index": idx},
            )
            candidates.append(synth_cand)

        return candidates
