"""Candidate-to-Research entity reconciliation and semantic drift detection.

Detects contradictions between candidate discovery descriptions and extracted research
packets (e.g., candidate titled as a gas giant anomaly while research extracted data
for a rocky super-Earth like TOI-561 b).
"""

from __future__ import annotations

import re

from app.models.candidate import Candidate
from app.models.research import ResearchPacket

ENTITY_PATTERN = re.compile(
    r"\b(?:TOI-\d+(?:\s*[a-z])?|Gliese\s*\d+(?:\s*[a-z])?|GJ\s*\d+(?:\s*[a-z])?|"
    r"HD\s*\d+|WASP-\d+(?:\s*[a-z])?|K2-\d+(?:\s*[a-z])?|Kepler-\d+(?:\s*[a-z])?|"
    r"TRAPPIST-\d+(?:\s*[a-z])?|NGC\s*\d+|M\d{1,3})\b",
    re.IGNORECASE,
)

OBJECT_CLASSES: dict[str, set[str]] = {
    "gas_giant": {
        "gas giant",
        "gas giant exoplanet",
        "hot jupiter",
        "gas dwarf",
        "mini-neptune",
        "ice giant",
        "jupiter-like",
        "saturn-like",
    },
    "rocky_terrestrial": {
        "rocky",
        "super-earth",
        "super earth",
        "terrestrial",
        "earth-sized",
        "earth-like",
        "lava world",
        "scorched rocky",
    },
    "star": {
        "red dwarf",
        "m-dwarf",
        "neutron star",
        "pulsar",
        "white dwarf",
        "magnetar",
    },
    "black_hole": {
        "black hole",
        "supermassive black hole",
        "stellar-mass black hole",
        "singularity",
    },
    "galaxy": {
        "spiral galaxy",
        "elliptical galaxy",
        "lenticular galaxy",
        "dwarf galaxy",
    },
    "asteroid_comet": {
        "asteroid",
        "comet",
        "meteoroid",
        "interstellar object",
    },
}

# Mutually contradictory class pairs
MUTUALLY_EXCLUSIVE_PAIRS = [
    ("gas_giant", "rocky_terrestrial"),
    ("star", "rocky_terrestrial"),
    ("star", "gas_giant"),
    ("galaxy", "star"),
    ("galaxy", "rocky_terrestrial"),
    ("galaxy", "gas_giant"),
    ("black_hole", "rocky_terrestrial"),
]


def extract_entity_mentions(text: str) -> set[str]:
    """Extract standard astronomical/scientific catalog names."""
    if not text:
        return set()
    matches = ENTITY_PATTERN.findall(text)
    return {re.sub(r"\s+", " ", m.upper().strip()) for m in matches}


def detect_object_classes(text: str) -> set[str]:
    """Detect which astronomical object classes are referenced in text."""
    lower = text.lower()
    classes = set()
    for class_name, terms in OBJECT_CLASSES.items():
        for term in terms:
            if term in lower:
                classes.add(class_name)
                break
    return classes


def reconcile_candidate_and_research(
    candidate: Candidate,
    research_packet: ResearchPacket,
) -> tuple[bool, list[str]]:
    """Reconcile candidate discovery description against research packet findings.

    Returns:
        (passed: bool, issues: list[str])
    """
    issues: list[str] = []

    cand_text = f"{candidate.title} {candidate.summary}".strip()
    res_text = f"{research_packet.central_claim.claim_text} {' '.join(c.claim_text for c in research_packet.claim_ledger)} {' '.join(research_packet.visual_facts)}".strip()

    # 1. Check object class contradictions
    cand_classes = detect_object_classes(cand_text)
    res_classes = detect_object_classes(res_text)

    for class_a, class_b in MUTUALLY_EXCLUSIVE_PAIRS:
        if class_a in cand_classes and class_b in res_classes:
            issues.append(
                f"ERR_CANDIDATE_ENTITY_DRIFT: Candidate specifies '{class_a}', "
                f"but research synthesised evidence for contradictory class '{class_b}'."
            )
        elif class_b in cand_classes and class_a in res_classes:
            issues.append(
                f"ERR_CANDIDATE_ENTITY_DRIFT: Candidate specifies '{class_b}', "
                f"but research synthesised evidence for contradictory class '{class_a}'."
            )

    # 2. Check named entity mismatch
    cand_entities = extract_entity_mentions(cand_text)
    res_entities = extract_entity_mentions(res_text)

    if cand_entities and res_entities:
        # If candidate specified named entities, research must mention at least one of them
        overlap = cand_entities & res_entities
        if not overlap:
            issues.append(
                f"ERR_CANDIDATE_ENTITY_DRIFT: Candidate mentions entity {cand_entities}, "
                f"but research packet concerns entirely different entity {res_entities} without reference."
            )

    return len(issues) == 0, issues
