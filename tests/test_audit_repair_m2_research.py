"""Milestone 2 Offline Verification Test Suite: Research Retrieval & Source Extraction.

Tests all Audit-Repair Milestone 2 requirements:
1. Multi-document/multi-passage extraction survives graph state, persistence, and serialization.
2. Retrieval/extraction failure produces a truthful incomplete result, never supported-by-default or placeholder.
3. 404 fallback preserves canonical lineage with recorded degradation.
4. Unrelated fallback content is rejected and cannot change the scientific subject.
5. Mathematical inequalities (Q < 1, z > 6) and LaTeX/academic text are preserved.
6. Number, operator, and negation distinctions are strictly preserved in excerpt matching (0.5 != 5, -5 != 5, < != >).
7. Documented passage budget truncation is visible in prompts.
8. Cache/fixture origin cannot masquerade as LIVE evidence.
9. End-to-end integration through active LangGraph CLI path with temporary storage.
"""

from __future__ import annotations

import argparse
import json
from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl

from app.cli import handle_generate
from app.discovery.academic_filter import clean_text_for_matching
from app.discovery.feed_client import clean_html_markup
from app.discovery.normalization import normalize_candidate_sighting, normalize_text
from app.models.candidate import OriginMode
from app.models.research import (
    EvidenceStatus,
    ExcerptMatchClassification,
    PrimarySourceStatus,
)
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.providers.llm import FixtureLLMProvider
from app.research.retrieval import InaccessibleSourceError, OfflineFetcher
from app.research.service import (
    MAX_PASSAGE_BUDGET_CHARS,
    ResearchService,
    classify_excerpt_match,
    is_topic_relevant,
    verify_excerpt_in_source,
)
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository
from app.workflow.graph_orchestrator import LangGraphOrchestrator
from app.workflow.nodes import research_node
from app.workflow.orchestrator import WorkflowContext, WorkflowStatus
from app.workflow.state import CandidateWorkflowState


# ==============================================================================
# 1. Multi-document and Multi-passage Extraction Survives State and Export
# ==============================================================================
def test_multi_document_multi_passage_extraction_survives_graph_and_export(
    tmp_path: pytest.TempPathFactory,
) -> None:
    """Prove that multi-document and multi-passage extraction survives LangGraph state and package export."""
    out_dir = tmp_path / "export_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test_m2_multi.db"
    db = DatabaseManager(db_path)
    db.initialize()

    candidate = normalize_candidate_sighting(
        title="Superbubble Expansion Dynamics in Starburst Galaxies",
        url="https://arxiv.org/abs/2609.26884",
        summary="Observations link multi-phase outflow velocities to galactic superwinds.",
    )
    with db.session() as session:
        CandidateRepository(session).upsert_candidate(candidate)

    # Document 1: Primary preprint with two distinct passages
    doc1 = SourceDocument(
        id="src_arxiv_26884",
        url=HttpUrl("https://arxiv.org/abs/2609.26884"),
        publisher="arXiv",
        source_type=SourceType.PREPRINT,
        content_hash="hash_doc_1",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_1",
                text="Stellar clumps form when the Toomre Q parameter drops below unity (Q < 1), triggering gravitational collapse.",
                locator="Section 2.1",
            ),
            ExtractedPassage(
                passage_id="pass_2",
                text="Radial gas migration inward at 6 kilometers per second replenishes central starburst reservoirs.",
                locator="Section 3.4",
            ),
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
        is_primary_candidate_url=True,
    )

    # Document 2: Corroborating institutional release
    doc2 = SourceDocument(
        id="src_alma_corrob",
        url=HttpUrl("https://almaobservatory.org/press/superbubble-clumps"),
        publisher="ALMA Observatory",
        source_type=SourceType.INSTITUTIONAL_RELEASE,
        content_hash="hash_doc_2",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_3",
                text="High-resolution millimeter interferometry confirms cold molecular gas velocities in superbubble expansion exceeding 150 km/s.",
                locator="Press Summary",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
        is_primary_candidate_url=False,
    )

    mock_fetcher = MagicMock()
    mock_fetcher.fetch_url.side_effect = lambda url: doc1 if "arxiv" in str(url) else doc2

    search_svc = MagicMock()
    search_result_item = MagicMock()
    search_result_item.url = "https://almaobservatory.org/press/superbubble-clumps"
    search_exec = MagicMock()
    search_exec.results = [search_result_item]
    search_svc.search.return_value = search_exec

    llm = FixtureLLMProvider()
    research_svc = ResearchService(
        fetcher=mock_fetcher,
        llm_gateway=llm,
        search_service=search_svc,
        db_manager=db,
    )

    ctx = WorkflowContext(
        run_id="run_m2_multi_doc",
        project_id="proj_m2_multi_doc",
        llm_gateway=llm,
        db_manager=db,
        research_service=research_svc,
        output_directory=out_dir,
        is_fixture_demo=True,
    )

    orchestrator = LangGraphOrchestrator(context=ctx)
    wf_result = orchestrator.execute(candidate)

    assert wf_result.status == WorkflowStatus.READY_FOR_REVIEW
    packet = wf_result.research_packet
    assert packet is not None
    assert len(packet.source_documents) == 2
    doc_ids = {d.id for d in packet.source_documents}
    assert "src_arxiv_26884" in doc_ids
    assert "src_alma_corrob" in doc_ids

    # Verify atomic claims with real passages and preprint qualification
    assert len(packet.claim_ledger) >= 2
    assert packet.central_claim.status in (EvidenceStatus.SUPPORTED, EvidenceStatus.QUALIFIED)
    assert len(packet.central_claim.evidence_references) > 0
    assert packet.central_claim.evidence_references[0].source_document_id == "src_arxiv_26884"

    # Verify serialization in export package
    pkg_dir = out_dir / "proj_m2_multi_doc"
    assert pkg_dir.exists()
    res_json_path = pkg_dir / "research.json"
    assert res_json_path.exists()
    res_data = json.loads(res_json_path.read_text(encoding="utf-8"))
    assert len(res_data.get("source_documents", [])) == 2
    assert res_data["central_claim"]["claim_id"] != "claim_placeholder"

    sources_md_path = pkg_dir / "sources.md"
    assert sources_md_path.exists()
    sources_md_text = sources_md_path.read_text(encoding="utf-8")
    assert "src_arxiv_26884" in sources_md_text
    assert "src_alma_corrob" in sources_md_text
    assert "ALMA Observatory" in sources_md_text


