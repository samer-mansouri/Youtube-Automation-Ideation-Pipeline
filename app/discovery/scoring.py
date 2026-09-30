"""Explainable candidate scoring implementing the 0-100 heuristic formula.

Formula:
Score = 0.25*demand + 0.20*visual + 0.15*freshness + 0.15*novelty + 0.15*source_priority + 0.10*curiosity - 0.20*competition

When YouTube metrics are unobserved:
Available weights sum to 0.75 (0.20 + 0.15 + 0.15 + 0.15 + 0.10).
Preliminary score is renormalized by dividing by 0.75 without inventing 0 or neutral values.
Missing competition penalty is 0.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from app.models.base import utc_now
from app.models.candidate import Candidate, CandidateScore
from app.models.youtube import YouTubeComparisonSignals

# Component weights
W_DEMAND = 0.25
W_VISUAL = 0.20
W_FRESHNESS = 0.15
W_NOVELTY = 0.15
W_SOURCE_PRIORITY = 0.15
W_CURIOSITY = 0.10
W_COMPETITION = 0.20

# Sum of available weights for preliminary local scoring (excluding demand and competition)
PRELIMINARY_WEIGHTS_SUM = (
    W_VISUAL + W_FRESHNESS + W_NOVELTY + W_SOURCE_PRIORITY + W_CURIOSITY
)  # 0.75

# Heuristic keyword patterns for visual potential
VISUAL_BOOST_REGEX = re.compile(
    r"\b(telescope|jwst|hubble|black hole|galaxy|nebula|supernova|exoplanet|star|"
    r"megastructure|tokamak|reactor|accelerator|collider|submersible|microscope|"
    r"explosion|collision|plasma|laser|nanomaterial|crystals|simulation|scale|"
    r"deep sea|volcano|cryogenic|render|high-resolution|footage|structure|engine|"
    r"propulsion|aerospace|chasm|abyss|canyon|crater|aurora|geomagnetic)\b",
    re.IGNORECASE,
)

VISUAL_PENALTY_REGEX = re.compile(
    r"\b(policy|administrative|budget|appropriation|funding|committee|meeting|"
    r"regulatory|guidelines|audit|bureaucratic|framework agreement|memorandum|"
    r"quarterly report|personnel appointment)\b",
    re.IGNORECASE,
)

# Curiosity patterns: mysteries, paradoxes, anomalies
CURIOSITY_BOOST_REGEX = re.compile(
    r"\b(mystery|mysterious|paradox|unexpected|puzzling|baffling|unknown|anomaly|"
    r"anomalous|unexplained|contradicts|secret|impossible|reveals|clue|hidden|"
    r"unsolved|enigmatic|weird|strange|unprecedented|unseen|dilemma)\b",
    re.IGNORECASE,
)

# Novelty patterns: breakthroughs, records, first observations
NOVELTY_BOOST_REGEX = re.compile(
    r"\b(first|breakthrough|new|discovered|discovery|unveiled|record|record-breaking|"
    r"exceeds|revolution|demonstrates|proves|milestone|advancement|novel|pioneering|"
    r"unveils|isolated|synthesized|created)\b",
    re.IGNORECASE,
)

# Concrete physical mechanism patterns:
MECHANISM_BOOST_REGEX = re.compile(
    r"\b(eject|ejection|ejects?|vent|venting|vents?|collapse|collapsing|collapses?|"
    r"fuses?|fusion|cools?|cooling|heats?|heating|accelerates?|acceleration|"
    r"orbits?|collision|colliding|collides?|plasma|shockwave|accretion|pressure|"
    r"magnetic field|flare|erupts?|eruption|vaporizes?|condenses?|crystallizes?|"
    r"detonation|radiation|convection|jets?|dynamo|cavity|implosion|blasts?|"
    r"erodes?|expands?|shatters?|traps?)\b",
    re.IGNORECASE,
)

# Dense theoretical/meta-study abstraction penalties:
DENSE_ABSTRACT_PENALTY_REGEX = re.compile(
    r"\b(asymptotic convergence|error bounds?|finite element|monte carlo study|"
    r"preliminary survey of parameters|parameter estimation|numerical simulation|"
    r"literature review|statistical distribution|multivariate regression|"
    r"methodological framework|numerical benchmarking|theorem|lemma|formal proof|"
    r"asymptotic behavior|convergence analysis)\b",
    re.IGNORECASE,
)

# Source priority lookup table
SOURCE_PRIORITY_MAP: dict[str, float] = {
    "nasa_apod": 90.0,
    "nasa": 85.0,
    "nasa_releases": 85.0,
    "esa_space_science": 82.0,
    "mit_news": 82.0,
    "arxiv_astrophysics": 78.0,
    "arxiv_materials": 78.0,
    "nature": 88.0,
    "science": 88.0,
    "new_scientist": 75.0,
    "phys_org": 72.0,
    "science_daily": 70.0,
    "searxng": 65.0,
    "rss": 65.0,
}


class CandidateScorer:
    """Computes explainable heuristic component scores and composite ranks for candidates."""

    def __init__(self, evergreen_freshness_floor: float = 65.0) -> None:
        self.evergreen_freshness_floor = evergreen_freshness_floor

    def score_candidate(
        self,
        candidate: Candidate,
        signals: YouTubeComparisonSignals | None = None,
        now: datetime | None = None,
    ) -> Candidate:
        """Score candidate components and calculate preliminary and/or enriched composite scores."""
        ref_time = now or utc_now()
        if ref_time.tzinfo is None:
            ref_time = ref_time.replace(tzinfo=UTC)

        text = f"{candidate.title} {candidate.summary}"

        # 1. Compute Visual Score (0 - 100)
        visual_score, visual_reason = self._compute_visual(text)

        # 2. Compute Curiosity Score (0 - 100)
        curiosity_score, curiosity_reason = self._compute_curiosity(text)

        # 3. Compute Novelty Score (0 - 100)
        novelty_score, novelty_reason = self._compute_novelty(text)

        # 4. Compute Freshness Score (0 - 100)
        freshness_score, freshness_reason = self._compute_freshness(
            candidate=candidate,
            novelty_score=novelty_score,
            curiosity_score=curiosity_score,
            now=ref_time,
        )

        # 5. Compute Source Priority Score (0 - 100)
        source_priority_score, source_reason = self._compute_source_priority(candidate)

        # 6. Compute Editorial Suitability & Mechanism Clarity (0 - 100)
        editorial_score, mech_score, editorial_reason = self._compute_editorial_suitability(
            text, visual_score, curiosity_score
        )

        # Calculate preliminary score with available-weight renormalization (/ 0.75)
        local_weighted_sum = (
            W_VISUAL * visual_score
            + W_FRESHNESS * freshness_score
            + W_NOVELTY * novelty_score
            + W_SOURCE_PRIORITY * source_priority_score
            + W_CURIOSITY * curiosity_score
        )
        preliminary_score = round(
            max(0.0, min(100.0, local_weighted_sum / PRELIMINARY_WEIGHTS_SUM)), 2
        )
        candidate.preliminary_score = preliminary_score

        # Prepare explanations
        explanations: dict[str, str] = {
            "visual": f"Score {visual_score:.1f}: {visual_reason}",
            "curiosity": f"Score {curiosity_score:.1f}: {curiosity_reason}",
            "novelty": f"Score {novelty_score:.1f}: {novelty_reason}",
            "freshness": f"Score {freshness_score:.1f}: {freshness_reason}",
            "source_priority": f"Score {source_priority_score:.1f}: {source_reason}",
            "editorial_suitability": f"Score {editorial_score:.1f}: {editorial_reason}",
            "mechanism_clarity": f"Score {mech_score:.1f}",
            "preliminary_formula": (
                f"({W_VISUAL}*visual + {W_FRESHNESS}*freshness + {W_NOVELTY}*novelty + "
                f"{W_SOURCE_PRIORITY}*source_priority + {W_CURIOSITY}*curiosity) / "
                f"{PRELIMINARY_WEIGHTS_SUM} = {preliminary_score:.2f}"
            ),
        }

        # 7. YouTube enrichment metrics (demand & competition) if signals observed
        enriched_score = None
        if signals is not None and signals.valid_views_count > 0:
            demand_score, demand_reason = self._compute_demand(signals)
            competition_penalty_val, comp_reason = self._compute_competition(signals)

            full_weighted_sum = (
                W_DEMAND * demand_score
                + W_VISUAL * visual_score
                + W_FRESHNESS * freshness_score
                + W_NOVELTY * novelty_score
                + W_SOURCE_PRIORITY * source_priority_score
                + W_CURIOSITY * curiosity_score
                - W_COMPETITION * competition_penalty_val
            )
            enriched_score = round(max(0.0, min(100.0, full_weighted_sum)), 2)
            candidate.enriched_score = enriched_score

            explanations["demand"] = f"Score {demand_score:.1f}: {demand_reason}"
            explanations["competition"] = (
                f"Penalty score {competition_penalty_val:.1f}: {comp_reason}"
            )
            explanations["enriched_formula"] = (
                f"{W_DEMAND}*demand({demand_score:.1f}) + {W_VISUAL}*visual({visual_score:.1f}) + "
                f"{W_FRESHNESS}*freshness({freshness_score:.1f}) + {W_NOVELTY}*novelty({novelty_score:.1f}) + "
                f"{W_SOURCE_PRIORITY}*source_priority({source_priority_score:.1f}) + "
                f"{W_CURIOSITY}*curiosity({curiosity_score:.1f}) - "
                f"{W_COMPETITION}*competition({competition_penalty_val:.1f}) = {enriched_score:.2f}"
            )
            enrichment_status = "ENRICHED"
            demand_val = demand_score
            competition_val = competition_penalty_val
        else:
            explanations["demand"] = "NOT_CHECKED: YouTube public demand enrichment unobserved."
            explanations["competition"] = (
                "NOT_CHECKED: YouTube competition unknown (zero competition never substituted)."
            )
            enrichment_status = "NOT_CHECKED"
            demand_val = None
            competition_val = None

        # Populate score details
        candidate.score_details = CandidateScore(
            novelty=novelty_score,
            visual_potential=visual_score,
            scientific_depth=source_priority_score,
            public_curiosity=curiosity_score,
            editorial_suitability=editorial_score,
            mechanism_clarity=mech_score,
            demand=demand_val,
            competition=competition_val,
            enrichment_status=enrichment_status,
            composite_score=enriched_score if enriched_score is not None else preliminary_score,
            score_explanations=explanations,
        )

        return candidate

    def _compute_visual(self, text: str) -> tuple[float, str]:
        """Evaluate cinematic visual potential."""
        boost_matches = set(VISUAL_BOOST_REGEX.findall(text))
        penalty_matches = set(VISUAL_PENALTY_REGEX.findall(text))

        score = 50.0  # baseline
        score += min(40.0, len(boost_matches) * 10.0)
        score -= min(35.0, len(penalty_matches) * 15.0)
        score = max(5.0, min(95.0, score))

        reasons = []
        if boost_matches:
            reasons.append(f"Visual cues: {', '.join(sorted(boost_matches)[:4])}")
        if penalty_matches:
            reasons.append(f"Policy/status penalties: {', '.join(sorted(penalty_matches)[:3])}")
        if not reasons:
            reasons.append("Neutral visual scale")

        return score, "; ".join(reasons)

    def _compute_editorial_suitability(
        self, text: str, visual_score: float, curiosity_score: float
    ) -> tuple[float, float, str]:
        """Evaluate editorial suitability and physical mechanism clarity (0-100 scale).

        Assesses whether the topic presents a concrete cause-to-effect physical mechanism
        rather than dense theoretical abstraction or procedural parameter studies.
        """
        mech_matches = set(MECHANISM_BOOST_REGEX.findall(text))
        abstract_penalties = set(DENSE_ABSTRACT_PENALTY_REGEX.findall(text))

        mech_score = 50.0
        mech_score += min(45.0, len(mech_matches) * 15.0)
        mech_score -= min(40.0, len(abstract_penalties) * 20.0)
        mech_score = max(10.0, min(95.0, mech_score))

        # Editorial suitability combines mechanism clarity, visual cues, and curiosity
        editorial_score = 0.50 * mech_score + 0.30 * visual_score + 0.20 * curiosity_score
        if abstract_penalties:
            editorial_score = max(10.0, editorial_score - len(abstract_penalties) * 10.0)
        editorial_score = round(max(10.0, min(95.0, editorial_score)), 1)

        reasons = []
        if mech_matches:
            reasons.append(f"Physical mechanism cues: {', '.join(sorted(mech_matches)[:4])}")
        if abstract_penalties:
            reasons.append(
                f"Abstract/meta-study penalties: {', '.join(sorted(abstract_penalties)[:3])}"
            )
        if not reasons:
            reasons.append("Standard mechanism baseline")

        return editorial_score, mech_score, "; ".join(reasons)

    def _compute_curiosity(self, text: str) -> tuple[float, str]:
        """Evaluate curiosity, counterintuitive phenomena, or mysteries."""
        matches = set(CURIOSITY_BOOST_REGEX.findall(text))
        score = 50.0  # baseline
        score += min(45.0, len(matches) * 15.0)
        score = max(10.0, min(95.0, score))

        if matches:
            reason = f"Curiosity cues: {', '.join(sorted(matches)[:4])}"
        else:
            reason = "Standard scientific curiosity baseline"
        return score, reason

    def _compute_novelty(self, text: str) -> tuple[float, str]:
        """Evaluate breakthrough novelty and discovery indicators."""
        matches = set(NOVELTY_BOOST_REGEX.findall(text))
        score = 50.0  # baseline
        score += min(45.0, len(matches) * 15.0)
        score = max(10.0, min(95.0, score))

        if matches:
            reason = f"Novelty cues: {', '.join(sorted(matches)[:4])}"
        else:
            reason = "Standard novelty baseline"
        return score, reason

    def _compute_freshness(
        self,
        candidate: Candidate,
        novelty_score: float,
        curiosity_score: float,
        now: datetime,
    ) -> tuple[float, str]:
        """Compute freshness with protection for high-novelty/curiosity evergreen science topics."""
        pub_date = candidate.published_at or candidate.retrieved_at
        age_days = max(0.0, (now - pub_date).total_seconds() / 86400.0)

        # Standard recency decay
        if age_days <= 1.0:
            base_score = 100.0
        elif age_days <= 3.0:
            base_score = 90.0
        elif age_days <= 7.0:
            base_score = 80.0
        elif age_days <= 14.0:
            base_score = 70.0
        elif age_days <= 30.0:
            base_score = 60.0
        elif age_days <= 90.0:
            base_score = 45.0
        else:
            base_score = max(15.0, 45.0 - (age_days - 90.0) * 0.2)

        # Evergreen floor evaluation
        is_evergreen = (
            novelty_score >= 70.0
            or curiosity_score >= 70.0
            or "evergreen" in (candidate.summary or "").lower()
            or candidate.provider == "nasa_apod"
        )

        if is_evergreen and base_score < self.evergreen_freshness_floor:
            final_score = self.evergreen_freshness_floor
            reason = f"Age {age_days:.1f} days; evergreen topic floor applied ({self.evergreen_freshness_floor:.0f})"
        else:
            final_score = base_score
            reason = f"Age {age_days:.1f} days (published: {pub_date.strftime('%Y-%m-%d')})"

        return final_score, reason

    def _compute_source_priority(self, candidate: Candidate) -> tuple[float, str]:
        """Evaluate source credibility and institutional priority."""
        source_key = (candidate.source or "").lower().replace("-", "_").replace(" ", "_")
        provider_key = (candidate.provider or "").lower()

        score = SOURCE_PRIORITY_MAP.get(source_key, SOURCE_PRIORITY_MAP.get(provider_key, 65.0))
        return score, f"Source '{candidate.source or candidate.provider}' priority"

    def _compute_demand(self, signals: YouTubeComparisonSignals) -> tuple[float, str]:
        """Compute demand component from YouTube public comparison metrics."""
        log10_views = signals.log10_median_views or 0.0
        # 100k views (log10=5) -> 75, 1M views (log10=6) -> 90
        demand_score = min(100.0, max(0.0, log10_views * 15.0 + signals.channel_diversity * 10.0))
        reason = (
            f"Median views ~{signals.median_views:,.0f} (log10={log10_views:.2f}), "
            f"channel diversity {signals.channel_diversity:.2f}"
        )
        return demand_score, reason

    def _compute_competition(self, signals: YouTubeComparisonSignals) -> tuple[float, str]:
        """Compute competition penalty component (0 - 100 scale)."""
        # More sampled videos and more recent coverage indicates saturation/competition
        sample_density = min(1.0, signals.sample_size / 10.0)
        recent_density = min(1.0, signals.recent_results_count / 5.0)

        comp_score = (sample_density * 60.0) + (recent_density * 40.0)
        reason = (
            f"Sample density {signals.sample_size}/10, "
            f"recent results {signals.recent_results_count}/5"
        )
        return comp_score, reason


def tie_break_key(
    candidate: Candidate, enriched: bool = False
) -> tuple[float, float, float, float, str]:
    """Deterministic tie-breaking key for candidate ranking.

    Order:
    1. Score (enriched if enriched and present, else preliminary) [highest first]
    2. Novelty potential [highest first]
    3. Visual potential [highest first]
    4. Publication timestamp / freshness [most recent first]
    5. Candidate ID [lexicographical ascending]

    Used with reverse=False (ascending sort):
    Returns (-score, -novelty, -visual, -timestamp, candidate.id).
    """
    score = (
        candidate.enriched_score
        if (enriched and candidate.enriched_score is not None)
        else (candidate.preliminary_score or 0.0)
    )

    details = candidate.score_details
    novelty = details.novelty if details and details.novelty is not None else 0.0
    visual = details.visual_potential if details and details.visual_potential is not None else 0.0

    dt = candidate.published_at or candidate.retrieved_at
    timestamp = dt.timestamp() if dt else 0.0

    return (-score, -novelty, -visual, -timestamp, candidate.id)


def rank_candidates(candidates: list[Candidate], enriched: bool = False) -> list[Candidate]:
    """Sort candidates using the deterministic tie-breaking key."""
    return sorted(candidates, key=lambda c: tie_break_key(c, enriched=enriched))
