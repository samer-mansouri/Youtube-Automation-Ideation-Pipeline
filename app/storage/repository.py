"""Data access repositories for SQLite persistence."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import HttpUrl
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.candidate import (
    Candidate,
    CandidateProvenance,
    CandidateScore,
    OriginMode,
    ProcessingStatus,
)
from app.models.diagnostics import RunManifest
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.script import ScriptVariant
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.storage.models import (
    BatchCandidateAcceptanceModel,
    BatchRunModel,
    CandidateModel,
    CandidateSightingModel,
    DuplicateDecisionModel,
    HookModel,
    ProjectModel,
    ResearchPacketModel,
    RunModel,
    ScriptVariantModel,
    ShortlistSnapshotModel,
    SourceDocumentModel,
)

VALID_PROJECT_STATUSES = {
    "drafting",
    "validating",
    "ready_for_review",
    "needs_review",
    "rejected",
    "failed",
    "published",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CandidateRepository:
    """Persistence operations for candidates and their multi-provider sightings."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, candidate_id: str) -> CandidateModel | None:
        return self.session.get(CandidateModel, candidate_id)

    def get_by_canonical_url(self, canonical_url: str) -> CandidateModel | None:
        stmt = select(CandidateModel).where(CandidateModel.canonical_url == canonical_url)
        return self.session.scalars(stmt).first()

    def list_by_status(
        self, status: str | ProcessingStatus, include_quarantined: bool = False
    ) -> list[CandidateModel]:
        status_val = status.value if isinstance(status, ProcessingStatus) else str(status)
        stmt = select(CandidateModel).where(CandidateModel.status == status_val)
        if not include_quarantined:
            stmt = stmt.where(CandidateModel.is_quarantined == False)  # noqa: E712
        stmt = stmt.order_by(desc(CandidateModel.created_at))
        return list(self.session.scalars(stmt).all())

    def quarantine_candidate(self, candidate_id: str, reason: str) -> bool:
        """Mark a candidate as quarantined to exclude it from live generation and ranking."""
        cand = self.get_by_id(candidate_id)
        if not cand:
            return False
        cand.is_quarantined = True
        cand.quarantine_reason = reason
        cand.status = ProcessingStatus.QUARANTINED.value
        cand.updated_at = _utcnow()
        self.session.flush()
        return True

    def unquarantine_candidate(self, candidate_id: str) -> bool:
        """Reversibly remove quarantine status from a candidate."""
        cand = self.get_by_id(candidate_id)
        if not cand:
            return False
        cand.is_quarantined = False
        cand.quarantine_reason = None
        cand.status = ProcessingStatus.DISCOVERED.value
        cand.updated_at = _utcnow()
        self.session.flush()
        return True

    def list_quarantined(self) -> list[CandidateModel]:
        """List all quarantined candidate models."""
        stmt = select(CandidateModel).where(CandidateModel.is_quarantined == True)  # noqa: E712
        return list(self.session.scalars(stmt).all())

    def list_recent(self, limit: int = 100) -> list[Candidate]:
        """Fetch recent candidates ordered by created_at desc as domain models."""
        stmt = select(CandidateModel).order_by(desc(CandidateModel.created_at)).limit(limit)
        models = self.session.scalars(stmt).all()
        res = []
        for m in models:
            cand_dict = {
                "id": m.id,
                "provider": m.provider,
                "source": m.source,
                "canonical_url": m.canonical_url,
                "title": m.title,
                "summary": m.summary,
                "category": m.category,
                "status": m.status,
                "published_at": m.published_at,
                "retrieved_at": m.retrieved_at,
                "origin_mode": m.origin_mode,
                "preliminary_score": m.preliminary_score,
                "enriched_score": m.enriched_score,
                "rejection_reason": m.rejection_reason,
            }
            res.append(Candidate.model_validate(cand_dict))
        return res

    def update_status(
        self,
        candidate_id: str,
        status: str | ProcessingStatus,
        rejection_reason: str | None = None,
    ) -> CandidateModel | None:
        cand = self.get_by_id(candidate_id)
        if not cand:
            return None
        cand.status = status.value if isinstance(status, ProcessingStatus) else str(status)
        if rejection_reason is not None:
            cand.rejection_reason = rejection_reason
        cand.updated_at = _utcnow()
        self.session.flush()
        return cand

    def upsert_candidate(
        self,
        candidate: Candidate,
        raw_sighting: dict[str, Any] | None = None,
    ) -> CandidateModel:
        """Upsert a candidate topic and append sighting provenance without altering stable ID."""
        canonical_url = str(candidate.canonical_url)
        existing = self.get_by_canonical_url(canonical_url)
        now = _utcnow()

        if existing:
            # Preserve stable ID and original retrieved_at/created_at
            existing.title = candidate.title
            existing.summary = candidate.summary
            existing.updated_at = now
            if candidate.preliminary_score is not None:
                existing.preliminary_score = candidate.preliminary_score
            if candidate.enriched_score is not None:
                existing.enriched_score = candidate.enriched_score
            if candidate.score_details is not None:
                existing.score_details_json = candidate.score_details.model_dump_json()
            if candidate.rejection_reason is not None:
                existing.rejection_reason = candidate.rejection_reason

            # Record new sightings from candidate.provenance or raw_sighting if not already recorded
            existing_sighting_keys = {
                (
                    s.provider_name,
                    s.provider_item_id,
                    getattr(s, "discovery_run_id", None) or s.retrieved_at,
                )
                for s in existing.sightings
            }
            sightings_to_add: list[CandidateSightingModel] = []

            if candidate.provenance:
                for prov in candidate.provenance:
                    key = (
                        prov.provider_name,
                        prov.provider_item_id,
                        prov.discovery_run_id or prov.retrieved_at,
                    )
                    if key not in existing_sighting_keys:
                        existing_sighting_keys.add(key)
                        meta = prov.raw_metadata or {}
                        prov_origin = (
                            prov.origin_mode.value
                            if hasattr(prov.origin_mode, "value")
                            else str(getattr(prov, "origin_mode", "live"))
                        )
                        sightings_to_add.append(
                            CandidateSightingModel(
                                candidate_id=existing.id,
                                provider_name=prov.provider_name,
                                provider_item_id=prov.provider_item_id,
                                discovery_run_id=prov.discovery_run_id,
                                origin_mode=prov_origin,
                                retrieved_at=prov.retrieved_at,
                                raw_metadata_json=json.dumps(meta, sort_keys=True),
                            )
                        )
            else:
                raw_meta = raw_sighting or {}
                raw_meta_str = json.dumps(raw_meta, sort_keys=True)
                s_origin = (
                    OriginMode.FIXTURE.value
                    if (
                        "fixture_file" in raw_meta
                        or "fixture" in (candidate.provider or "").lower()
                        or "fixture" in (candidate.source or "").lower()
                    )
                    else OriginMode.LIVE.value
                )
                r_time = candidate.retrieved_at or now
                key = (candidate.provider, None, r_time)
                if key not in existing_sighting_keys:
                    existing_sighting_keys.add(key)
                    sightings_to_add.append(
                        CandidateSightingModel(
                            candidate_id=existing.id,
                            provider_name=candidate.provider,
                            provider_item_id=None,
                            discovery_run_id=None,
                            origin_mode=s_origin,
                            retrieved_at=r_time,
                            raw_metadata_json=raw_meta_str,
                        )
                    )

            for ns in sightings_to_add:
                existing.sightings.append(ns)

            # Re-evaluate existing origin_mode from all sightings
            all_modes = set()
            for s in existing.sightings:
                sm = getattr(s, "origin_mode", None) or "live"
                all_modes.add(sm)
            if "fixture" in all_modes and "live" in all_modes:
                existing.origin_mode = OriginMode.MIXED.value
            elif "fixture" in all_modes:
                existing.origin_mode = OriginMode.FIXTURE.value
            else:
                existing.origin_mode = OriginMode.LIVE.value

            self.session.flush()
            return existing

        # New candidate record
        cand_origin = (
            candidate.origin_mode.value
            if hasattr(candidate.origin_mode, "value")
            else str(getattr(candidate, "origin_mode", "live"))
        )
        cand_model = CandidateModel(
            id=candidate.id,
            provider=candidate.provider,
            source=candidate.source,
            canonical_url=str(candidate.canonical_url),
            title=candidate.title,
            summary=candidate.summary,
            category=candidate.category,
            status=candidate.status.value
            if hasattr(candidate.status, "value")
            else str(candidate.status),
            published_at=candidate.published_at,
            retrieved_at=candidate.retrieved_at,
            preliminary_score=candidate.preliminary_score,
            enriched_score=candidate.enriched_score,
            score_details_json=candidate.score_details.model_dump_json()
            if candidate.score_details
            else None,
            rejection_reason=candidate.rejection_reason,
            origin_mode=cand_origin,
            created_at=candidate.retrieved_at or now,
            updated_at=candidate.retrieved_at or now,
        )
        self.session.add(cand_model)

        # Attach initial provenance sightings (deduplicated)
        seen_sightings: set[tuple[str, str | None, str | None, str]] = set()
        if candidate.provenance:
            for prov in candidate.provenance:
                meta = prov.raw_metadata or {}
                meta_str = json.dumps(meta, sort_keys=True)
                key = (prov.provider_name, prov.provider_item_id, prov.discovery_run_id, meta_str)
                if key in seen_sightings:
                    continue
                seen_sightings.add(key)
                prov_origin = (
                    prov.origin_mode.value
                    if hasattr(prov.origin_mode, "value")
                    else str(getattr(prov, "origin_mode", "live"))
                )
                sighting = CandidateSightingModel(
                    candidate_id=candidate.id,
                    provider_name=prov.provider_name,
                    provider_item_id=prov.provider_item_id,
                    discovery_run_id=prov.discovery_run_id,
                    origin_mode=prov_origin,
                    retrieved_at=prov.retrieved_at,
                    raw_metadata_json=meta_str,
                )
                self.session.add(sighting)
        else:
            meta = raw_sighting or {}
            meta_str = json.dumps(meta, sort_keys=True)
            s_origin = (
                OriginMode.FIXTURE.value
                if (
                    "fixture_file" in meta
                    or "fixture" in (candidate.provider or "").lower()
                    or "fixture" in (candidate.source or "").lower()
                )
                else OriginMode.LIVE.value
            )
            sighting = CandidateSightingModel(
                candidate_id=candidate.id,
                provider_name=candidate.provider,
                provider_item_id=None,
                discovery_run_id=None,
                origin_mode=s_origin,
                retrieved_at=candidate.retrieved_at or now,
                raw_metadata_json=meta_str,
            )
            self.session.add(sighting)

        self.session.flush()
        return cand_model

    def to_domain(self, model: CandidateModel) -> Candidate:
        """Convert CandidateModel ORM entity to Pydantic Candidate domain object."""
        from app.models.candidate import CandidateHistorySummary

        score_details = None
        if model.score_details_json:
            try:
                score_details = CandidateScore.model_validate_json(model.score_details_json)
            except Exception:
                score_details = None

        seen_sightings: set[tuple[str, str | None, str | None, str]] = set()
        sightings: list[CandidateProvenance] = []
        raw_sightings_list = list(model.sightings) if model.sightings else []
        for s in raw_sightings_list:
            raw_meta = json.loads(s.raw_metadata_json) if s.raw_metadata_json else {}
            meta_str = json.dumps(raw_meta, sort_keys=True)
            run_id = getattr(s, "discovery_run_id", None)
            key = (s.provider_name, s.provider_item_id, run_id, meta_str)
            if key in seen_sightings:
                continue
            seen_sightings.add(key)

            s_mode = getattr(s, "origin_mode", None)
            if s_mode and s_mode in ("live", "fixture", "mixed"):
                mode_enum = OriginMode(s_mode)
            elif "fixture_file" in raw_meta or "fixture" in (s.provider_name or "").lower():
                mode_enum = OriginMode.FIXTURE
            else:
                mode_enum = OriginMode.LIVE

            sightings.append(
                CandidateProvenance(
                    provider_name=s.provider_name,
                    provider_item_id=s.provider_item_id,
                    discovery_run_id=run_id,
                    retrieved_at=s.retrieved_at,
                    raw_metadata=raw_meta,
                    origin_mode=mode_enum,
                )
            )

        status_val = (
            ProcessingStatus.QUARANTINED
            if getattr(model, "is_quarantined", False)
            else (
                ProcessingStatus(model.status)
                if model.status in ProcessingStatus._value2member_map_
                else ProcessingStatus.DISCOVERED
            )
        )

        total_count = len(raw_sightings_list) if raw_sightings_list else len(sightings)
        unique_provs = len({s.provider_name for s in sightings})
        r_times = [s.retrieved_at for s in sightings if s.retrieved_at is not None]
        first_seen = min(r_times) if r_times else model.retrieved_at
        last_seen = max(r_times) if r_times else model.retrieved_at

        history_summary = CandidateHistorySummary(
            total_sightings=total_count,
            unique_providers=unique_provs,
            first_seen_at=first_seen,
            last_seen_at=last_seen,
            max_exported_provenance=20,
        )

        # Bound exported provenance array to maximum of 20 items, ensuring uniqueness
        seen_pkeys: set[tuple] = set()
        unique_sightings: list[CandidateProvenance] = []
        for s in sightings:
            pkey = (
                s.provider_name,
                s.provider_item_id,
                s.discovery_run_id if s.discovery_run_id else s.retrieved_at,
            )
            if pkey not in seen_pkeys:
                seen_pkeys.add(pkey)
                unique_sightings.append(s)
        bounded_provenance = unique_sightings[:20]

        return Candidate(
            id=model.id,
            provider=model.provider,
            source=model.source,
            canonical_url=HttpUrl(model.canonical_url),
            title=model.title,
            summary=model.summary or "",
            category=model.category,
            status=status_val,
            published_at=model.published_at,
            retrieved_at=model.retrieved_at,
            preliminary_score=model.preliminary_score,
            enriched_score=model.enriched_score,
            score_details=score_details,
            rejection_reason=model.rejection_reason or getattr(model, "quarantine_reason", None),
            provenance=bounded_provenance,
            history_summary=history_summary,
        )

    _to_domain_candidate = to_domain