# ==============================================================================
# 2. Retrieval/Extraction Failure Produces Truthful Incomplete Result
# ==============================================================================
def test_retrieval_failure_produces_truthful_incomplete_result_never_placeholder() -> None:
    """Prove that source retrieval failure produces a truthful incomplete packet, never a supported placeholder."""
    candidate = normalize_candidate_sighting(
        title="Unreachable Deep Space Signal",
        url="https://example.com/unreachable-paper",
        summary="Fictional signal summary.",
    )

    mock_fetcher = MagicMock()
    mock_fetcher.fetch_url.side_effect = InaccessibleSourceError(
        "Connection timed out", status_code=504
    )

    llm = FixtureLLMProvider()
    service = ResearchService(fetcher=mock_fetcher, llm_gateway=llm)

    packet, docs = service.conduct_research(candidate=candidate, run_id="run_fail_test")

    # Truthful incomplete assertions
    assert packet.decision == "needs_more_evidence"
    assert packet.central_claim.status == EvidenceStatus.UNSUPPORTED
    assert packet.central_claim.status != EvidenceStatus.SUPPORTED
    assert len(packet.central_claim.evidence_references) == 0
    assert (
        "claim_1" != packet.central_claim.claim_id
        or "Research claim for" not in packet.central_claim.claim_text
    )
    assert len(docs) == 1
    assert docs[0].extraction_status == ExtractionStatus.FAILED
    assert docs[0].http_status == 504

    # Verify research_node LangGraph node execution on missing service
    node_state: CandidateWorkflowState = {
        "candidate_id": candidate.id,
        "project_id": "proj_fail",
        "run_id": "run_fail",
        "candidate_data": candidate.model_dump(mode="json"),
        "artifact_versions": {"research_v": 0},
        "node_trace": [],
    }
    node_res = research_node(node_state, config={"configurable": {"research_service": None}})  # type: ignore[arg-type]
    assert node_res["stage_outcome"] == "RESEARCH_FAILED"
    assert node_res["termination_reason"] == "RESEARCH_SERVICE_MISSING"
    assert node_res["research_packet"]["central_claim"]["status"] == "unsupported"


