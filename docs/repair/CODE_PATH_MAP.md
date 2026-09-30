# Confirmed Code-Path Map — Active Pipeline & Failure Points

**Audit Date:** September 25, 2026  
**Audited Batch:** `batch_20260924_180345_680936`  
**Active Execution Configuration:** `CLI` -> `BatchOrchestrator` -> `LangGraphOrchestrator` (`engine="langgraph"`, `routing_mode="agent"`) -> `Exporter`

---

## 1. High-Level Active Execution Flow

```
[CLI: python -m app batch-generate --live --engine langgraph --routing-mode agent]
   │
   ▼
[app/cli.py :: handle_batch_generate]
   │
   ▼
[app/workflow/batch_orchestrator.py :: BatchOrchestrator.execute]
   │  • Discovers & freezes pool of candidates (DiscoveryOrchestrator)
   │  • Initializes BatchCheckpoint & saves to SQLite
   │  • Loops candidate by candidate:
   │      - Builds WorkflowContext (OMITS research_service!)
   │      - Invokes LangGraphOrchestrator
   │
   ▼
[app/workflow/graph_orchestrator.py :: LangGraphOrchestrator.execute]
   │  • Injects services into RunnableConfig["configurable"] (research_service is None!)
   │  • Invokes compiled LangGraph candidate state machine
   │
   ▼
[app/workflow/nodes.py :: Candidate Graph Execution]
   │
   ├─► [eligibility_node] -> Concept deduplication & eligibility check
   │
   ├─► [research_node]  <--- **FAILURE POINT 1: Evidence Never Retrieved**
   │      • Checks `services.get("research_service")` -> None
   │      • Falls back to mock ResearchPacket:
   │          claim_id="claim_1"
   │          claim_text=f"Research claim for {candidate.title}"
   │          evidence_references=[]
   │          source_documents=[]
   │          decision="proceed"
   │      • Note: Even if passed, calls nonexistent `gather_research()`
   │
   ├─► [hook_node] -> Generates 5 hooks referencing placeholder claim
   │
   ├─► [script_node] -> Builds creative brief; drafts variant_1 & variant_2
   │
   ├─► [storyboard_node] -> Generates 6-12 visual scenes anchored to script
   │
   ├─► [coordinator_node]  <--- **FAILURE POINT 2: Coordinator Version Rejections**
   │      • LLMCoordinator prompts creative model for next action
   │      • LLM proposes TargetArtifactVersions (e.g. research_v=1)
   │      • PolicyEngine validates against state versions (research_v=0)
   │      • 51 of 78 actions REJECTED with "expected 0, got 1"; falls back to default
   │
   ├─► [review_node] -> Structural, factual, and editorial assessment
   │      • Script selector uniformly chooses variant_1 (13/13 packages)
   │
   └─► [coordinator_node] -> Recommends completion
   │
   ▼
[app/workflow/graph_orchestrator.py :: State Mapping] <--- **FAILURE POINT 3: Usage Dropped**
   │  • Converts final_state to WorkflowResult
   │  • RunManifest instantiated with hardcoded `usage_summary=[]`
   │  • Sets created_at == completed_at; run_id="run_default"
   │
   ▼
[app/export/exporter.py :: export_production_package] <--- **FAILURE POINT 4: Export Divergence & Vacuous PASS**
   │  • Serializes 10 core artifacts + export_receipt.json
   │  • Divergence: payload.json gets scene negative_prompt=null;
   │    image_prompts.md gets default text fallback string
   │
   ▼
[app/export/exporter.py :: validate_exported_package]
      • Layer 6 (Evidence Excerpts): Loops over empty evidence_references;
        0 issues recorded -> evaluates to PASS!
      • Layer 7 (Factual Audit): No issues in validation.json -> evaluates to PASS!
```

---

## 2. Detailed Stage-by-Stage Trace & Code Locations