class SourceDocumentRepository:
    """Persistence operations for research source documents."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def save_document(
        self, doc: SourceDocument, candidate_id: str | None = None
    ) -> SourceDocumentModel:
        passages_data = [
            p.model_dump(mode="json") if hasattr(p, "model_dump") else p
            for p in doc.relevant_passages
        ]
        resolved_url_str = str(doc.resolved_url) if getattr(doc, "resolved_url", None) else None
        headers_json = json.dumps(getattr(doc, "response_headers", {}) or {})
        doc_origin = (
            doc.origin_mode.value
            if hasattr(getattr(doc, "origin_mode", None), "value")
            else str(getattr(doc, "origin_mode", "live"))
        )

        existing = self.session.get(SourceDocumentModel, doc.id)
        if existing:
            existing.publisher = doc.publisher
            existing.extraction_status = (
                doc.extraction_status.value
                if hasattr(doc.extraction_status, "value")
                else str(doc.extraction_status)
            )
            existing.content_hash = doc.content_hash
            existing.relevant_passages_json = json.dumps(passages_data)
            existing.resolved_url = resolved_url_str
            existing.origin_mode = doc_origin
            existing.http_status = getattr(doc, "http_status", None)
            existing.is_primary_candidate_url = getattr(doc, "is_primary_candidate_url", False)
            existing.response_headers_json = headers_json
            if candidate_id is not None:
                existing.candidate_id = candidate_id
            self.session.flush()
            return existing

        model = SourceDocumentModel(
            id=doc.id,
            candidate_id=candidate_id,
            url=str(doc.url),
            resolved_url=resolved_url_str,
            publisher=doc.publisher,
            source_type=doc.source_type.value
            if hasattr(doc.source_type, "value")
            else str(doc.source_type),
            content_hash=doc.content_hash,
            extraction_status=doc.extraction_status.value
            if hasattr(doc.extraction_status, "value")
            else str(doc.extraction_status),
            origin_mode=doc_origin,
            http_status=getattr(doc, "http_status", None),
            is_primary_candidate_url=getattr(doc, "is_primary_candidate_url", False),
            response_headers_json=headers_json,
            publication_date=doc.publication_date,
            retrieved_at=doc.retrieved_at,
            relevant_passages_json=json.dumps(passages_data),
        )
        self.session.add(model)
        self.session.flush()
        return model

    def to_domain(self, model: SourceDocumentModel) -> SourceDocument:
        """Convert SourceDocumentModel to SourceDocument domain instance."""
        passages: list[ExtractedPassage] = []
        if model.relevant_passages_json:
            try:
                p_list = json.loads(model.relevant_passages_json)
                for p in p_list:
                    passages.append(ExtractedPassage.model_validate(p))
            except Exception:
                pass

        headers = {}
        if model.response_headers_json:
            try:
                headers = json.loads(model.response_headers_json)
            except Exception:
                headers = {}

        origin = OriginMode.LIVE
        if model.origin_mode:
            try:
                origin = OriginMode(model.origin_mode.lower())
            except Exception:
                origin = OriginMode.LIVE

        st_val = (
            SourceType(model.source_type)
            if model.source_type in SourceType._value2member_map_
            else SourceType.OTHER
        )
        ex_val = (
            ExtractionStatus(model.extraction_status)
            if model.extraction_status in ExtractionStatus._value2member_map_
            else ExtractionStatus.FAILED
        )

        return SourceDocument(
            id=model.id,
            url=HttpUrl(model.url),
            resolved_url=HttpUrl(model.resolved_url) if model.resolved_url else None,
            publisher=model.publisher,
            source_type=st_val,
            content_hash=model.content_hash,
            extraction_status=ex_val,
            publication_date=model.publication_date,
            retrieved_at=model.retrieved_at,
            relevant_passages=passages,
            http_status=model.http_status,
            is_primary_candidate_url=model.is_primary_candidate_url,
            response_headers=headers,
            origin_mode=origin,
        )

    def get_by_id(self, doc_id: str) -> SourceDocumentModel | None:
        return self.session.get(SourceDocumentModel, doc_id)

    def get_by_candidate(self, candidate_id: str) -> list[SourceDocumentModel]:
        stmt = select(SourceDocumentModel).where(SourceDocumentModel.candidate_id == candidate_id)
        return list(self.session.scalars(stmt).all())

    def get_by_url(self, url: str) -> SourceDocumentModel | None:
        stmt = select(SourceDocumentModel).where(SourceDocumentModel.url == url)
        return self.session.scalars(stmt).first()


class ResearchRepository:
    """Persistence operations for synthesized research packets."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def save_packet(self, packet: ResearchPacket) -> ResearchPacketModel:
        now = _utcnow()
        created_at = getattr(packet, "created_at", None) or now

        existing = self.session.get(ResearchPacketModel, packet.candidate_id)
        if existing:
            existing.central_claim_json = packet.central_claim.model_dump_json()
            existing.claim_ledger_json = json.dumps(
                [c.model_dump(mode="json") for c in packet.claim_ledger]
            )
            existing.visual_facts_json = json.dumps(packet.visual_facts)
            existing.uncertainties_json = json.dumps(packet.uncertainties)
            existing.rejected_claims_json = json.dumps(packet.rejected_claims)
            existing.decision = packet.decision
            existing.decision_reasons_json = json.dumps(packet.decision_reasons)
            existing.created_at = created_at
            self.session.flush()
            return existing

        model = ResearchPacketModel(
            candidate_id=packet.candidate_id,
            central_claim_json=packet.central_claim.model_dump_json(),
            claim_ledger_json=json.dumps([c.model_dump(mode="json") for c in packet.claim_ledger]),
            visual_facts_json=json.dumps(packet.visual_facts),
            uncertainties_json=json.dumps(packet.uncertainties),
            rejected_claims_json=json.dumps(packet.rejected_claims),
            decision=packet.decision,
            decision_reasons_json=json.dumps(packet.decision_reasons),
            created_at=created_at,
        )
        self.session.add(model)
        self.session.flush()
        return model

    def get_by_candidate(self, candidate_id: str) -> ResearchPacketModel | None:
        return self.session.get(ResearchPacketModel, candidate_id)