# ==============================================================================
# 3. 404 Fallback Preserves Canonical Lineage With Recorded Degradation
# ==============================================================================
def test_404_fallback_preserves_canonical_lineage_with_degradation() -> None:
    """A failed primary canonical URL (HTTP 404) uses a legitimate fallback with DEGRADED status."""
    candidate = normalize_candidate_sighting(
        title="Molecular Cloud Collapse in Carina Nebula",
        url="https://arxiv.org/abs/404-vanished-paper",
        summary="Study of star formation in Carina.",
    )

    fallback_doc = SourceDocument(
        id="src_fallback_eso",
        url=HttpUrl("https://eso.org/public/news/carina-collapse"),
        publisher="European Southern Observatory",
        source_type=SourceType.INSTITUTIONAL_RELEASE,
        content_hash="hash_fallback_eso",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_eso_1",
                text="Infrared imagery traces dense molecular gas filaments in the Carina Nebula undergoing gravitational collapse.",
                locator="Summary",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
        is_primary_candidate_url=False,
    )

    mock_fetcher = MagicMock()

    def fetch_side_effect(url: str) -> SourceDocument:
        if "404" in str(url):
            raise InaccessibleSourceError("Page not found", status_code=404)
        return fallback_doc

    mock_fetcher.fetch_url.side_effect = fetch_side_effect

    search_svc = MagicMock()
    search_item = MagicMock()
    search_item.url = "https://eso.org/public/news/carina-collapse"
    search_exec = MagicMock()
    search_exec.results = [search_item]
    search_svc.search.return_value = search_exec

    llm = FixtureLLMProvider()
    service = ResearchService(
        fetcher=mock_fetcher,
        llm_gateway=llm,
        search_service=search_svc,
    )

    packet, docs = service.conduct_research(candidate=candidate, run_id="run_404_test")

    # Canonical URL preserved in doc lineage
    assert packet.primary_source_status == PrimarySourceStatus.DEGRADED_404
    assert len(docs) == 2
    primary_record = next(d for d in docs if d.is_primary_candidate_url)
    assert primary_record.http_status == 404
    assert primary_record.extraction_status == ExtractionStatus.FAILED
    assert str(primary_record.url) == "https://arxiv.org/abs/404-vanished-paper"

    # Fallback document successfully grounds research
    assert packet.decision == "proceed"
    assert any("404" in u for u in packet.uncertainties)


# ==============================================================================
# 4. Unrelated Fallback Content Cannot Change the Scientific Subject
# ==============================================================================
def test_unrelated_fallback_rejected_cannot_change_subject() -> None:
    """Corroborating search leads that are topically unrelated must be rejected and not change subject."""
    candidate = normalize_candidate_sighting(
        title="Magnetohydrodynamic Turbulence in Accretion Disks",
        url="https://arxiv.org/abs/404-mhd-disk",
        summary="MHD turbulence simulations in thin accretion disks.",
    )

    # Completely unrelated recipe fallback
    unrelated_doc = SourceDocument(
        id="src_recipe",
        url=HttpUrl("https://cooking.example.com/classic-french-onion-soup"),
        publisher="Culinary Daily",
        source_type=SourceType.OTHER,
        content_hash="hash_soup",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_soup",
                text="Slowly caramelize yellow onions with unsalted butter and beef stock for rich French onion soup.",
                locator="Recipe Step 1",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
        is_primary_candidate_url=False,
    )

    # Check is_topic_relevant directly
    assert not is_topic_relevant(
        candidate.title, "Slowly caramelize yellow onions with butter for soup."
    )
    assert is_topic_relevant(
        candidate.title, "Simulations of magnetohydrodynamic turbulence in accretion flows."
    )

    mock_fetcher = MagicMock()
    mock_fetcher.fetch_url.side_effect = [
        InaccessibleSourceError("Not Found", status_code=404),
        unrelated_doc,
    ]

    search_svc = MagicMock()
    search_item = MagicMock()
    search_item.url = "https://cooking.example.com/classic-french-onion-soup"
    search_exec = MagicMock()
    search_exec.results = [search_item]
    search_svc.search.return_value = search_exec

    llm = FixtureLLMProvider()
    service = ResearchService(
        fetcher=mock_fetcher,
        llm_gateway=llm,
        search_service=search_svc,
    )

    packet, docs = service.conduct_research(candidate=candidate, run_id="run_unrelated_test")

    # Unrelated document was rejected; research halts truthfully with needs_more_evidence
    assert packet.decision == "needs_more_evidence"
    assert packet.central_claim.status == EvidenceStatus.UNSUPPORTED
    # The onion soup document was NOT retained as a valid extracted source
    extracted_docs = [d for d in docs if d.extraction_status == ExtractionStatus.EXTRACTED]
    assert len(extracted_docs) == 0


