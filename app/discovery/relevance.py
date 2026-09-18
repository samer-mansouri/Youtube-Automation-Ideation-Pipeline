"""Relevance filter enforcing the three pillars and excluding non-qualifying topics with explainable reasons."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.candidate import Candidate, ProcessingStatus

# Pillar keywords with word boundaries
PILLAR_PATTERNS = {
    "space": re.compile(
        r"\b(space|astronomy|astrophysics|cosmology|telescope|exoplanet|supernova|galaxy|"
        r"black hole|neutron star|pulsar|nebula|orbit|orbital|mars|lunar|moon|sun|solar|"
        r"asteroid|comet|meteor|gravitational wave|dark matter|dark energy|interstellar|"
        r"nasa|esa|jwst|hubble|artemis|voyager|starship|rocket|propulsion)\b",
        re.IGNORECASE,
    ),
    "future_science": re.compile(
        r"\b(quantum|fusion|fission|superconductor|superconducting|nanotech|nanotechnology|"
        r"nanomaterial|synthetic biology|crispr|gene editing|metamaterial|photonic|photonics|"
        r"room-temperature|room temperature|solid-state battery|solid state battery|"
        r"neural interface|biocomputing|plasmonic|thermonuclear|tokamak|stellarator|"
        r"qubit|entanglement|particle physics|cern|higgs|neutrino|graphene)\b",
        re.IGNORECASE,
    ),
    "extreme_engineering": re.compile(
        r"\b(engineering|megastructure|accelerator|collider|hadron|drilling|deep sea|"
        r"submersible|supersonic|hypersonic|aerospace|reactor|turbofan|aerogel|"
        r"gigawatt|terawatt|laser interferometer|cryogenic|ultra-deep|space elevator|"
        r"dyson sphere|fusion reactor|orbital platform|mass driver|magnetic levitation|"
        r"maglev|geothermal plant|pressurized vessel)\b",
        re.IGNORECASE,
    ),
    "extreme_nature": re.compile(
        r"\b(extremophile|hydrothermal vent|volcanic mechanism|geomagnetic|seismic physics|"
        r"oceanic trench|mariana trench|atmospheric entry|solar storm|coronal mass ejection|"
        r"radiation belt|planetary core|mantle plume)\b",
        re.IGNORECASE,
    ),
}

# Exclusion patterns
EXCLUSION_PATTERNS = {
    "politics": re.compile(
        r"\b(election|ballot|gop|democrat|parliament|congressional hearing|filibuster|"
        r"campaign rally|political endorsement|partisan|presidential debate|bipartisan)\b",
        re.IGNORECASE,
    ),
    "celebrity": re.compile(
        r"\b(celebrity|hollywood|red carpet|kardashian|box office|dating rumor|gossip|"
        r"paparazzi|oscar ceremony|grammy)\b",
        re.IGNORECASE,
    ),
    "generic_marketing": re.compile(
        r"\b(black friday|discount code|q[1-4] earnings report|sponsored content|"
        r"press release distribution|affiliate link|buy now|special offer|investor call)\b",
        re.IGNORECASE,
    ),
    "sensational_clickbait": re.compile(
        r"\b(aliens confirmed|flat earth|mind control conspiracy|secret cure doctors hate|"
        r"illuminati|ancient alien|shocking truth revealed)\b",
        re.IGNORECASE,
    ),
}


@dataclass
class RelevanceDecision:
    """Decision record produced by relevance filtering."""

    passed: bool
    pillar: str | None = None
    reason: str = ""
    needs_review: bool = False
    is_override: bool = False


class RelevanceFilter:
    """Evaluates candidates against the future science, space, and extreme engineering pillars.

    Preserves audit trails for all exclusions and honors manual include overrides.
    Consumes academic triage metadata once without repeating keyword penalties.
    """

    def __init__(self, manual_include_ids: set[str] | None = None) -> None:
        self.manual_include_ids = manual_include_ids or set()

    def evaluate(self, candidate: Candidate, force_include: bool = False) -> RelevanceDecision:
        """Evaluate a candidate topic's relevance."""
        # 1. Check manual include override
        if force_include or candidate.id in self.manual_include_ids:
            return RelevanceDecision(
                passed=True,
                pillar="manual_override",
                reason="Manual inclusion override applied.",
                is_override=True,
            )

        # 2. Check existing academic triage metadata once
        academic_meta = None
        for prov in candidate.provenance:
            raw_meta = prov.raw_metadata or {}
            if "academic_filter" in raw_meta:
                academic_meta = raw_meta["academic_filter"]
                break
            if "academic_triage" in raw_meta:
                academic_meta = raw_meta["academic_triage"]
                break

        if academic_meta:
            # If academic triage already rejected the paper, preserve that decision
            if not academic_meta.get("passed", True) or academic_meta.get("decision") == "rejected":
                return RelevanceDecision(
                    passed=False,
                    reason=f"Academic triage rejected: {academic_meta.get('reason', 'formulaic or theoretical')}",
                )
            if academic_meta.get("decision") == "needs_review":
                # Mixed signal from academic triage: allow through for editorial review
                return RelevanceDecision(
                    passed=True,
                    pillar="academic_applied_science",
                    reason=f"Academic triage flagged for review: {academic_meta.get('reason')}",
                    needs_review=True,
                )

        combined_text = f"{candidate.title} {candidate.summary}"

        # 3. Check negative exclusion patterns
        for category, pattern in EXCLUSION_PATTERNS.items():
            match = pattern.search(combined_text)
            if match:
                return RelevanceDecision(
                    passed=False,
                    reason=f"Excluded: matched {category} term '{match.group(0)}'.",
                )

        # 4. Check three pillars (+ extreme nature connected to science)
        matched_pillar = None
        for pillar_name, pattern in PILLAR_PATTERNS.items():
            if pattern.search(combined_text):
                matched_pillar = pillar_name
                break

        # Check candidate category attribute as a fallback hint
        if not matched_pillar:
            cand_cat = (candidate.category or "").strip().lower()
            if cand_cat in ("space", "future_science", "extreme_engineering"):
                matched_pillar = cand_cat

        if matched_pillar:
            return RelevanceDecision(
                passed=True,
                pillar=matched_pillar,
                reason=f"Matched core pillar: {matched_pillar}.",
            )

        return RelevanceDecision(
            passed=False,
            reason="Excluded: content does not match future science, space, or extreme engineering pillars.",
        )

    def filter_candidates(
        self, candidates: list[Candidate]
    ) -> tuple[list[Candidate], list[Candidate]]:
        """Separate candidates into eligible (passed) and ineligible (rejected) lists."""
        eligible: list[Candidate] = []
        rejected: list[Candidate] = []

        for candidate in candidates:
            decision = self.evaluate(candidate)
            if decision.passed:
                if decision.needs_review and candidate.score_details:
                    candidate.score_details.score_explanations["relevance_review"] = decision.reason
                eligible.append(candidate)
            else:
                candidate.status = ProcessingStatus.REJECTED
                candidate.rejection_reason = decision.reason
                rejected.append(candidate)

        return eligible, rejected
