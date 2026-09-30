"""Command-line interface for Future Science Shorts Ideation Engine.

All arguments, help formatting, and version reporting operate completely offline
without reading credentials, accessing databases, or contacting external networks.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import __version__

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Construct the command-line argument parser.

    Does not inspect environment variables, read secrets, initialize database connections,
    or perform network calls.
    """
    parent_parser = argparse.ArgumentParser(add_help=False)
    parent_parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose DEBUG logging output.",
    )
    parent_parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging level.",
    )
    parent_parser.add_argument(
        "--log-level",
        type=str,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Set logging verbosity level (default: INFO).",
    )

    parser = argparse.ArgumentParser(
        prog="python -m app",
        description=(
            "Future Science Shorts Ideation Engine - Local Python ideation engine "
            "for future science, space, and extreme engineering cinematic Shorts."
        ),
        parents=[parent_parser],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show program's version number and exit.",
    )

    subparsers = parser.add_subparsers(
        title="Commands",
        dest="command",
        description="Supported pipeline commands (implemented across stages 01-15)",
    )

    # 1. Health
    health_parser = subparsers.add_parser(
        "health",
        parents=[parent_parser],
        help="Check local environment, configuration, and optional live services.",
    )
    health_parser.add_argument(
        "--live", action="store_true", help="Probe live network endpoints (requires opt-in)."
    )
    health_parser.add_argument(
        "--provider",
        type=str,
        choices=["searxng", "nasa", "youtube", "tavily", "openai"],
        default=None,
        help="Target named provider for live health check.",
    )
    health_parser.add_argument(
        "--json", action="store_true", help="Output health report in machine-readable JSON format."
    )

    # 2. Demo
    demo_parser = subparsers.add_parser(
        "demo",
        parents=[parent_parser],
        help="Generate an offline demo production package using deterministic fixtures.",
    )
    demo_parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="Base directory for demo export (default: output).",
    )
    demo_parser.add_argument(
        "--json", action="store_true", help="Output demo summary in machine-readable JSON format."
    )

    # 3. Discover
    discover_parser = subparsers.add_parser(
        "discover",
        parents=[parent_parser],
        help="Discover candidate topics from feeds and run explainable ranking.",
    )
    discover_parser.add_argument(
        "--live", action="store_true", help="Query live discovery endpoints (requires opt-in)."
    )
    discover_parser.add_argument(
        "--fixtures", action="store_true", help="Ingest offline demo feeds from fixtures."
    )
    discover_parser.add_argument(
        "--enrich",
        action="store_true",
        default=False,
        help="Enrich frozen shortlist with YouTube comparison signals.",
    )
    discover_parser.add_argument(
        "--no-enrich",
        dest="enrich",
        action="store_false",
        help="Disable YouTube comparison enrichment.",
    )
    discover_parser.add_argument("--feed", type=str, help="Ingest from a specific named feed.")
    discover_parser.add_argument(
        "--health",
        action="store_true",
        help="Validate feed configurations and endpoint reachability.",
    )
    discover_parser.add_argument(
        "--nasa", action="store_true", help="Discover space candidates from NASA APOD."
    )
    discover_parser.add_argument(
        "--lookback-days", type=int, default=None, help="Lookback window in days for discovery."
    )

    # 4. Shortlist
    shortlist_parser = subparsers.add_parser(
        "shortlist",
        parents=[parent_parser],
        help="Display current ranked candidate shortlist (offline).",
    )
    shortlist_parser.add_argument(
        "--snapshot-id", type=str, default=None, help="Inspect a specific shortlist snapshot ID."
    )
    shortlist_parser.add_argument(
        "--json", action="store_true", help="Output shortlist in machine-readable JSON format."
    )

    # 5. Generate
    generate_parser = subparsers.add_parser(
        "generate",
        parents=[parent_parser],
        help="Generate production package for a candidate topic.",
    )
    gen_group = generate_parser.add_mutually_exclusive_group(required=True)
    gen_group.add_argument("--candidate-id", type=str, help="Candidate ID to generate for.")
    gen_group.add_argument("--rank", type=int, help="Rank on shortlist snapshot to generate for.")
    generate_parser.add_argument(
        "--snapshot-id",
        type=str,
        default=None,
        help="Specific shortlist snapshot ID for rank selection.",
    )
    generate_parser.add_argument(
        "--live", action="store_true", help="Perform live LLM generation with configured models."
    )
    generate_parser.add_argument(
        "--output-dir",
        type=str,
        default="output",
        help="Base directory for project export (default: output).",
    )
    generate_parser.add_argument(
        "--engine",
        choices=["legacy", "langgraph"],
        default="legacy",
        help="Workflow execution engine (default: legacy).",
    )
    generate_parser.add_argument(
        "--routing-mode",
        choices=["fixed", "agent"],
        default="fixed",
        help="Graph routing mode: fixed or agent (default: fixed).",
    )
    generate_parser.add_argument(
        "--json", action="store_true", help="Output generation summary in JSON format."
    )

    # 6. Validate
    validate_parser = subparsers.add_parser(
        "validate",
        parents=[parent_parser],
        help="Validate a generated production package directory.",
    )
    validate_parser.add_argument("path", help="Path to package directory to validate.")
    validate_parser.add_argument(
        "--refresh-sources",
        action="store_true",
        help="Perform optional live HTTP rechecking of source document endpoints.",
    )
    validate_parser.add_argument(
        "--report-out",
        type=str,
        default=None,
        help="Directory to save an independent revalidation report JSON without modifying the package.",
    )
    validate_parser.add_argument(
        "--json", action="store_true", help="Output validation report in JSON format."
    )

    # 7. Quarantine
    quarantine_parser = subparsers.add_parser(
        "quarantine",
        parents=[parent_parser],
        help="Inspect, apply, or reverse candidate quarantine isolation.",
    )
    quarantine_parser.add_argument(
        "--dry-run", action="store_true", help="Simulate quarantine scan without mutating database."
    )
    quarantine_parser.add_argument(
        "--list", action="store_true", help="List all currently quarantined candidates."
    )
    quarantine_parser.add_argument(
        "--unquarantine", type=str, default=None, help="Candidate ID to restore from quarantine."
    )
    quarantine_parser.add_argument(
        "--db-path",
        type=str,
        default=None,
        help="Target database path (default: data/ideation.db).",
    )
    quarantine_parser.add_argument(
        "--json", action="store_true", help="Output quarantine report in JSON format."
    )

    # 8. Batch Generate
    batch_parser = subparsers.add_parser(
        "batch-generate",
        parents=[parent_parser],
        help="Execute Batch Generation V1 to produce N valid ideation packages.",
    )
    batch_parser.add_argument(
        "--target",
        type=int,
        default=None,
        help="Target number of machine-valid packages (default: 14).",
    )
    batch_parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Maximum distinct candidate attempts (default: 30).",
    )
    batch_parser.add_argument(
        "--pool-size",
        type=int,
        default=None,
        help="Candidate pool size to freeze at batch creation.",
    )
    batch_parser.add_argument(
        "--live",
        action="store_true",
        default=None,
        help="Perform live generation with OpenAI API calls.",
    )
    batch_parser.add_argument(
        "--resume", type=str, default=None, help="Batch ID to resume from persisted checkpoint."
    )
    batch_parser.add_argument(
        "--allow-degraded",
        action="store_true",
        default=None,
        help="Accept packages with DEGRADED_READY_FOR_REVIEW status.",
    )
    batch_parser.add_argument(
        "--max-openai-calls", type=int, default=None, help="Maximum OpenAI API calls for batch."
    )
    batch_parser.add_argument(
        "--max-tavily-calls", type=int, default=None, help="Maximum Tavily search calls for batch."
    )
    batch_parser.add_argument(
        "--max-youtube-units",
        type=int,
        default=None,
        help="Maximum YouTube API quota units for batch.",
    )
    batch_parser.add_argument(
        "--output-dir", type=str, default="output", help="Base output directory (default: output)."
    )
    batch_parser.add_argument(
        "--engine",
        choices=["legacy", "langgraph"],
        default=None,
        help="Workflow execution engine (default: legacy).",
    )
    batch_parser.add_argument(
        "--routing-mode",
        choices=["fixed", "agent"],
        default=None,
        help="Graph routing mode: fixed or agent (default: fixed).",
    )
    batch_parser.add_argument(
        "--campaign-id",
        type=str,
        default=None,
        help="Verification-campaign identifier to share durable budget limits and counters across CLI runs.",
    )
    batch_parser.add_argument(
        "--json", action="store_true", help="Output batch summary in JSON format."
    )
    batch_parser.add_argument(
        "--db",
        type=str,
        default=None,
        help="Path to the SQLite database file (default: configured DATABASE_URL).",
    )

    # 9. Campaign
    campaign_parser = subparsers.add_parser(
        "campaign",
        parents=[parent_parser],
        help="Inspect or manage persistent live-verification campaign ledgers across CLI invocations.",
    )
    campaign_parser.add_argument(
        "--campaign-id",
        type=str,
        default="default",
        help="Target campaign identifier (default: default).",
    )
    campaign_parser.add_argument(
        "--db",
        type=str,
        default=None,
        help="Path to the SQLite database file (default: configured DATABASE_URL).",
    )
    campaign_parser.add_argument(
        "--json",
        action="store_true",
        help="Output campaign report in machine-readable JSON format.",
    )
    campaign_parser.add_argument(
        "--set-openai-limit",
        type=int,
        default=None,
        help="Initial immutable limit for OpenAI API calls.",
    )
    campaign_parser.add_argument(
        "--set-tavily-limit",
        type=int,
        default=None,
        help="Initial immutable limit for Tavily search calls.",
    )
    campaign_parser.add_argument(
        "--set-youtube-limit",
        type=int,
        default=None,
        help="Initial immutable limit for YouTube API quota units.",
    )

    return parser