# ==============================================================================
# 5. Academic Math Inequalities and LaTeX Text Preservation
# ==============================================================================
def test_math_inequalities_preserved_across_discovery_and_normalization() -> None:
    """Ensure mathematical inequalities like 'Q < 1' and 'z > 6' are never stripped as HTML tags."""
    raw_snippet = (
        "Stellar clumps form when the Toomre Q parameter drops below unity (Q < 1), "
        "leading to violent gravitational instability at redshift z > 6 with density rho <= 0.5 g/cm^3."
    )

    feed_clean = clean_html_markup(raw_snippet)
    assert "Q < 1" in feed_clean
    assert "z > 6" in feed_clean
    assert "rho <= 0.5" in feed_clean

    norm_clean = normalize_text(raw_snippet)
    assert "Q < 1" in norm_clean
    assert "z > 6" in norm_clean

    acad_clean = clean_text_for_matching(raw_snippet)
    assert "Q < 1" in acad_clean
    assert "z > 6" in acad_clean

    # HTML entity encoded inequalities
    raw_html_with_entities = (
        "<p>Clump instability occurs when <b>Q &lt; 1</b> and redshift &gt; 6.</p>"
    )
    clean_from_html = clean_html_markup(raw_html_with_entities)
    assert "Q < 1" in clean_from_html
    assert "> 6" in clean_from_html
    assert "<p>" not in clean_from_html
    assert "<b>" not in clean_from_html


# ==============================================================================
# 6. Number, Operator, and Negation Distinctions in Excerpt Matching
# ==============================================================================
def test_quoted_numbers_and_operator_distinctions() -> None:
    """Verify excerpt matching strictly enforces boundaries, numbers, operators, and negation."""
    # 1. Decimal / number distortion: 0.5 nm vs 5 nm
    source_num = "The synthesized metallic grains had an average diameter of 0.5 nm."
    assert not verify_excerpt_in_source("5 nm", source_num)
    assert verify_excerpt_in_source("0.5 nm", source_num)
    cls, _ = classify_excerpt_match("5 nm", source_num)
    assert cls in (ExcerptMatchClassification.NOT_FOUND, ExcerptMatchClassification.FUZZY_CANDIDATE)

    # 2. Negative sign distortion: -5 C vs 5 C
    source_sign = "Equilibrium temperature dropped to -5 C under shaded conditions."
    assert not verify_excerpt_in_source("5 C", source_sign)
    assert verify_excerpt_in_source("-5 C", source_sign)

    # 3. Negation inversion: 'not observed' vs 'observed'
    source_neg = "Water vapor absorption was not observed during the secondary transit."
    assert not verify_excerpt_in_source("observed during the secondary transit", source_neg)
    assert verify_excerpt_in_source("not observed during the secondary transit", source_neg)

    # 4. Range truncation: 10-20 Myr vs 10 Myr
    source_range = "The simulated starburst duration is 10-20 Myr."
    assert not verify_excerpt_in_source("10 Myr", source_range)
    assert verify_excerpt_in_source("10-20 Myr", source_range)

    # 5. Inequality operator: Q < 1 vs Q > 1
    source_ineq = "Clump formation requires Toomre parameter Q < 1."
    assert not verify_excerpt_in_source("Q > 1", source_ineq)
    assert verify_excerpt_in_source("Q < 1", source_ineq)


