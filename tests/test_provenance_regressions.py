"""Automated regressions for candidate provenance deduplication, origin mode, and export bounding."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.export.exporter import validate_exported_package
from app.models.candidate import Candidate, CandidateProvenance, ProcessingStatus
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository


def test_fixture_file_nested_under_raw_metadata_detected(tmp_path: Path):
    """1. Verify that fixture_file nested inside raw_metadata triggers fixture contamination FAIL in live package validation."""
    pkg_dir = tmp_path / "proj_live_test"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    # Candidate with fixture_file inside raw_metadata
    cand_data = {
        "id": "cand_fixture_nested",
        "provider": "rss",
        "source": "nature",
        "canonical_url": "https://nature.com/articles/d41586-026-00123",
        "title": "Nested Fixture Contamination Test",
        "summary": "Summary text",
        "status": "triaged",
        "origin_mode": "mixed",
        "provenance": [
            {
                "schema_version": "1.0",
                "provider_name": "rss",
                "provider_item_id": "item_1",
                "retrieved_at": "2026-09-20T10:00:00Z",
                "origin_mode": "fixture",
                "raw_metadata": {"fixture_file": "nasa_rss.xml"},
            }
        ],
    }
    (pkg_dir / "candidate.json").write_text(json.dumps(cand_data, indent=2))
    (pkg_dir / "manifest.json").write_text(
        json.dumps({"is_fixture_demo": False, "ready_for_review": True})
    )
    (pkg_dir / "sources.md").write_text(
        "# Sources\n| Doc ID | Publisher |\n| :--- | :--- |\n| `src_1` | Nature |\n"
    )
    (pkg_dir / "research.json").write_text(json.dumps({"claim_ledger": [], "source_documents": []}))

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert not is_valid
    assert layers["source_integrity"]["status"] == "FAIL"
    assert any("contains fixture_file" in msg for msg in layers["source_integrity"]["issues"])


def test_duplicate_sighting_same_run_not_duplicated(tmp_path: Path):
    """2. Verify re-inserting an identical sighting in the same discovery run is not duplicated."""
    db_path = tmp_path / "dedup_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t1 = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    cand = Candidate(
        id="cand_dedup_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Deduplication Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t1,
                raw_metadata={"run": 1},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand)
        repo.upsert_candidate(cand)  # Duplicate same run

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_dedup_1")
        assert len(c_m.sightings) == 1


def test_later_legitimate_resighting_preserved(tmp_path: Path):
    """3. Verify a legitimate later re-sighting at a distinct timestamp is preserved in SQLite."""
    db_path = tmp_path / "resighting_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t1 = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 9, 20, 14, 0, 0, tzinfo=UTC)

    cand1 = Candidate(
        id="cand_resight_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Resighting Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t1,
                raw_metadata={"run": 1},
            )
        ],
    )
    cand2 = Candidate(
        id="cand_resight_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Resighting Test",
        summary="Summary updated",
        status=ProcessingStatus.TRIAGED,
        retrieved_at=t2,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t2,
                raw_metadata={"run": 2},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand1)
        repo.upsert_candidate(cand2)

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_resight_1")
        assert len(c_m.sightings) == 2


def test_1000_sightings_export_bounding_and_history_summary(tmp_path: Path):
    """5. Demonstrate export bound with 1,000 stored sightings, verifying max 20 exported + history_summary."""
    db_path = tmp_path / "1000_sightings_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t_base = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    cand = Candidate(
        id="cand_1000_test",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00999",
        title="1,000 Sightings Test",
        summary="Summary text",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t_base,
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand)

    # Insert 999 additional sightings (total 1,000 with initial) across multiple providers and run IDs
    with db.session() as session:
        c_m = session.get(
            CandidateRepository(session).get_by_id("cand_1000_test").__class__, "cand_1000_test"
        )
        from app.storage.models import CandidateSightingModel

        for i in range(999):
            prov_name = "rss" if i % 2 == 0 else "nasa"
            c_m.sightings.append(
                CandidateSightingModel(
                    candidate_id="cand_1000_test",
                    provider_name=prov_name,
                    provider_item_id=f"item_{i}",
                    discovery_run_id=f"run_{i // 100}",
                    origin_mode="live",
                    retrieved_at=t_base,
                    raw_metadata_json=f'{{"index": {i}}}',
                )
            )

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_1000_test")
        assert len(c_m.sightings) == 1000

        domain_cand = repo.to_domain(c_m)
        assert len(domain_cand.provenance) == 20
        assert domain_cand.history_summary is not None
        assert domain_cand.history_summary.total_sightings == 1000
        assert domain_cand.history_summary.max_exported_provenance == 20
        assert domain_cand.history_summary.unique_providers == 2

        dump = domain_cand.model_dump(mode="json")
        assert len(dump["provenance"]) == 20
        assert dump["history_summary"]["total_sightings"] == 1000
        assert dump["history_summary"]["max_exported_provenance"] == 20


def test_provenance_deduplication_by_discovery_run_id_rules(tmp_path: Path):
    """6. Prove discovery_run_id deduplication rules:
    - same provider_item_id + same discovery_run_id + different retrieved_at produces ONE sighting.
    - same provider_item_id + different discovery_run_id produces TWO sightings.
    """
    db_path = tmp_path / "dedup_rules_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t1 = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 9, 20, 12, 0, 0, tzinfo=UTC)

    # Condition 1: Same item, same run_id, different retrieved_at -> 1 sighting
    cand1_first = Candidate(
        id="cand_rule_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/rule1",
        title="Rule 1 Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_rule_1",
                discovery_run_id="run_alpha",
                retrieved_at=t1,
                raw_metadata={"attempt": 1},
            )
        ],
    )
    cand1_second = Candidate(
        id="cand_rule_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/rule1",
        title="Rule 1 Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t2,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_rule_1",
                discovery_run_id="run_alpha",
                retrieved_at=t2,  # Different timestamp!
                raw_metadata={"attempt": 2},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand1_first)
        repo.upsert_candidate(cand1_second)

    with db.session() as session:
        repo = CandidateRepository(session)
        c1 = repo.get_by_id("cand_rule_1")
        assert len(c1.sightings) == 1  # Exactly 1 sighting

    # Condition 2: Same item, different run_id -> 2 sightings
    cand2_first = Candidate(
        id="cand_rule_2",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/rule2",
        title="Rule 2 Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_rule_2",
                discovery_run_id="run_alpha",
                retrieved_at=t1,
                raw_metadata={"run": 1},
            )
        ],
    )
    cand2_second = Candidate(
        id="cand_rule_2",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/rule2",
        title="Rule 2 Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_rule_2",
                discovery_run_id="run_beta",  # Different discovery_run_id!
                retrieved_at=t1,
                raw_metadata={"run": 2},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand2_first)
        repo.upsert_candidate(cand2_second)

    with db.session() as session:
        repo = CandidateRepository(session)
        c2 = repo.get_by_id("cand_rule_2")
        assert len(c2.sightings) == 2  # Exactly 2 sightings


def test_adversarial_topic_drift_dissonance(tmp_path: Path):
    """Negative-control test: Bose-Einstein candidate paired with Gliese 486 b script MUST fail validation."""
    pkg_dir = tmp_path / "proj_adversarial_drift"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    cand_data = {
        "id": "cand_bec_microgravity",
        "provider": "rss",
        "source": "nature_physics",
        "canonical_url": "https://nature.com/articles/s41567-026-bec",
        "title": "Bose-Einstein Condensate Created in Microgravity Space Station",
        "summary": "Quantum gases cooled near absolute zero in microgravity.",
        "status": "triaged",
        "origin_mode": "live",
        "provenance": [
            {
                "schema_version": "1.0",
                "provider_name": "rss",
                "provider_item_id": "bec_1",
                "retrieved_at": "2026-09-20T10:00:00Z",
                "origin_mode": "live",
            }
        ],
    }

    narration_drift = (
        "Twenty-six light years away, Gliese four eighty-six b orbits a red dwarf star. "
        "Atmospheric water vapor retention was confirmed through high contrast transmission spectroscopy. "
        "However host starspots contaminating the spectral signal introduce significant observational caveats. "
        "In extreme cosmic environments planetary atmospheres face intense stellar radiation equilibrium."
    )

    scenes_drift = []
    for s_idx in range(1, 7):
        scenes_drift.append(
            {
                "scene_id": s_idx,
                "script_version_id": "v1",
                "token_start_offset": (s_idx - 1) * 10,
                "token_end_offset": s_idx * 10,
                "char_start_offset": (s_idx - 1) * 50,
                "char_end_offset": s_idx * 50,
                "spoken_phrase_trigger": f"Trigger phrase part {s_idx} words text",
                "image_prompt": f"Visual scene prompt description for scene {s_idx}, vertical 9:16 aspect ratio.",
                "visual_role": "establishing"
                if s_idx == 1
                else ("outro" if s_idx == 6 else "detail"),
                "focus_point": "center",
                "depiction_type": "conceptual_visualization",
                "is_reused": False,
                "manual_overlay_notes": None,
                "scientific_cautions": ["Illustrative narrative framing, not observational data."],
            }
        )

    payload_data = {
        "candidate_id": "cand_bec_microgravity",
        "project_id": "proj_adversarial_drift",
        "script_version_id": "v1",
        "chosen_hook": {
            "id": "hook_1",
            "archetype": "scale_shock",
            "text": "Twenty-six light years away, Gliese four eighty-six b orbits a red dwarf star.",
            "curiosity_gap": "gap",
            "promised_payoff": "payoff",
            "opening_visual_concept": "visual",
            "claim_references": [],
        },
        "narration": narration_drift,
        "word_count": 51,
        "estimated_duration_seconds": 20.0,
        "power_words": ["light", "years", "exoplanet"],
        "central_claim": "JWST confirms high temperature atmospheric water vapor on Gliese 486 b.",
        "scenes": scenes_drift,
    }

    research_data = {
        "candidate_id": "cand_bec_microgravity",
        "central_claim": {
            "claim_id": "claim_central",
            "claim_text": "JWST confirms high temperature atmospheric water vapor on Gliese 486 b.",
            "status": "supported",
            "evidence_references": [],
        },
        "claim_ledger": [],
        "visual_facts": [],
        "uncertainties": [],
        "rejected_claims": [],
        "source_documents": [],
    }

    hooks_data = {"candidate_id": "cand_bec_microgravity", "hooks": []}
    script_variants_data = {
        "candidate_id": "cand_bec_microgravity",
        "chosen_variant_id": "v1",
        "variants": [
            {
                "id": "v1",
                "variant_id": "v1",
                "full_script_continuous": narration_drift,
                "word_count": 51,
                "beats": [],
            }
        ],
    }
    validation_data = {
        "candidate_id": "cand_bec_microgravity",
        "project_id": "proj_adversarial_drift",
        "layer_statuses": {},
    }
    manifest_data = {
        "candidate_id": "cand_bec_microgravity",
        "project_id": "proj_adversarial_drift",
        "is_fixture_demo": False,
        "ready_for_review": True,
    }

    (pkg_dir / "candidate.json").write_text(json.dumps(cand_data, indent=2))
    (pkg_dir / "payload.json").write_text(json.dumps(payload_data, indent=2))
    (pkg_dir / "research.json").write_text(json.dumps(research_data, indent=2))
    (pkg_dir / "hooks.json").write_text(json.dumps(hooks_data, indent=2))
    (pkg_dir / "script_variants.json").write_text(json.dumps(script_variants_data, indent=2))
    (pkg_dir / "validation.json").write_text(json.dumps(validation_data, indent=2))
    (pkg_dir / "manifest.json").write_text(json.dumps(manifest_data, indent=2))
    (pkg_dir / "sources.md").write_text(
        "# Sources\n| Doc ID | Publisher |\n| :--- | :--- |\n| `src_1` | Nature |\n"
    )
    (pkg_dir / "script.md").write_text(
        f"# Script\n\n## Voiceover Teleprompter Text\n{narration_drift}\n"
    )
    (pkg_dir / "image_prompts.md").write_text(
        "\n".join(f"### Scene {i}\nPrompt {i}\n" for i in range(1, 7))
    )

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert not is_valid
    assert layers["topic_consistency"]["status"] == "FAIL"
    assert any(
        "Topical dissonance" in msg
        or "ERR_TOPIC_DISSONANCE" in msg
        or "ERR_CANDIDATE_ENTITY_DRIFT" in msg
        for msg in issues
    )


def test_coherent_bose_einstein_fixture_passes(tmp_path: Path):
    """Positive control test: Coherent Bose-Einstein candidate and matching script PASS topic consistency."""
    pkg_dir = tmp_path / "proj_coherent_bec"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    cand_data = {
        "id": "cand_bec_coherent",
        "provider": "rss",
        "source": "nature_physics",
        "canonical_url": "https://nature.com/articles/s41567-026-bec-coherent",
        "title": "Bose-Einstein Condensate Created in Microgravity Space Station",
        "summary": "Quantum gases cooled near absolute zero in microgravity.",
        "status": "triaged",
        "origin_mode": "live",
        "provenance": [
            {
                "schema_version": "1.0",
                "provider_name": "rss",
                "provider_item_id": "bec_coh_1",
                "retrieved_at": "2026-09-20T10:00:00Z",
                "origin_mode": "live",
            }
        ],
    }

    narration_coherent = (
        "Bose-Einstein condensates are exotic quantum states created near absolute zero. "
        "In microgravity space station laboratories quantum gases float unconstrained by gravity. "
        "Ultra cold atomic clouds exhibit macroscopic quantum wave behavior across millimetres. "
        "Scientists observe matter wave interference patterns with extreme precision."
    )

    scenes_coherent = []
    for s_idx in range(1, 7):
        scenes_coherent.append(
            {
                "scene_id": s_idx,
                "script_version_id": "v1",
                "token_start_offset": (s_idx - 1) * 10,
                "token_end_offset": s_idx * 10,
                "char_start_offset": (s_idx - 1) * 40,
                "char_end_offset": s_idx * 40,
                "spoken_phrase_trigger": f"Trigger phrase part {s_idx} words text",
                "image_prompt": f"Visual scene prompt description for scene {s_idx}, vertical 9:16 aspect ratio.",
                "visual_role": "establishing"
                if s_idx == 1
                else ("outro" if s_idx == 6 else "detail"),
                "focus_point": "center",
                "depiction_type": "conceptual_visualization",
                "is_reused": False,
                "manual_overlay_notes": None,
                "scientific_cautions": ["Illustrative narrative framing, not observational data."],
            }
        )

    payload_data = {
        "candidate_id": "cand_bec_coherent",
        "project_id": "proj_coherent_bec",
        "script_version_id": "v1",
        "chosen_hook": {
            "id": "hook_1",
            "archetype": "existential_wonder",
            "text": "Bose-Einstein condensates are exotic quantum states created near absolute zero.",
            "curiosity_gap": "gap",
            "promised_payoff": "payoff",
            "opening_visual_concept": "visual",
            "claim_references": [],
        },
        "narration": narration_coherent,
        "word_count": 42,
        "estimated_duration_seconds": 20.0,
        "power_words": ["quantum", "states", "microgravity"],
        "central_claim": "Bose-Einstein condensates created in microgravity exhibit macroscopic quantum wave behavior.",
        "scenes": scenes_coherent,
    }

    research_data = {
        "candidate_id": "cand_bec_coherent",
        "central_claim": {
            "claim_id": "claim_central",
            "claim_text": "Bose-Einstein condensates created in microgravity exhibit macroscopic quantum wave behavior.",
            "status": "supported",
            "evidence_references": [],
        },
        "claim_ledger": [],
        "visual_facts": [],
        "uncertainties": [],
        "rejected_claims": [],
        "source_documents": [],
    }

    hooks_data = {"candidate_id": "cand_bec_coherent", "hooks": []}
    script_variants_data = {
        "candidate_id": "cand_bec_coherent",
        "chosen_variant_id": "v1",
        "variants": [
            {
                "id": "v1",
                "variant_id": "v1",
                "full_script_continuous": narration_coherent,
                "word_count": 42,
                "beats": [],
            }
        ],
    }
    validation_data = {
        "candidate_id": "cand_bec_coherent",
        "project_id": "proj_coherent_bec",
        "layer_statuses": {},
    }
    manifest_data = {
        "candidate_id": "cand_bec_coherent",
        "project_id": "proj_coherent_bec",
        "is_fixture_demo": False,
        "ready_for_review": True,
    }

    (pkg_dir / "candidate.json").write_text(json.dumps(cand_data, indent=2))
    (pkg_dir / "payload.json").write_text(json.dumps(payload_data, indent=2))
    (pkg_dir / "research.json").write_text(json.dumps(research_data, indent=2))
    (pkg_dir / "hooks.json").write_text(json.dumps(hooks_data, indent=2))
    (pkg_dir / "script_variants.json").write_text(json.dumps(script_variants_data, indent=2))
    (pkg_dir / "validation.json").write_text(json.dumps(validation_data, indent=2))
    (pkg_dir / "manifest.json").write_text(json.dumps(manifest_data, indent=2))
    (pkg_dir / "sources.md").write_text(
        "# Sources\n| Doc ID | Publisher |\n| :--- | :--- |\n| `src_1` | Nature |\n"
    )
    (pkg_dir / "script.md").write_text(
        f"# Script\n\n## Voiceover Teleprompter Text\n{narration_coherent}\n"
    )
    (pkg_dir / "image_prompts.md").write_text(
        "\n".join(f"### Scene {i}\nPrompt {i}\n" for i in range(1, 7))
    )

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert layers["topic_consistency"]["status"] == "PASS"