def handle_health(args: argparse.Namespace) -> int:
    """Execute local or live health checks."""
    is_live = getattr(args, "live", False)
    provider = getattr(args, "provider", None)
    output_json = getattr(args, "json", False)

    from app.config import get_settings
    from app.storage.db import DatabaseManager

    settings = get_settings()
    report: dict[str, Any] = {
        "mode": "live" if is_live else "offline",
        "app_version": __version__,
        "status": "ok",
        "checks": {},
    }

    # 1. Directories
    dirs_ok = True
    for d in (Path("data"), settings.OUTPUT_DIRECTORY):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            dirs_ok = False
    report["checks"]["filesystem"] = {"directories_ready": dirs_ok}

    # 2. Database readiness and WAL mode
    db_ok = True
    wal_mode = False
    try:
        db = DatabaseManager()
        db.initialize()
        with db.session() as s:
            from sqlalchemy import text

            res = s.execute(text("PRAGMA journal_mode;")).scalar()
            wal_mode = str(res).lower() == "wal"
    except Exception as e:
        db_ok = False
        report["status"] = "degraded"
        report["checks"]["database"] = {"status": "error", "error": str(e)}
    else:
        report["checks"]["database"] = {"status": "ok", "wal_mode": wal_mode}

    # 3. Model configurations
    report["checks"]["models"] = {
        "extraction_model": settings.EXTRACTION_MODEL,
        "creative_model": settings.CREATIVE_MODEL,
    }

    # 4. Redacted key presence (Never print values)
    report["checks"]["keys"] = {
        "OPENAI_API_KEY": "CONFIGURED" if settings.OPENAI_API_KEY else "NOT SET",
        "YOUTUBE_API_KEY": "CONFIGURED" if settings.YOUTUBE_API_KEY else "NOT SET",
        "NASA_API_KEY": "CONFIGURED" if settings.NASA_API_KEY else "NOT SET",
        "TAVILY_API_KEY": "CONFIGURED" if settings.TAVILY_API_KEY else "NOT SET",
    }

    if not is_live:
        report["checks"]["network"] = {
            "policy": "OFFLINE_DEFAULT",
            "message": "Default health check is offline. Use --live --provider <name> to probe endpoints.",
        }
        if output_json:
            sys.stdout.write(json.dumps(report, indent=2) + "\n")
        else:
            sys.stdout.write(
                f"\n=== Future Science Shorts Engine — Health Check ({__version__}) ===\n"
            )
            sys.stdout.write(f"Overall Status:        {report['status'].upper()}\n")
            sys.stdout.write(
                f"Database:              {'OK (WAL mode)' if wal_mode else ('OK' if db_ok else 'FAILED')}\n"
            )
            sys.stdout.write(f"Extraction Model:      {settings.EXTRACTION_MODEL}\n")
            sys.stdout.write(f"Creative Model:        {settings.CREATIVE_MODEL}\n")
            sys.stdout.write(
                "Configured Keys:       "
                + ", ".join(k for k, v in report["checks"]["keys"].items() if v == "CONFIGURED")
                + "\n"
            )
            sys.stdout.write(
                "Network Policy:        OFFLINE_DEFAULT (Zero external network calls)\n\n"
            )
        return 0 if report["status"] == "ok" else 1

    # Live Health Check:
    live_probes: dict[str, Any] = {}
    overall_ok = True

    valid_providers = {"searxng", "nasa", "youtube", "tavily", "openai"}
    if provider and provider.lower() not in valid_providers:
        sys.stderr.write(
            f"Error: Unknown live provider '{provider}'. Must be one of: {', '.join(sorted(valid_providers))}\n"
        )
        return 1

    targets = [provider.lower()] if provider else ["searxng", "nasa", "youtube", "tavily", "openai"]
    for t in targets:
        if t == "searxng":
            from app.providers.search_clients import SearxngClient

            client = SearxngClient(base_url=settings.SEARXNG_BASE_URL)
            reachable = client.check_health()
            quota_warning = "Local Docker container (127.0.0.1:8080); consumes 0 paid quota."
            live_probes["searxng"] = {
                "reachable": reachable,
                "quota_warning": quota_warning,
                "endpoint": settings.SEARXNG_BASE_URL,
            }
            if not reachable:
                overall_ok = False
        elif t == "nasa":
            from app.providers.nasa import NasaClient

            client = NasaClient(db_manager=db, settings=settings)
            h = client.check_health(live=True)
            quota_warning = "Consumes free public API rate limit."
            live_probes["nasa"] = {
                "reachable": h.get("status") == "ok",
                "quota_warning": quota_warning,
                "endpoint": h.get("endpoint"),
                "detail": h.get("detail"),
            }
            if h.get("status") != "ok":
                overall_ok = False
        elif t == "youtube":
            quota_warning = "Consumes YouTube Data API quota units."
            if not settings.YOUTUBE_API_KEY:
                live_probes["youtube"] = {
                    "reachable": False,
                    "detail": "YOUTUBE_API_KEY not configured",
                    "quota_warning": quota_warning,
                }
                overall_ok = False
            else:
                from app.providers.youtube import YouTubeClient

                yt = YouTubeClient(
                    api_key=settings.YOUTUBE_API_KEY.get_secret_value()
                    if settings.YOUTUBE_API_KEY
                    else None,
                    base_url=settings.YOUTUBE_BASE_URL,
                )
                h = yt.check_health(live=True)
                live_probes["youtube"] = {
                    "reachable": h.get("status") == "ok",
                    "quota_warning": quota_warning,
                    "detail": h.get("detail"),
                }
                if h.get("status") != "ok":
                    overall_ok = False
        elif t == "tavily":
            quota_warning = "Consumes Tavily paid search credits."
            if not settings.TAVILY_API_KEY:
                live_probes["tavily"] = {
                    "reachable": False,
                    "detail": "TAVILY_API_KEY not configured",
                    "quota_warning": quota_warning,
                }
                overall_ok = False
            else:
                from app.providers.search_clients import TavilyClient

                tav = TavilyClient(
                    api_key=settings.TAVILY_API_KEY.get_secret_value()
                    if settings.TAVILY_API_KEY
                    else None,
                    base_url=settings.TAVILY_BASE_URL,
                )
                h = tav.check_health()
                live_probes["tavily"] = {
                    "reachable": h,
                    "quota_warning": quota_warning,
                }
                if not h:
                    overall_ok = False
        elif t == "openai":
            quota_warning = "Consumes OpenAI model tokens."
            if not settings.OPENAI_API_KEY:
                live_probes["openai"] = {
                    "reachable": False,
                    "detail": "OPENAI_API_KEY not configured",
                    "quota_warning": quota_warning,
                }
                overall_ok = False
            else:
                from app.providers.llm import OpenAITextGateway

                gw = OpenAITextGateway(settings=settings)
                h = gw.check_health()
                live_probes["openai"] = {
                    "reachable": h,
                    "quota_warning": quota_warning,
                }
                if not h:
                    overall_ok = False

    report["checks"]["live_providers"] = live_probes
    report["status"] = "ok" if overall_ok else "failed"

    if output_json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write("\n=== Future Science Shorts Engine — Live Health Probes ===\n")
        sys.stdout.write(f"Overall Status: {report['status'].upper()}\n\n")
        for pname, pinfo in live_probes.items():
            status_tag = "OK" if pinfo.get("reachable") else "FAIL"
            sys.stdout.write(f"[{status_tag}] {pname.upper()}:\n")
            sys.stdout.write(f"     Quota Note: {pinfo.get('quota_warning')}\n")
            if pinfo.get("detail"):
                sys.stdout.write(f"     Detail:     {pinfo.get('detail')}\n")
        sys.stdout.write("\n")

    return 0 if overall_ok else 1