# ==============================================================================
# 7. Documented Passage Budget Truncation is Visible
# ==============================================================================
def test_passage_truncation_is_visible() -> None:
    """Ensure passage exceeding documented token budget receives an explicit visible truncation notice."""
    candidate = normalize_candidate_sighting(
        title="Extremely Long Technical Treatise on Hydrodynamics",
        url="https://arxiv.org/abs/long-treatise",
        summary="Very long paper.",
    )

    huge_text = "Detailed hydrodynamic simulation methods and equations. " * 400  # ~22,000 chars
    assert len(huge_text) > MAX_PASSAGE_BUDGET_CHARS

    long_doc = SourceDocument(
        id="src_huge",
        url=HttpUrl("https://arxiv.org/abs/long-treatise"),
        publisher="arXiv",
        source_type=SourceType.PREPRINT,
        content_hash="hash_huge",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_long",
                text=huge_text,
                locator="Full Text",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
        is_primary_candidate_url=True,
    )

    mock_fetcher = MagicMock()
    mock_fetcher.fetch_url.return_value = long_doc

    captured_prompt = {}

    class PromptCapturingLLM(FixtureLLMProvider):
        def generate_structured(self, **kwargs):  # type: ignore[no-untyped-def]
            captured_prompt["user_prompt"] = kwargs.get("user_prompt", "")
            captured_prompt["system_prompt"] = kwargs.get("system_prompt", "")
            return super().generate_structured(**kwargs)

    llm = PromptCapturingLLM()
    service = ResearchService(fetcher=mock_fetcher, llm_gateway=llm)

    service.conduct_research(candidate=candidate, run_id="run_trunc_test")

    user_p = captured_prompt.get("user_prompt", "")
    assert "[TRUNCATION NOTICE:" in user_p
    assert 'truncated="true"' in user_p
    assert "Prompt Version 2.1" in captured_prompt.get("system_prompt", "")


# ==============================================================================
# 8. Cache and Fixture Origin Cannot Masquerade as LIVE Evidence
# ==============================================================================
def test_fixture_origin_cannot_masquerade_as_live() -> None:
    """Verify that fixture origin documents strictly declare OriginMode.FIXTURE."""
    offline_fetcher = OfflineFetcher()
    doc = offline_fetcher.fetch_url("https://example.com/any-url")
    assert doc.origin_mode == OriginMode.FIXTURE
    assert doc.origin_mode != OriginMode.LIVE


# ==============================================================================
# 9. CLI Generate Integration With Research Wiring (Offline Hermetic)
# ==============================================================================
def test_cli_generate_integration_with_research_wiring(
    tmp_path: pytest.TempPathFactory,
) -> None:
    """Execute end-to-end generate through active CLI path with LangGraph engine and temporary database."""
    base_out = tmp_path / "cli_output"
    base_out.mkdir(parents=True, exist_ok=True)
    db_file = tmp_path / "cli_test.db"

    db = DatabaseManager(db_file)
    db.initialize()

    candidate = normalize_candidate_sighting(
        title="Atmospheric Gliese Moisture Confirmation",
        url="https://nasa.gov/news/webb-gliese-moisture",
        summary="Atmospheric spectroscopic signatures on Gliese 486 b.",
    )
    with db.session() as session:
        CandidateRepository(session).upsert_candidate(candidate)

    args = argparse.Namespace(
        candidate_id=candidate.id,
        db_path=str(db_file),
        output_dir=str(base_out),
        live=False,
        engine="langgraph",
        routing_mode="fixed",
        budget_profile=None,
    )

    exit_code = handle_generate(args)
    assert exit_code == 0

    # Locate generated package directory
    exported_pkgs = list(base_out.glob(f"proj_{candidate.id}_*"))
    assert len(exported_pkgs) == 1
    pkg = exported_pkgs[0]

    # Verify research.json and sources.md
    res_path = pkg / "research.json"
    assert res_path.exists()
    res_json = json.loads(res_path.read_text(encoding="utf-8"))

    # Must contain real source documents from OfflineFetcher
    assert len(res_data := res_json.get("source_documents", [])) > 0
    assert res_data[0]["id"] == "src_1"
    assert res_data[0]["origin_mode"] == "fixture"

    # Must not be the old broken placeholder claim
    central = res_json["central_claim"]
    assert central["claim_text"] != f"Research claim for {candidate.title}"
    assert central["status"] in ("supported", "qualified")
    assert len(central["evidence_references"]) > 0

    sources_md = pkg / "sources.md"
    assert sources_md.exists()
    sources_text = sources_md.read_text(encoding="utf-8")
    assert "src_1" in sources_text
    assert "FIXTURE DEMO PACKAGE" in sources_text