class ContentRepository:
    """Persistence operations for generated hooks and script variants."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def save_hooks(self, candidate_id: str, hooks: list[HookCandidate]) -> list[HookModel]:
        models: list[HookModel] = []
        for h in hooks:
            rubric_json = None
            if h.rubric_scores is not None:
                if hasattr(h.rubric_scores, "model_dump_json"):
                    rubric_json = h.rubric_scores.model_dump_json()
                elif hasattr(h.rubric_scores, "model_dump"):
                    rubric_json = json.dumps(h.rubric_scores.model_dump(mode="json"))
                elif isinstance(h.rubric_scores, dict):
                    rubric_json = json.dumps(h.rubric_scores)
                else:
                    rubric_json = str(h.rubric_scores)

            archetype_val = h.archetype.value if hasattr(h.archetype, "value") else str(h.archetype)

            existing = self.session.get(HookModel, h.id)
            if existing:
                existing.text = h.text
                existing.archetype = archetype_val
                existing.curiosity_gap = h.curiosity_gap
                existing.promised_payoff = h.promised_payoff
                existing.opening_visual_concept = h.opening_visual_concept
                existing.claim_references_json = json.dumps(h.claim_references)
                existing.rubric_scores_json = rubric_json
                existing.score_explanation = h.score_explanation
                existing.qualification = h.qualification
                models.append(existing)
            else:
                m = HookModel(
                    id=h.id,
                    candidate_id=candidate_id,
                    text=h.text,
                    archetype=archetype_val,
                    curiosity_gap=h.curiosity_gap,
                    promised_payoff=h.promised_payoff,
                    opening_visual_concept=h.opening_visual_concept,
                    claim_references_json=json.dumps(h.claim_references),
                    rubric_scores_json=rubric_json,
                    score_explanation=h.score_explanation,
                    qualification=h.qualification,
                )
                self.session.add(m)
                models.append(m)
        self.session.flush()
        return models

    def get_hooks_for_candidate(self, candidate_id: str) -> list[HookModel]:
        stmt = select(HookModel).where(HookModel.candidate_id == candidate_id)
        return list(self.session.scalars(stmt).all())

    def get_hook_candidates_for_candidate(self, candidate_id: str) -> list[HookCandidate]:
        models = self.get_hooks_for_candidate(candidate_id)
        results: list[HookCandidate] = []
        for m in models:
            claim_refs = json.loads(m.claim_references_json) if m.claim_references_json else []
            rubric = None
            if m.rubric_scores_json:
                try:
                    rubric_data = json.loads(m.rubric_scores_json)
                    from app.models.hook import RubricScores

                    rubric = RubricScores.model_validate(rubric_data)
                except Exception:
                    pass
            from app.models.hook import HookArchetype

            try:
                arch = HookArchetype(m.archetype)
            except ValueError:
                arch = HookArchetype.INVERSE_REALITY

            results.append(
                HookCandidate(
                    id=m.id,
                    text=m.text,
                    archetype=arch,
                    curiosity_gap=m.curiosity_gap,
                    promised_payoff=m.promised_payoff,
                    opening_visual_concept=m.opening_visual_concept,
                    claim_references=claim_refs,
                    qualification=m.qualification,
                    rubric_scores=rubric,
                    score_explanation=m.score_explanation,
                )
            )
        return results

    def save_script_variant(
        self,
        candidate_id: str,
        variant: ScriptVariant,
        scenes: list[Any] | None = None,
        style_guide: Any | None = None,
        evaluation: Any | None = None,
    ) -> ScriptVariantModel:
        existing = self.session.get(ScriptVariantModel, variant.id)
        beats_json = json.dumps([b.model_dump(mode="json") for b in variant.beats])
        scenes_json = (
            json.dumps(
                [s.model_dump(mode="json") if hasattr(s, "model_dump") else s for s in scenes]
            )
            if scenes is not None
            else None
        )
        style_guide_json = (
            json.dumps(
                style_guide.model_dump(mode="json")
                if hasattr(style_guide, "model_dump")
                else style_guide
            )
            if style_guide is not None
            else None
        )
        eval_json = (
            json.dumps(
                evaluation.model_dump(mode="json")
                if hasattr(evaluation, "model_dump")
                else evaluation
            )
            if evaluation is not None
            else None
        )

        if existing:
            existing.narrative_angle = variant.narrative_angle
            existing.selected_hook_id = variant.selected_hook_id
            existing.beats_json = beats_json
            existing.full_script_continuous = variant.full_script_continuous
            existing.word_count = variant.word_count
            existing.estimated_duration_seconds = variant.estimated_duration_seconds
            if scenes_json is not None:
                existing.scenes_json = scenes_json
            if style_guide_json is not None:
                existing.style_guide_json = style_guide_json
            if eval_json is not None:
                existing.evaluation_json = eval_json
            self.session.flush()
            return existing

        m = ScriptVariantModel(
            id=variant.id,
            candidate_id=candidate_id,
            narrative_angle=variant.narrative_angle,
            selected_hook_id=variant.selected_hook_id,
            beats_json=beats_json,
            full_script_continuous=variant.full_script_continuous,
            word_count=variant.word_count,
            estimated_duration_seconds=variant.estimated_duration_seconds,
            scenes_json=scenes_json,
            style_guide_json=style_guide_json,
            evaluation_json=eval_json,
        )
        self.session.add(m)
        self.session.flush()
        return m

    def save_storyboard(
        self,
        variant_id: str,
        scenes: list[Any],
        style_guide: Any | None = None,
    ) -> ScriptVariantModel | None:
        existing = self.session.get(ScriptVariantModel, variant_id)
        if not existing:
            return None
        existing.scenes_json = json.dumps(
            [s.model_dump(mode="json") if hasattr(s, "model_dump") else s for s in scenes]
        )
        if style_guide is not None:
            existing.style_guide_json = json.dumps(
                style_guide.model_dump(mode="json")
                if hasattr(style_guide, "model_dump")
                else style_guide
            )
        self.session.flush()
        return existing

    def get_script_variants_for_candidate(self, candidate_id: str) -> list[ScriptVariantModel]:
        stmt = select(ScriptVariantModel).where(ScriptVariantModel.candidate_id == candidate_id)
        return list(self.session.scalars(stmt).all())

    def get_script_variant(self, variant_id: str) -> ScriptVariantModel | None:
        return self.session.get(ScriptVariantModel, variant_id)


class ShortlistRepository:
    """Manages ranked shortlist snapshots and reproducible rank resolution."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def save_snapshot(
        self,
        ranked_candidate_ids: list[str],
        configuration: dict[str, Any],
        scoring_version: str = "1.0",
        snapshot_id: str | None = None,
    ) -> ShortlistSnapshotModel:
        sid = snapshot_id or f"snap_{uuid.uuid4().hex[:12]}"
        snapshot = ShortlistSnapshotModel(
            id=sid,
            created_at=_utcnow(),
            ranked_candidate_ids_json=json.dumps(ranked_candidate_ids),
            configuration_json=json.dumps(configuration),
            scoring_version=scoring_version,
        )
        self.session.add(snapshot)
        self.session.flush()
        return snapshot

    def get_snapshot(self, snapshot_id: str) -> ShortlistSnapshotModel | None:
        return self.session.get(ShortlistSnapshotModel, snapshot_id)

    def get_latest_snapshot(self) -> ShortlistSnapshotModel | None:
        stmt = (
            select(ShortlistSnapshotModel)
            .order_by(desc(ShortlistSnapshotModel.created_at))
            .limit(1)
        )
        return self.session.scalars(stmt).first()

    def resolve_rank(
        self,
        rank: int,
        snapshot_id: str | None = None,
    ) -> CandidateModel | None:
        """Resolve a 1-indexed rank to a persisted candidate from a snapshot."""
        if rank < 1:
            raise ValueError(f"Rank must be a positive 1-indexed integer, got {rank}")

        if snapshot_id:
            snapshot = self.get_snapshot(snapshot_id)
        else:
            snapshot = self.get_latest_snapshot()

        if not snapshot:
            return None

        ranked_ids: list[str] = json.loads(snapshot.ranked_candidate_ids_json)
        idx = rank - 1
        if idx >= len(ranked_ids):
            return None

        candidate_id = ranked_ids[idx]
        return self.session.get(CandidateModel, candidate_id)