def handle_demo(args: argparse.Namespace) -> int:
    """Execute fully offline demo run using deterministic fixtures."""
    from app.export.exporter import validate_exported_package
    from app.models.candidate import Candidate
    from app.providers.llm import FixtureLLMProvider
    from app.storage.db import DatabaseManager
    from app.workflow.orchestrator import WorkflowContext, WorkflowOrchestrator, WorkflowStatus

    output_json = getattr(args, "json", False)
    custom_out = getattr(args, "output_dir", None)
    demo_out_dir = Path(custom_out) if custom_out else Path("output")

    # Isolated temporary/demo database to avoid polluting real deduplication history
    demo_db_path = Path("data") / "demo_ideation.db"
    demo_db = DatabaseManager(demo_db_path)
    demo_db.initialize()

    from pydantic import HttpUrl

    # Synthetic demo candidate in the exoplanet / space domain aligned with FixtureLLMProvider
    demo_candidate = Candidate(
        id="cand_demo_gliese_486b",
        provider="rss",
        source="Nature Astronomy",
        canonical_url=HttpUrl("https://example.org/discovery/gliese-486b-atmospheric-water"),
        title="Atmospheric Water Vapor Detected on Scorched Super-Earth Gliese 486 b",
        summary="James Webb Space Telescope transmission spectroscopy reveals high-temperature atmospheric moisture signatures on the 430C rocky exoplanet Gliese 486 b.",
        category="space",
        published_at=datetime.now(UTC),
        preliminary_score=92.5,
        enriched_score=94.0,
    )

    from app.models.research import (
        ClaimEvidence,
        EvidenceReference,
        EvidenceStatus,
        ResearchPacket,
    )
    from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
    from app.storage.repository import (
        CandidateRepository,
        ResearchRepository,
        SourceDocumentRepository,
    )

    demo_doc = SourceDocument(
        id="src_1",
        url=demo_candidate.canonical_url,
        publisher="Nature Astronomy",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="demo_hash_gliese_486b_01",
        extraction_status=ExtractionStatus.EXTRACTED,
        retrieved_at=datetime.now(UTC),
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_1",
                text="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                locator="Paragraph 2",
            ),
            ExtractedPassage(
                passage_id="pass_2",
                text="rocky super-Earth orbits an M-dwarf host star at 430 degrees Celsius.",
                locator="Paragraph 1",
            ),
        ],
    )

    demo_packet = ResearchPacket(
        candidate_id=demo_candidate.id,
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="James Webb Space Telescope spectroscopy confirms high-temperature atmospheric water vapor on Gliese 486 b.",
            evidence_references=[
                EvidenceReference(
                    source_document_id=demo_doc.id,
                    exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                    locator="Paragraph 2",
                )
            ],
            status=EvidenceStatus.SUPPORTED,
            qualification="Host star stellar flares could contribute to unconstrained spectral contamination.",
            uncertainty_notes="Requires follow-up high-contrast direct imaging to rule out stellar spot origin.",
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="James Webb Space Telescope spectroscopy confirms high-temperature atmospheric water vapor on Gliese 486 b.",
                status=EvidenceStatus.SUPPORTED,
                evidence_references=[
                    EvidenceReference(
                        source_document_id=demo_doc.id,
                        exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                        locator="Paragraph 2",
                    )
                ],
                qualification="Host star stellar flares could contribute to unconstrained spectral contamination.",
                uncertainty_notes="Requires follow-up high-contrast direct imaging to rule out stellar spot origin.",
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b is a rocky super-Earth orbiting an M-dwarf star at 430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
                evidence_references=[
                    EvidenceReference(
                        source_document_id=demo_doc.id,
                        exact_excerpt="rocky super-Earth orbits an M-dwarf host star at 430 degrees Celsius.",
                        locator="Paragraph 1",
                    )
                ],
            ),
        ],
        visual_facts=[
            "Silhouette of red dwarf M-star with glowing stellar flares",
            "Spectroscopic transmission bands showing distinct 1.4-micron water absorption dips",
            "Scorched rocky planetary crust under 430C radiation equilibrium",
        ],
        uncertainties=[
            "Uncertainty whether water vapor originates from planetary atmosphere or cool starspots on host star",
        ],
        rejected_claims=[
            "Sensational claim that Gliese 486 b possesses liquid oceans or biological life",
        ],
        decision="proceed",
        decision_reasons=[
            "Primary spectroscopy from authoritative agency confirms observable atmospheric signature."
        ],
        source_documents=[demo_doc],
    )

    with demo_db.session() as session:
        cand_repo = CandidateRepository(session)
        cand_repo.upsert_candidate(demo_candidate)
        src_repo = SourceDocumentRepository(session)
        src_repo.save_document(demo_doc, candidate_id=demo_candidate.id)
        res_repo = ResearchRepository(session)
        res_repo.save_packet(demo_packet)

    class _DemoResearchService:
        def conduct_research(
            self, cand: Candidate, run_id: str = ""
        ) -> tuple[ResearchPacket, list[SourceDocument]]:
            return demo_packet, [demo_doc]

        def research_topic(self, cand: Candidate, run_id: str = "") -> ResearchPacket:
            return demo_packet

    project_id = f"demo_proj_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}"
    fixture_llm = FixtureLLMProvider()

    ctx = WorkflowContext(
        run_id=f"run_{project_id}",
        project_id=project_id,
        llm_gateway=fixture_llm,
        db_manager=demo_db,
        research_service=_DemoResearchService(),  # type: ignore[arg-type]
        output_directory=demo_out_dir,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(context=ctx)
    result = orchestrator.execute(demo_candidate)

    if result.status != WorkflowStatus.READY_FOR_REVIEW:
        sys.stderr.write(f"Demo run failed: {result.failure_reason}\n")
        return 1

    package_path = demo_out_dir / project_id
    is_valid, val_issues, layers = validate_exported_package(package_path, return_layers=True)

    if output_json:
        demo_summary = {
            "project_id": project_id,
            "status": result.status.value,
            "package_path": str(package_path),
            "is_valid": is_valid,
            "validation_issues": val_issues,
            "layers": layers,
            "files": [f.name for f in package_path.iterdir() if f.is_file()],
        }
        sys.stdout.write(json.dumps(demo_summary, indent=2) + "\n")
    else:
        overall_status_str = layers.get(
            "overall_status", "MACHINE_VALID_READY_FOR_REVIEW" if is_valid else "INVALID"
        )
        sys.stdout.write("\n=== Future Science Shorts Engine — Offline Demo Run ===\n")
        sys.stdout.write(f"STATUS: {overall_status_str}\n")
        sys.stdout.write("Production approved: NO\n")
        sys.stdout.write(f"Project ID:       {project_id}\n")
        sys.stdout.write(f"Topic:            {demo_candidate.title}\n")
        sys.stdout.write(f"Workflow Status:  {result.status.value.upper()}\n")
        sys.stdout.write(f"Package Path:     {package_path}\n")
        sys.stdout.write(
            f"Package Valid:    {'YES (10/10 files present & verified)' if is_valid else 'NO'}\n\n"
        )
        sys.stdout.write("Validation Layers:\n")
        layer_order = [
            ("package_files", "1. Package files:        "),
            ("schemas", "2. Schemas:              "),
            ("cross_file_checks", "3. Cross-file checks:    "),
            ("topic_consistency", "4. Topic consistency:    "),
            ("claim_references", "5. Claim references:     "),
            ("evidence_excerpts", "6. Evidence excerpts:    "),
            ("factual_audit", "7. Factual audit:        "),
            ("editorial_assessment", "8. Editorial assessment: "),
            ("human_review", "9. Human review:         "),
            ("source_integrity", "10. Source integrity:    "),
        ]
        for key, prefix in layer_order:
            layer = layers.get(key, {})
            status_val = layer.get("status")
            passed = layer.get("passed", False)
            summary = layer.get("summary", "")
            if key == "human_review":
                status_str = f"REQUIRED ({summary})"
            elif key == "editorial_assessment":
                status_str = summary
            elif status_val == "DEGRADED":
                status_str = f"DEGRADED ({summary})"
            elif passed:
                status_str = f"PASSED ({summary})"
            else:
                status_str = f"FAILED ({summary})"
            sys.stdout.write(f"  {prefix} {status_str}\n")

        sys.stdout.write("\nGenerated Package Files:\n")
        for f in sorted(package_path.iterdir()):
            if f.is_file():
                sys.stdout.write(f"  - {f.name:<22} ({f.stat().st_size} bytes)\n")
        sys.stdout.write("\nNote: Demo runs use deterministic fixtures and an isolated database.\n")
        sys.stdout.write("No real API credits, tokens, or external networks were used.\n\n")

    return 0 if is_valid else 1


def handle_shortlist(args: argparse.Namespace) -> int:
    """Display stored candidate shortlist snapshot."""
    from app.storage.db import DatabaseManager
    from app.storage.repository import CandidateRepository, ShortlistRepository

    db = DatabaseManager()
    db.initialize()

    with db.session() as session:
        shortlist_repo = ShortlistRepository(session)
        cand_repo = CandidateRepository(session)

        snapshot_id = getattr(args, "snapshot_id", None)
        if snapshot_id:
            snapshot = shortlist_repo.get_snapshot(snapshot_id)
        else:
            snapshot = shortlist_repo.get_latest_snapshot()

        if not snapshot:
            sys.stderr.write(
                "No shortlist snapshot found in database. Run 'python -m app discover' first.\n"
            )
            return 1

        cand_ids: list[str] = json.loads(snapshot.ranked_candidate_ids_json)
        output_json = getattr(args, "json", False)

        if output_json:
            items = []
            for rank_idx, cid in enumerate(cand_ids, 1):
                c = cand_repo.get_by_id(cid)
                if c:
                    items.append(
                        {
                            "rank": rank_idx,
                            "candidate_id": c.id,
                            "title": c.title,
                            "category": c.category,
                            "preliminary_score": c.preliminary_score,
                            "enriched_score": c.enriched_score,
                        }
                    )
            sys.stdout.write(
                json.dumps(
                    {
                        "snapshot_id": snapshot.id,
                        "created_at": snapshot.created_at.isoformat(),
                        "scoring_version": snapshot.scoring_version,
                        "total_ranked": len(items),
                        "candidates": items,
                    },
                    indent=2,
                )
                + "\n"
            )
            return 0

        sys.stdout.write(f"\n=== Shortlist Snapshot: {snapshot.id} ===\n")
        sys.stdout.write(f"Created At:      {snapshot.created_at.isoformat()}\n")
        sys.stdout.write(f"Scoring Version: {snapshot.scoring_version}\n")
        sys.stdout.write(f"Total Ranked:    {len(cand_ids)}\n\n")

        header = f"{'Rank':<5} {'Score':<8} {'Enriched':<9} {'Category':<18} {'Title'}\n"
        sys.stdout.write(header)
        sys.stdout.write("-" * 80 + "\n")

        for rank_idx, cid in enumerate(cand_ids, 1):
            cand_model = cand_repo.get_by_id(cid)
            if not cand_model:
                continue
            prelim_str = (
                f"{cand_model.preliminary_score:.1f}"
                if cand_model.preliminary_score is not None
                else "N/A"
            )
            enrich_str = (
                f"{cand_model.enriched_score:.1f}"
                if cand_model.enriched_score is not None
                else "N/A"
            )
            title_trunc = (
                cand_model.title[:45] + "..." if len(cand_model.title) > 48 else cand_model.title
            )
            sys.stdout.write(
                f"{rank_idx:<5} {prelim_str:<8} {enrich_str:<9} {cand_model.category:<18} {title_trunc}\n"
            )

    return 0


def handle_generate(args: argparse.Namespace) -> int:
    """Generate production package for a candidate selected by rank or ID."""
    rank = getattr(args, "rank", None)
    candidate_id = getattr(args, "candidate_id", None)
    is_live = getattr(args, "live", False)
    snapshot_id = getattr(args, "snapshot_id", None)
    base_out = Path(getattr(args, "output_dir", "output"))
    output_json = getattr(args, "json", False)

    # Exactly one selector required
    if (rank is None and candidate_id is None) or (rank is not None and candidate_id is not None):
        sys.stderr.write("Error: Exactly one of --rank or --candidate-id is required.\n")
        return 1

    from app.storage.db import DatabaseManager
    from app.storage.repository import CandidateRepository, ShortlistRepository

    db_path = getattr(args, "db_path", None)
    db = DatabaseManager(db_path) if db_path else DatabaseManager()
    db.initialize()

    selected_candidate_id: str | None = None
    resolved_snapshot_id: str | None = None

    with db.session() as session:
        cand_repo = CandidateRepository(session)
        shortlist_repo = ShortlistRepository(session)

        if rank is not None:
            if rank < 1:
                sys.stderr.write(f"Error: Rank must be a positive integer, got {rank}.\n")
                return 1

            if snapshot_id:
                snapshot = shortlist_repo.get_snapshot(snapshot_id)
            else:
                snapshot = shortlist_repo.get_latest_snapshot()

            if not snapshot:
                sys.stderr.write(
                    "Error: No shortlist snapshot found in database. Run 'python -m app discover' first.\n"
                )
                return 1

            resolved_snapshot_id = snapshot.id
            cand_ids: list[str] = json.loads(snapshot.ranked_candidate_ids_json)
            if rank > len(cand_ids):
                sys.stderr.write(
                    f"Error: Rank {rank} is out of range. Shortlist contains {len(cand_ids)} candidates.\n"
                )
                return 1

            selected_candidate_id = cand_ids[rank - 1]

        else:
            selected_candidate_id = candidate_id

        cand_model = cand_repo.get_by_id(selected_candidate_id)
        if not cand_model:
            sys.stderr.write(f"Error: Candidate '{selected_candidate_id}' not found in database.\n")
            return 1

        if cand_model.is_quarantined:
            sys.stderr.write(
                f"Error: Candidate '{selected_candidate_id}' is quarantined and cannot be used for generation "
                f"(reason: {cand_model.quarantine_reason}).\n"
            )
            return 1

        candidate_obj = cand_repo.to_domain(cand_model)

        from app.models.candidate import OriginMode

        if is_live and candidate_obj.origin_mode != OriginMode.LIVE:
            sys.stderr.write(
                f"Error: Candidate '{selected_candidate_id}' has origin mode '{candidate_obj.origin_mode.value}'. "
                f"Live generation (--live) strictly requires candidates with OriginMode.LIVE.\n"
            )
            return 1

    # Resolve LLM provider: live requires key, offline uses fixture
    from app.config import get_settings

    settings = get_settings()

    if is_live:
        if not settings.OPENAI_API_KEY:
            sys.stderr.write(
                "Error: --live generation requested but OPENAI_API_KEY is not configured.\n"
                "Please configure OPENAI_API_KEY in .env or run without --live for offline generation.\n"
            )
            return 1
        from app.providers.llm import OpenAITextGateway

        llm_gateway = OpenAITextGateway(settings=settings)
    else:
        from app.providers.llm import FixtureLLMProvider

        llm_gateway = FixtureLLMProvider(settings=settings)

    project_id = f"proj_{selected_candidate_id}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}"
    from app.export.exporter import validate_exported_package
    from app.workflow.orchestrator import WorkflowContext, WorkflowOrchestrator, WorkflowStatus

    engine = getattr(args, "engine", "legacy")
    routing_mode = getattr(args, "routing_mode", "fixed")

    from app.research.retrieval import OfflineFetcher, SafeSourceFetcher
    from app.research.service import ResearchService

    fetcher = SafeSourceFetcher(settings=settings) if is_live else OfflineFetcher()
    research_svc = ResearchService(
        fetcher=fetcher,
        llm_gateway=llm_gateway,
        db_manager=db,
        settings=settings,
    )

    ctx = WorkflowContext(
        run_id=f"run_{project_id}",
        project_id=project_id,
        llm_gateway=llm_gateway,
        db_manager=db,
        research_service=research_svc,
        output_directory=base_out,
        is_fixture_demo=not is_live,
    )

    if engine == "langgraph":
        from app.workflow.graph_orchestrator import LangGraphOrchestrator

        orchestrator = LangGraphOrchestrator(context=ctx, routing_mode=routing_mode)
    else:
        orchestrator = WorkflowOrchestrator(context=ctx)

    result = orchestrator.execute(candidate_obj)

    package_path = base_out / project_id

    if result.status != WorkflowStatus.READY_FOR_REVIEW:
        sys.stderr.write(
            f"Generation completed with status '{result.status.value}': {result.failure_reason}\n"
        )
        if package_path.exists() or (base_out / f"{result.status.value}_{project_id}").exists():
            diag_path = base_out / f"{result.status.value}_{project_id}"
            sys.stderr.write(f"Diagnostics saved to: {diag_path}\n")
        return 1

    is_valid, issues, layers = validate_exported_package(package_path, return_layers=True)

    if output_json:
        res_data = {
            "project_id": project_id,
            "candidate_id": selected_candidate_id,
            "status": result.status.value,
            "package_path": str(package_path),
            "is_valid": is_valid,
            "issues": issues,
            "layers": layers,
            "snapshot_id": resolved_snapshot_id,
        }
        sys.stdout.write(json.dumps(res_data, indent=2) + "\n")
    else:
        usage_records = result.manifest.usage_summary if result.manifest else []
        total_in = sum(u.input_tokens for u in usage_records)
        total_out = sum(u.output_tokens for u in usage_records)
        total_cached = sum(u.cached_tokens for u in usage_records)
        total_calls = sum(u.total_calls for u in usage_records)
        mode_label = "LIVE (OpenAI API)" if is_live else "OFFLINE DEMO (Deterministic Fixture)"

        overall_status_str = layers.get(
            "overall_status", "MACHINE_VALID_READY_FOR_REVIEW" if is_valid else "INVALID"
        )
        sys.stdout.write(f"\n=== Generation Complete: {project_id} ===\n")
        sys.stdout.write(f"STATUS: {overall_status_str}\n")
        sys.stdout.write("Production approved: NO\n")
        sys.stdout.write(f"Candidate:        {candidate_obj.title}\n")
        sys.stdout.write(f"Mode:             {mode_label}\n")
        sys.stdout.write(f"Workflow Status:  {result.status.value.upper()}\n")
        sys.stdout.write(f"Snapshot ID:      {resolved_snapshot_id or 'N/A'}\n")
        sys.stdout.write(f"Package Path:     {package_path}\n")
        sys.stdout.write(
            f"Package Valid:    {'YES (10/10 files present & schema valid)' if is_valid else 'NO'}\n\n"
        )
        sys.stdout.write("Validation Layers:\n")
        layer_order = [
            ("package_files", "1. Package files:        "),
            ("schemas", "2. Schemas:              "),
            ("cross_file_checks", "3. Cross-file checks:    "),
            ("topic_consistency", "4. Topic consistency:    "),
            ("claim_references", "5. Claim references:     "),
            ("evidence_excerpts", "6. Evidence excerpts:    "),
            ("factual_audit", "7. Factual audit:        "),
            ("editorial_assessment", "8. Editorial assessment: "),
            ("human_review", "9. Human review:         "),
            ("source_integrity", "10. Source integrity:    "),
        ]
        for key, prefix in layer_order:
            layer = layers.get(key, {})
            status_val = layer.get("status")
            passed = layer.get("passed", False)
            summary = layer.get("summary", "")
            if key == "human_review":
                status_str = f"REQUIRED ({summary})"
            elif key == "editorial_assessment":
                status_str = summary
            elif status_val == "DEGRADED":
                status_str = f"DEGRADED ({summary})"
            elif status_val == "PASS" or (status_val is None and passed):
                status_str = f"PASSED ({summary})"
            elif status_val == "BLOCKED":
                status_str = f"BLOCKED ({summary})"
            elif status_val == "LEGACY_UNVERIFIED":
                status_str = f"LEGACY_UNVERIFIED ({summary})"
            elif status_val == "NOT_APPLICABLE":
                status_str = f"NOT_APPLICABLE ({summary})"
            elif status_val == "INCONCLUSIVE":
                status_str = f"INCONCLUSIVE ({summary})"
            else:
                status_str = f"FAILED ({summary})"
            sys.stdout.write(f"  {prefix} {status_str}\n")

        sys.stdout.write(
            f"\nToken Metrics:    {total_calls} calls, {total_in} prompt in, {total_out} completion out, {total_cached} cached\n"
        )
        sys.stdout.write("Production Artifacts:\n")
        for f in sorted(package_path.iterdir()):
            if f.is_file():
                sys.stdout.write(f"  - {f.name:<22} ({f.stat().st_size} bytes)\n")
        sys.stdout.write(
            "\nNext Step: Conduct human editorial review using docs/PROJECT_BRIEF.md checklist.\n\n"
        )

    return 0 if is_valid else 1


def handle_validate(args: argparse.Namespace) -> int:
    """Validate a generated production package folder."""
    path_arg = getattr(args, "path", None)
    output_json = getattr(args, "json", False)

    if not path_arg:
        sys.stderr.write("Error: Path argument is required for validate.\n")
        return 1

    refresh_sources = getattr(args, "refresh_sources", False)
    target_path = Path(path_arg)

    if refresh_sources:
        from app.export.exporter import refresh_package_sources

        refresh_res = refresh_package_sources(target_path)
        if not output_json:
            sys.stdout.write(
                f"[Source Refresh] Refreshed {refresh_res.get('refreshed_count', 0)} source document(s).\n"
            )

    from app.export.exporter import validate_exported_package

    report_out = getattr(args, "report_out", None)
    saved_report_path = None
    if report_out:
        from app.export.exporter import revalidate_historical_package

        rep = revalidate_historical_package(target_path, report_output_dir=report_out)
        saved_report_path = rep.get("saved_report_path")

    is_valid, issues, layers = validate_exported_package(target_path, return_layers=True)
    overall_status_str = layers.get("overall_status", "VALID" if is_valid else "INVALID")

    if output_json:
        report = {
            "path": str(target_path),
            "is_valid": is_valid,
            "overall_status": overall_status_str,
            "issues": issues,
            "layers": layers,
        }
        if saved_report_path:
            report["saved_report_path"] = saved_report_path
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(f"\n=== Package Validation Report: {target_path} ===\n")
        if saved_report_path:
            sys.stdout.write(f"Report Output:    {saved_report_path}\n")
        sys.stdout.write(f"STATUS: {overall_status_str}\n")
        sys.stdout.write("Production approved: NO\n\n")
        sys.stdout.write("Validation Layers:\n")
        layer_order = [
            ("package_files", "1. Package files:        "),
            ("schemas", "2. Schemas:              "),
            ("cross_file_checks", "3. Cross-file checks:    "),
            ("topic_consistency", "4. Topic consistency:    "),
            ("claim_references", "5. Claim references:     "),
            ("evidence_excerpts", "6. Evidence excerpts:    "),
            ("factual_audit", "7. Factual audit:        "),
            ("editorial_assessment", "8. Editorial assessment: "),
            ("human_review", "9. Human review:         "),
            ("source_integrity", "10. Source integrity:    "),
        ]
        for key, prefix in layer_order:
            layer = layers.get(key, {})
            status_val = layer.get("status")
            passed = layer.get("passed", False)
            summary = layer.get("summary", "")
            if key == "human_review":
                status_str = f"REQUIRED ({summary})"
            elif key == "editorial_assessment":
                status_str = summary
            elif status_val == "DEGRADED":
                status_str = f"DEGRADED ({summary})"
            elif status_val == "PASS" or (status_val is None and passed):
                status_str = f"PASSED ({summary})"
            elif status_val == "BLOCKED":
                status_str = f"BLOCKED ({summary})"
            elif status_val == "LEGACY_UNVERIFIED":
                status_str = f"LEGACY_UNVERIFIED ({summary})"
            elif status_val == "NOT_APPLICABLE":
                status_str = f"NOT_APPLICABLE ({summary})"
            elif status_val == "INCONCLUSIVE":
                status_str = f"INCONCLUSIVE ({summary})"
            else:
                status_str = f"FAILED ({summary})"
            sys.stdout.write(f"  {prefix} {status_str}\n")

        if is_valid:
            sys.stdout.write("\nrequires_human_review=True enforced; no image binaries detected.\n")
        else:
            sys.stdout.write(f"\nFound {len(issues)} issue(s):\n")
            for iss in issues:
                sys.stdout.write(f"  - {iss}\n")
        sys.stdout.write("\n")

    return 0 if is_valid else 1


def handle_discover(args: argparse.Namespace) -> int:
    """Execute discovery and explainable ranking workflow."""
    from app.discovery.orchestrator import DiscoveryOrchestrator
    from app.discovery.service import FeedDiscoveryService
    from app.storage.db import DatabaseManager

    db = DatabaseManager()
    db.initialize()

    if getattr(args, "health", False):
        from app.providers.nasa import NasaClient

        service = FeedDiscoveryService(db_manager=db)
        reports = service.check_feed_health(live=getattr(args, "live", False))
        for r in reports:
            status_label = "OK" if r.get("accessible") else "FAIL"
            sys.stdout.write(f"[{status_label}] {r['name']} ({r['url']}): {r['status']}\n")

        nasa_client = NasaClient(db_manager=db)
        nasa_health = nasa_client.check_health(live=getattr(args, "live", False))
        nasa_status_label = "OK" if nasa_health["status"] == "ok" else nasa_health["status"].upper()
        sys.stdout.write(
            f"[{nasa_status_label}] nasa_apod ({nasa_health['endpoint']}): {nasa_health['detail']}\n"
        )
        return 0

    if getattr(args, "fixtures", False) and getattr(args, "nasa", False):
        from app.providers.nasa import NasaClient

        nasa_fixture = Path("tests/fixtures/nasa/apod_sample.json")
        if nasa_fixture.exists():
            nasa_client = NasaClient(db_manager=db)
            nasa_res = nasa_client.load_from_fixture(nasa_fixture)
            sys.stdout.write(
                f"Discovered {len(nasa_res.candidates)} NASA APOD candidates from fixture.\n"
            )
            return 0

    is_live = getattr(args, "live", False)
    enrich = getattr(args, "enrich", False)
    lookback_days = getattr(args, "lookback_days", None)

    # Isolated database: When DATABASE_URL is explicitly set (e.g. in tests),
    # honour it.  Otherwise, use separate per-mode paths so fixture/demo
    # discovery never contaminates the live production database.
    import os as _os

    if _os.environ.get("DATABASE_URL"):
        # Explicit override (typically from tests or CI)
        db = DatabaseManager()
    else:
        target_db_path = (
            Path("data") / "ideation.db" if is_live else Path("data") / "demo_ideation.db"
        )
        db = DatabaseManager(target_db_path)
    db.initialize()

    youtube_service = None
    if enrich and is_live:
        from app.providers.youtube import YouTubeEnrichmentService

        youtube_service = YouTubeEnrichmentService()

    orchestrator = DiscoveryOrchestrator(db_manager=db, youtube_service=youtube_service)
    summary = orchestrator.discover(
        live=is_live,
        use_fixtures=not is_live or getattr(args, "fixtures", False),
        lookback_days=lookback_days,
        enrich=enrich,
    )

    sys.stdout.write("\n=== Discovery & Ranking Summary ===\n")
    sys.stdout.write(f"Run ID:            {summary.run_id}\n")
    sys.stdout.write(f"Total Discovered:  {summary.total_discovered}\n")
    sys.stdout.write(f"Eligible Topics:   {summary.total_eligible}\n")
    sys.stdout.write(f"Rejected Topics:   {summary.total_rejected}\n")
    if summary.snapshot_id:
        sys.stdout.write(f"Snapshot ID:       {summary.snapshot_id}\n")

    if summary.shortlist:
        sys.stdout.write("\n--- Frozen Shortlist (Top Candidates) ---\n")
        header = f"{'Rank':<5} {'Score':<8} {'Enriched':<9} {'Category':<18} {'Title'}\n"
        sys.stdout.write(header)
        sys.stdout.write("-" * 80 + "\n")
        for rank_idx, cand in enumerate(summary.shortlist, 1):
            prelim_str = (
                f"{cand.preliminary_score:.1f}" if cand.preliminary_score is not None else "N/A"
            )
            enrich_str = f"{cand.enriched_score:.1f}" if cand.enriched_score is not None else "N/A"
            title_trunc = cand.title[:45] + "..." if len(cand.title) > 48 else cand.title
            sys.stdout.write(
                f"{rank_idx:<5} {prelim_str:<8} {enrich_str:<9} {cand.category:<18} {title_trunc}\n"
            )
    else:
        sys.stdout.write("\nNo eligible candidates met shortlist criteria.\n")

    return 0


def handle_quarantine(args: argparse.Namespace) -> int:
    """Inspect, apply, or reverse candidate quarantine isolation."""
    from app.storage.db import DatabaseManager
    from app.storage.quarantine import apply_quarantine
    from app.storage.repository import CandidateRepository

    db_path = getattr(args, "db_path", None) or Path("data") / "ideation.db"
    db = DatabaseManager(db_path)
    db.initialize()
    output_json = getattr(args, "json", False)

    if getattr(args, "list", False):
        with db.session() as session:
            repo = CandidateRepository(session)
            quarantined = repo.list_quarantined()
            if output_json:
                sys.stdout.write(
                    json.dumps(
                        [
                            {
                                "candidate_id": c.id,
                                "title": c.title,
                                "origin_mode": c.origin_mode,
                                "quarantine_reason": c.quarantine_reason,
                            }
                            for c in quarantined
                        ],
                        indent=2,
                    )
                    + "\n"
                )
            else:
                sys.stdout.write(f"\n=== Quarantined Candidates ({len(quarantined)}) ===\n")
                for c in quarantined:
                    sys.stdout.write(f"- [{c.id}] ({c.origin_mode}): {c.title}\n")
                    sys.stdout.write(f"  Reason: {c.quarantine_reason}\n")
                sys.stdout.write("\n")
        return 0

    unquar_id = getattr(args, "unquarantine", None)
    if unquar_id:
        with db.session() as session:
            repo = CandidateRepository(session)
            success = repo.unquarantine_candidate(unquar_id)
            if success:
                sys.stdout.write(
                    f"Candidate '{unquar_id}' successfully restored from quarantine.\n"
                )
                return 0
            else:
                sys.stderr.write(f"Error: Candidate '{unquar_id}' not found.\n")
                return 1

    dry_run = getattr(args, "dry_run", False)
    res = apply_quarantine(db, dry_run=dry_run, backup=True)
    if output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
    else:
        sys.stdout.write(f"\n=== Quarantine Scan Report {'(DRY RUN)' if dry_run else ''} ===\n")
        if res.get("backup_path"):
            sys.stdout.write(f"Database Backup: {res['backup_path']}\n")
        sys.stdout.write(f"Contaminated Candidates: {res['total_scanned_contaminated']}\n\n")
        for c in res.get("candidates", []):
            sys.stdout.write(f"- [{c['candidate_id']}] {c['title']} -> {c['action']}\n")
            for r in c["reasons"]:
                sys.stdout.write(f"    * {r}\n")
        sys.stdout.write("\n")
    return 0


def handle_campaign(args: argparse.Namespace) -> int:
    """Inspect or initialize verification-campaign ledger without leaking secrets."""
    campaign_id = getattr(args, "campaign_id", "default") or "default"
    db_path = getattr(args, "db", None)
    output_json = getattr(args, "json", False)

    from app.storage.campaign import CampaignLedgerService
    from app.storage.db import DatabaseManager

    db = DatabaseManager(db_path) if db_path is not None else DatabaseManager()
    db.initialize()

    limits: dict[str, int] = {}
    if getattr(args, "set_openai_limit", None) is not None:
        limits["max_openai_calls"] = args.set_openai_limit
    if getattr(args, "set_tavily_limit", None) is not None:
        limits["max_tavily_calls"] = args.set_tavily_limit
    if getattr(args, "set_youtube_limit", None) is not None:
        limits["max_youtube_units"] = args.set_youtube_limit

    with db.session() as session:
        svc = CampaignLedgerService(session)
        try:
            svc.get_or_create_campaign(campaign_id, limits=limits or None)
            summary = svc.get_summary(campaign_id)
        except ValueError as exc:
            sys.stderr.write(f"Error: {exc}\n")
            return 1

    if output_json:
        sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    else:
        sys.stdout.write("\n=== Future Science Shorts Engine — Campaign Ledger ===\n")
        sys.stdout.write(f"Campaign ID:               {summary['campaign_id']}\n")
        sys.stdout.write(f"Status:                    {summary['status']}\n")
        sys.stdout.write("Effective Limits:\n")
        if summary.get("limits"):
            for k, v in summary["limits"].items():
                sys.stdout.write(f"  - {k}: {v}\n")
        else:
            sys.stdout.write("  (No explicit caps set)\n")
        sys.stdout.write("Consumed Usage:\n")
        if summary.get("consumed"):
            for k, v in summary["consumed"].items():
                sys.stdout.write(f"  - {k}: {v}\n")
        else:
            sys.stdout.write("  (No usage consumed)\n")
        sys.stdout.write("Reserved Usage:\n")
        if summary.get("reserved"):
            for k, v in summary["reserved"].items():
                sys.stdout.write(f"  - {k}: {v}\n")
        else:
            sys.stdout.write("  (No usage reserved)\n")
        sys.stdout.write("Remaining Headroom:\n")
        if summary.get("headroom"):
            for k, v in summary["headroom"].items():
                sys.stdout.write(f"  - {k}: {v}\n")
        else:
            sys.stdout.write("  (Uncapped)\n")
        sys.stdout.write("Basis:\n")
        sys.stdout.write(
            f"  - Participating Runs:    {len(summary.get('participating_runs', []))}\n"
        )
        sys.stdout.write(
            f"  - Participating Batches: {len(summary.get('participating_batches', []))}\n\n"
        )

    return 0


def handle_batch_generate(args: argparse.Namespace) -> int:
    """Execute or resume Batch Generation V1 run."""
    target = getattr(args, "target", 14)
    max_attempts = getattr(args, "max_attempts", 30)
    pool_size = getattr(args, "pool_size", None)
    is_live = getattr(args, "live", False)
    resume = getattr(args, "resume", None)
    allow_degraded = getattr(args, "allow_degraded", False)
    max_openai_calls = getattr(args, "max_openai_calls", None)
    max_tavily_calls = getattr(args, "max_tavily_calls", None)
    max_youtube_units = getattr(args, "max_youtube_units", None)
    campaign_id = getattr(args, "campaign_id", None)
    output_dir = getattr(args, "output_dir", "output")
    output_json = getattr(args, "json", False)

    from app.storage.db import DatabaseManager
    from app.workflow.batch_orchestrator import BatchConfigurationError, BatchOrchestrator

    db_path = getattr(args, "db", None)
    db = DatabaseManager(db_path) if db_path is not None else DatabaseManager()
    db.initialize()
    orch = BatchOrchestrator(db_manager=db, output_dir=output_dir)

    engine = getattr(args, "engine", None)
    routing_mode = getattr(args, "routing_mode", None)

    try:
        summary, exit_code = orch.execute(
            target=target,
            max_attempts=max_attempts,
            pool_size=pool_size,
            is_live=is_live,
            resume_batch_id=resume,
            allow_degraded=allow_degraded,
            max_openai_calls=max_openai_calls,
            max_tavily_calls=max_tavily_calls,
            max_youtube_units=max_youtube_units,
            engine=engine,
            routing_mode=routing_mode,
            campaign_id=campaign_id,
        )
    except BatchConfigurationError as exc:
        sys.stderr.write(f"Error: Invalid batch configuration: {exc}\n")
        return 1
    except Exception as exc:
        sys.stderr.write(f"Error: Batch execution failed: {exc}\n")
        return 1

    if output_json:
        sys.stdout.write(summary.model_dump_json(indent=2) + "\n")
    else:
        status_str = "TARGET_REACHED" if summary.target_reached else summary.terminal_state
        sys.stdout.write("\n=== Future Science Shorts Engine — Batch Generation V1 ===\n")
        sys.stdout.write(f"STATUS: {status_str}\n")
        sys.stdout.write("Production approved: NO\n")
        sys.stdout.write(f"Batch ID:                  {summary.batch_id}\n")
        sys.stdout.write(
            f"Target / Fully Valid:       {summary.fully_valid_count} / {summary.target}\n"
        )
        sys.stdout.write(f"Degraded Accepted:          {summary.degraded_accepted_count}\n")
        sys.stdout.write(
            f"Candidate Attempts:        {summary.attempted_distinct_candidates_count}\n"
        )
        sys.stdout.write(
            f"Target Reached:             {'YES' if summary.target_reached else 'NO'}\n\n"
        )

    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point.

    Returns:
        Exit code (0 for success).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    log_level = logging.INFO
    if getattr(args, "debug", False) or getattr(args, "verbose", False):
        log_level = logging.DEBUG
    elif getattr(args, "log_level", None):
        lvl_name = str(args.log_level).upper()
        log_level = getattr(logging, lvl_name, logging.INFO)

    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
        force=True,
    )

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "health":
        return handle_health(args)

    if args.command == "demo":
        return handle_demo(args)

    if args.command == "discover":
        return handle_discover(args)

    if args.command == "shortlist":
        return handle_shortlist(args)

    if args.command == "generate":
        return handle_generate(args)

    if args.command == "validate":
        return handle_validate(args)

    if args.command == "quarantine":
        return handle_quarantine(args)

    if args.command == "batch-generate":
        return handle_batch_generate(args)

    if args.command == "campaign":
        return handle_campaign(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
