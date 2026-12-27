# Formal evaluation readiness checklist

**Status: not ready for formal evaluation.** Handoff 3A adds development-tested primitives only. No freeze, formal population, formal seed, answer key, commitment, or evaluation execution exists in this repository.

| Gate | Current status | Evidence / remaining work |
| --- | --- | --- |
| Protocol population and ABBA manifest | Implemented at contract level | `validate_evaluation_manifest`; development metadata tests |
| Deterministic matching and stratified allocation | Development implementation | Reuses `matching.py`; criteria remain pending researcher approval |
| Development-only generator validation | Implemented | `tests/test_evaluation_generation.py`; no formal recipes |
| Ten-stage lifecycle primitives | Implemented with test fixture | `evaluation_lifecycle.py`; no researcher CLI/UI integration |
| Protected local storage and delayed reference access | Primitive implemented | Temporary-directory integration test; local access is not independent custody |
| Freeze configuration completeness | Partial | Shape/presence checks exist; actual settings collection and adapter enforcement are not integrated |
| Controlled manual and agent execution | Not implemented | Must integrate current workflows, frozen assignment, evidence, retry and interruption policy |
| Researcher Evaluation workspace | Not implemented | Streamlit workspace remains locked placeholder |
| Reference completeness review | Not established | Requires independently authored complete references and independent positive/negative development validation |
| Post-execution economics and reproducibility export | Not implemented | Existing scorer is called after release; full case/block/category/economic reconstruction is absent |
| Independent custody and public commitment procedure | Not established | Local file permissions and hashes do not prove custody; no commitment was published |
| Browser verification of stale completion label | Not established | Not reproduced by source inspection; browser rehearsal remains outstanding |
| Researcher decisions | Pending | All 13 lifecycle decisions in `RESEARCH_DECISIONS` must receive documented evidence-backed approval/no-go |

## Prohibited until separate authorization

- Do not call `generate_authorized_population` with real recipes.
- Do not provide evaluation recipes, generate an evaluation seed, or create the protected answer key.
- Do not freeze configuration, register a real commitment, or start controlled execution.
- Do not expose workflow comparisons or findings.

The next step is independent acceptance review of the development implementation and the documented gaps. Formal execution remains blocked until researcher decisions are recorded and all missing operator, workflow, analysis, and custody integration is validated.