class ProjectRepository:
    """Tracks project ideation packages and strict status transitions."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_project(
        self,
        project_id: str,
        candidate_id: str,
        payload_json: str | None = None,
    ) -> ProjectModel:
        now = _utcnow()
        model = ProjectModel(
            project_id=project_id,
            candidate_id=candidate_id,
            status="drafting",
            payload_json=payload_json,
            created_at=now,
            updated_at=now,
            notes_json=json.dumps([]),
        )
        self.session.add(model)
        self.session.flush()
        return model

    def get_project(self, project_id: str) -> ProjectModel | None:
        return self.session.get(ProjectModel, project_id)

    def update_status(
        self,
        project_id: str,
        status: str,
        note: str | None = None,
    ) -> ProjectModel:
        if status not in VALID_PROJECT_STATUSES:
            raise ValueError(
                f"Invalid project status '{status}'. Valid statuses: {sorted(VALID_PROJECT_STATUSES)}"
            )

        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Project '{project_id}' not found")

        project.status = status
        project.updated_at = _utcnow()

        if note:
            notes: list[str] = json.loads(project.notes_json) if project.notes_json else []
            notes.append(note)
            project.notes_json = json.dumps(notes)

        self.session.flush()
        return project

    def list_projects(self, status: str | None = None) -> list[ProjectModel]:
        stmt = select(ProjectModel)
        if status:
            stmt = stmt.where(ProjectModel.status == status)
        stmt = stmt.order_by(desc(ProjectModel.created_at))
        return list(self.session.scalars(stmt).all())


class DuplicateDecisionRepository:
    """Tracks deduplication decisions preventing repeated redundant evaluations."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def record_decision(
        self,
        candidate_id: str,
        matched_candidate_id: str,
        decision: str,
        similarity_score: float,
        reason: str,
        metadata: dict[str, Any] | None = None,
    ) -> DuplicateDecisionModel:
        model = DuplicateDecisionModel(
            candidate_id=candidate_id,
            matched_candidate_id=matched_candidate_id,
            decision=decision,
            similarity_score=similarity_score,
            reason=reason,
            created_at=_utcnow(),
            metadata_json=json.dumps(metadata) if metadata else None,
        )
        self.session.add(model)
        self.session.flush()
        return model

    def find_decision(
        self,
        candidate_id: str,
        matched_candidate_id: str,
    ) -> DuplicateDecisionModel | None:
        stmt = (
            select(DuplicateDecisionModel)
            .where(
                (
                    (DuplicateDecisionModel.candidate_id == candidate_id)
                    & (DuplicateDecisionModel.matched_candidate_id == matched_candidate_id)
                )
                | (
                    (DuplicateDecisionModel.candidate_id == matched_candidate_id)
                    & (DuplicateDecisionModel.matched_candidate_id == candidate_id)
                )
            )
            .order_by(desc(DuplicateDecisionModel.created_at))
        )
        return self.session.scalars(stmt).first()

    def list_for_candidate(self, candidate_id: str) -> list[DuplicateDecisionModel]:
        stmt = (
            select(DuplicateDecisionModel)
            .where(
                (DuplicateDecisionModel.candidate_id == candidate_id)
                | (DuplicateDecisionModel.matched_candidate_id == candidate_id)
            )
            .order_by(desc(DuplicateDecisionModel.created_at))
        )
        return list(self.session.scalars(stmt).all())

    def list_recent_decisions(self, limit: int = 50) -> list[DuplicateDecisionModel]:
        stmt = (
            select(DuplicateDecisionModel)
            .order_by(desc(DuplicateDecisionModel.created_at))
            .limit(limit)
        )
        return list(self.session.scalars(stmt).all())