### Stage 1: CLI Dispatch
* **Source:** [`app/cli.py:1336-1374`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/cli.py#L1336-L1374)
* **Function:** `handle_batch_generate(args)`
* **Parameters Passed:** `target=14`, `max_attempts=30`, `is_live=True`, `engine="langgraph"`, `routing_mode="agent"`.
* **Database:** Initializes `DatabaseManager` (`data/ideation.db`).
* **Next Component:** Instantiates `BatchOrchestrator(db_manager=db, output_dir="output")` and calls `orch.execute(...)`.

### Stage 2: Batch Orchestration
* **Source:** [`app/workflow/batch_orchestrator.py:175-470`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/batch_orchestrator.py#L175-L470)
* **Function:** `BatchOrchestrator.execute(...)`
* **Behavior:**
  * Freezes pool of 28 candidate entries into `checkpoint.frozen_pool`.
  * Creates checkpoint row in table `batch_runs` in `data/ideation.db`.
  * Iterates candidate by candidate:
    ```python
    project_id = f"proj_{entry.candidate_id}_{_utcnow().strftime('%Y%m%d_%H%M%S')}"
    ctx = WorkflowContext(
        run_id=f"run_{project_id}",
        project_id=project_id,
        llm_gateway=llm_gateway,
        db_manager=self.db_manager,
        output_directory=batch_folder,
        is_fixture_demo=not checkpoint.is_live,
    )
    ```
  * **ROOT CAUSE NOTICE:** Notice that `ctx` is initialized **WITHOUT** `research_service`. `research_service` defaults to `None`.
  * Instantiates `LangGraphOrchestrator(context=ctx, routing_mode=checkpoint.routing_mode)`.

### Stage 3: LangGraph Orchestrator & Node Injection
* **Source:** [`app/workflow/graph_orchestrator.py:25-121`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/graph_orchestrator.py#L25-L121)
* **Function:** `LangGraphOrchestrator.execute(candidate)`
* **Behavior:**
  * Builds `initial_state` with `artifact_versions={"research_v": 0, "hook_v": 0, "script_v": 0, "storyboard_v": 0, "review_v": 0}`.
  * Injects services into RunnableConfig:
    ```python
    config = {
        "configurable": {
            "llm_gateway": self.ctx.llm_gateway,
            "research_service": self.ctx.research_service,  # None!
            "db_manager": self.ctx.db_manager,
            "budget_service": self.ctx.budget_service,
            "settings": self.settings,
        }
    }
    ```
  * Invokes `self.graph.invoke(initial_state, config=config)`.

### Stage 4: Research Node Execution (Defect: Evidence Never Retrieved)
* **Source:** [`app/workflow/nodes.py:164-228`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/nodes.py#L164-L228)
* **Function:** `research_node(state, config)`
* **Diagnosis:**
  * Extracts `research_svc = services.get("research_service")`.
  * Because `research_svc is None`:
    ```python
    central_claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text=f"Research claim for {candidate_obj.title}",
        status=EvidenceStatus.SUPPORTED,
    )
    research_packet = ResearchPacket(
        candidate_id=candidate_obj.id,
        central_claim=central_claim,
        claim_ledger=[central_claim],
        decision="proceed",
    )
    ```
  * **Secondary defect in code:** Even if `research_svc` had been passed, line 189 calls `research_svc.gather_research(...)`. But `ResearchService` in `app/research/service.py` defines `conduct_research(...)`, not `gather_research(...)`! Calling `gather_research` would crash with `AttributeError`.
  * **Conclusion:** Real research was **never retrieved** in the LangGraph batch path.

### Stage 5: Generation Stages (Hooks, Brief, Script, Storyboard)
* **Hooks:** [`app/workflow/nodes.py:230-264`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/nodes.py#L230-L264) — generates 5 hooks referencing placeholder `claim_1`.
* **Creative Brief:** [`app/generation/scripts.py:136-200`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/generation/scripts.py#L136-L200) — extracts `supported_claims` from the mock research packet (`claim_1` only, empty uncertainties).
* **Script Generation:** Generates 2 variants (`variant_1`, `variant_2`) using `gpt-4o`.
* **Storyboard:** Generates 6–12 scenes with character spans and phrase triggers.

### Stage 6: Coordinator Action Selection (Defect: Version Contract Rejections)
* **Source:** [`app/workflow/coordinator.py:341-389`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/coordinator.py#L341-L389)
* **Function:** `LLMCoordinator.decide_next_action(state, policy_engine)`
* **Diagnosis:**
  * Coordinator prompt context presents current versions: `{"research_v": 0, ...}`.
  * When queried for next action, the LLM outputs `TargetArtifactVersions(research_v=1)`.
  * `CoordinatorPolicyEngine.validate_action` compares:
    ```python
    if k in versions and versions[k] != v:
        return False, f"Target version mismatch for {k}: expected {versions[k]}, got {v}"
    ```
  * Expected version was 0; proposed target was 1. Action is REJECTED.
  * System falls back to `permissible[0]`.
  * Traces record: `"LLM proposed invalid action (Target version mismatch for research_v: expected 0, got 1); fell back to policy default."` (51 of 78 records).
  * **Distinction:** Commit `e2931a4` introduced the Pydantic model `TargetArtifactVersions` to satisfy OpenAI Strict Mode. It did NOT fix this prompt/validator contract defect.

### Stage 7: Review & Script Selection (Defect: variant_1 Selection & Scoring)
* **Source:** [`app/workflow/nodes.py:460-520`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/nodes.py#L460-L520)
* **Function:** `review_node(state, config)`
* **Diagnosis:**
  * Multi-stage review assesses structural validity, claim audit, and editorial quality.
  * Script selector chose `variant_1` in 13 of 13 packages.
  * Claim audit evaluates script assertions against `research_packet.claim_ledger`. Because the script only cited `claim_1`, no contradiction is flagged.

### Stage 8: State Mapping & Manifest Telemetry (Defect: Usage Dropped)
* **Source:** [`app/workflow/graph_orchestrator.py:156-173`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/graph_orchestrator.py#L156-L173)
* **Diagnosis:**
  ```python
  manifest = RunManifest(
      project_id=project_id,
      candidate_id=candidate.id,
      completed_at=utc_now(),
      validation_issues=[],
      ready_for_review=True,
      is_fixture_demo=self.ctx.is_fixture_demo,
      usage_summary=[],  # <--- HARDCODED EMPTY LIST!
      ...
  )
  ```
  Usage recorded in `ctx.llm_gateway` or `budget_service` is **dropped** during state mapping. Every exported `manifest.json` reports 0 calls, 0 tokens, 0 cost.

### Stage 9: Packaging & Exporter Validation (Defect: Negative Prompt Mismatch & Vacuous PASS)
* **Source:** [`app/export/exporter.py:83-258`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/export/exporter.py#L83-L258)
* **Diagnosis:**
  1. **Negative Prompt Mismatch:**
     * `temp_dir / "payload.json"` serializes `IdeationPayload` where each `scene.negative_prompt` is `None`.
     * `temp_dir / "image_prompts.md"` renders via `_build_image_prompts_markdown` which uses fallback:
       `f"- **Negative Prompt:** {scene.negative_prompt or DEFAULT_NEGATIVE_PROMPT}"`
       where `DEFAULT_NEGATIVE_PROMPT = "text, watermark, labels, blur, distorted anatomy, cartoonish, 2D illustration"`.
  2. **Vacuous Validation PASS:**
     * In `validate_exported_package` ([`app/export/exporter.py:905-938`](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/export/exporter.py#L905-L938)):
       ```python
       for claim in claim_ledger:
           for ev_ref in claim.get("evidence_references", []):
               # Loops 0 times when evidence_references == []
               ...
       if layer_issues["evidence_excerpts"]:
           layer_statuses["evidence_excerpts"] = ValidationLayerStatus.FAIL
       else:
           layer_statuses["evidence_excerpts"] = ValidationLayerStatus.PASS
       ```
       An empty evidence list produces 0 issues, assigning `ValidationLayerStatus.PASS` and reporting: `"All citations verified as EXACT or NORMALIZED_EXACT"`.

---

## 3. Summary of Failure Classifications

| Failure | Stage | Code File & Line | Cause Classification |
| :--- | :--- | :--- | :---: |
| **Placeholder Claims & Empty Sources** | Research | `app/workflow/batch_orchestrator.py:390`, `app/workflow/nodes.py:175-188` | **`CONFIRMED_CODE_CAUSE`**: `research_service` was omitted in `WorkflowContext`; fallback created mock packet. Also, `gather_research` method name does not exist. |
| **Vacuous PASS on Empty Evidence** | Export Validation | `app/export/exporter.py:919-937, 1783-1856` | **`CONFIRMED_CODE_CAUSE`**: Exporter validation loops over evidence references; empty array produces 0 errors and sets status to PASS. |
| **Coordinator Version Rejections** | Coordinator | `app/workflow/coordinator.py:277-284, 341-389` | **`CONFIRMED_CODE_CAUSE`**: LLM proposed next target version (1) while policy engine compared against current version (0). Schema fix (`TargetArtifactVersions`) is separate and did not fix version check. |
| **Missing Manifest Token Accounting** | State Mapping | `app/workflow/graph_orchestrator.py:163` | **`CONFIRMED_CODE_CAUSE`**: `usage_summary=[]` hardcoded in `LangGraphOrchestrator` when creating `RunManifest`. |
| **Negative Prompt Divergence** | Exporter Markdown | `app/export/exporter.py:382, 194-224` | **`CONFIRMED_CODE_CAUSE`**: Payload stores `None`; Markdown builder uses hardcoded fallback string. |
| **Weak Reviewer Scoring / Variant 1 Bias** | Review Node | `app/validation/quality.py`, `app/workflow/nodes.py:460` | **`CONFIRMED_SYMPTOM_SUSPECTED_ANCHORING`**: gpt-4o prompt anchoring and first-position bias; needs blinded evaluation in M5. |
| **Missing Batch Summary in Archive** | Batch Export | `app/workflow/batch_orchestrator.py:256` | **`CONFIRMED_CODE_CAUSE`**: Double-folder prefix `batch_batch_*` placed summary outside candidate output directory. Fixed in `70b8abe`. |