class RunRepository:
    """Execution run logs and stage lifecycle manifests."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_run(
        self,
        run_id: str,
        stage: str,
        candidate_id: str | None = None,
        project_id: str | None = None,
    ) -> RunModel:
        model = RunModel(
            run_id=run_id,
            stage=stage,
            candidate_id=candidate_id,
            project_id=project_id,
            status="running",
            started_at=_utcnow(),
            completed_at=None,
            manifest_json=None,
        )
        self.session.add(model)
        self.session.flush()
        return model

    def update_run(
        self,
        run_id: str,
        status: str,
        manifest: RunManifest | dict[str, Any] | None = None,
        completed_at: datetime | None = None,
    ) -> RunModel:
        run = self.session.get(RunModel, run_id)
        if not run:
            raise KeyError(f"Run '{run_id}' not found")

        run.status = status
        run.completed_at = completed_at or _utcnow()

        if manifest:
            if isinstance(manifest, RunManifest):
                run.manifest_json = manifest.model_dump_json()
            else:
                run.manifest_json = json.dumps(manifest)

        self.session.flush()
        return run

    def get_run(self, run_id: str) -> RunModel | None:
        return self.session.get(RunModel, run_id)


class BatchRepository:
    """Persistence operations for Batch Generation V1 checkpoints and candidate acceptances."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_batch(self, checkpoint: Any) -> BatchRunModel:
        now = _utcnow()
        model = BatchRunModel(
            batch_id=checkpoint.batch_id,
            target=checkpoint.target,
            max_attempts=checkpoint.max_attempts,
            pool_size=checkpoint.pool_size,
            allow_degraded=checkpoint.allow_degraded,
            is_live=checkpoint.is_live,
            engine=getattr(checkpoint, "engine", "legacy"),
            routing_mode=getattr(checkpoint, "routing_mode", "fixed"),
            campaign_id=getattr(checkpoint, "campaign_id", None),
            frozen_pool_json=json.dumps(
                [
                    f.model_dump(mode="json") if hasattr(f, "model_dump") else f
                    for f in checkpoint.frozen_pool
                ]
            ),
            attempted_candidate_ids_json=json.dumps(checkpoint.attempted_candidate_ids),
            accepted_project_ids_json=json.dumps(checkpoint.accepted_project_ids),
            degraded_project_ids_json=json.dumps(checkpoint.degraded_project_ids),
            rejected_records_json=json.dumps(
                [
                    r.model_dump(mode="json") if hasattr(r, "model_dump") else r
                    for r in checkpoint.rejected_records
                ]
            ),
            provider_retries_json=json.dumps(checkpoint.provider_retries),
            usage_summary_json=json.dumps(checkpoint.usage_summary),
            budget_limits_json=json.dumps(
                checkpoint.budget_limits.model_dump(mode="json")
                if hasattr(checkpoint.budget_limits, "model_dump")
                else checkpoint.budget_limits
            ),
            terminal_state=checkpoint.terminal_state.value
            if hasattr(checkpoint.terminal_state, "value")
            else checkpoint.terminal_state,
            created_at=getattr(checkpoint, "created_at", now),
            updated_at=now,
        )
        self.session.add(model)
        self.session.flush()
        return model

    def get_batch(self, batch_id: str) -> BatchRunModel | None:
        return self.session.get(BatchRunModel, batch_id)

    def save_checkpoint(self, checkpoint: Any) -> BatchRunModel:
        model = self.get_batch(checkpoint.batch_id)
        now = _utcnow()
        if not model:
            return self.create_batch(checkpoint)

        model.attempted_candidate_ids_json = json.dumps(checkpoint.attempted_candidate_ids)
        model.accepted_project_ids_json = json.dumps(checkpoint.accepted_project_ids)
        model.degraded_project_ids_json = json.dumps(checkpoint.degraded_project_ids)
        model.rejected_records_json = json.dumps(
            [
                r.model_dump(mode="json") if hasattr(r, "model_dump") else r
                for r in checkpoint.rejected_records
            ]
        )
        model.provider_retries_json = json.dumps(checkpoint.provider_retries)
        model.usage_summary_json = json.dumps(checkpoint.usage_summary)
        model.terminal_state = (
            checkpoint.terminal_state.value
            if hasattr(checkpoint.terminal_state, "value")
            else checkpoint.terminal_state
        )
        model.updated_at = now
        self.session.flush()
        return model

    def record_candidate_acceptance(
        self, batch_id: str, candidate_id: str, project_id: str
    ) -> BatchCandidateAcceptanceModel:
        acc = BatchCandidateAcceptanceModel(
            batch_id=batch_id,
            candidate_id=candidate_id,
            project_id=project_id,
        )
        self.session.add(acc)
        self.session.flush()
        return acc

    def is_candidate_accepted(self, batch_id: str, candidate_id: str) -> bool:
        stmt = select(BatchCandidateAcceptanceModel).where(
            (BatchCandidateAcceptanceModel.batch_id == batch_id)
            & (BatchCandidateAcceptanceModel.candidate_id == candidate_id)
        )
        return self.session.scalars(stmt).first() is not None


class StorageRepository:
    """Unified repository aggregator for convenient transactional access."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.candidates = CandidateRepository(session)
        self.documents = SourceDocumentRepository(session)
        self.research = ResearchRepository(session)
        self.content = ContentRepository(session)
        self.shortlists = ShortlistRepository(session)
        self.projects = ProjectRepository(session)
        self.duplicates = DuplicateDecisionRepository(session)
        self.runs = RunRepository(session)
        self.batches = BatchRepository(session)
