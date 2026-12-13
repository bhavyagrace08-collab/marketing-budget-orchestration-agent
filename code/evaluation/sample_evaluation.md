# Agent Evaluation Report (sample)

- **Generated (UTC):** 2026-12-12T18:44:46.791357+00:00
- **Cases evaluated:** 37

## Summary

| Metric | Count | Share |
| --- | ---: | ---: |
| PASS | 20 | 54.1% |
| PASS_WITH_WARNINGS | 17 | 45.9% |
| FAIL | 0 | 0.0% |
| Layer 1 · Retrieval (no hard error) | 37 | 100.0% |
| Layer 2 · Grounding & Comparisons (no hard error) | 37 | 100.0% |
| Layer 3 · Policy, Budget & Schema (no hard error) | 37 | 100.0% |
| Self-correction retries triggered (`attempts > 1`) | 3 | 8.1% |
| Safe zero-allocation fallbacks | 0 | 0.0% |
| Average attempts per case | 1.08 | — |

## Worked Sample Benchmark (vs. `dataset/sample_output.csv`)

| Check | Matched | Total | Rate |
| --- | ---: | ---: | ---: |
| Exact funded (ad, scope) set | 37 | 37 | 100.0% |
| Exact allocation USD amounts | 36 | 37 | 97.3% |
| Exact unallocated budget USD | 37 | 37 | 100.0% |
| Analyzed A/B test coverage | 37 | 37 | 100.0% |

### Sample Allocation Differences

- **case_12**: pred={('ad_53', 'scope_46'): 89.0, ('ad_53', 'scope_101'): 36.0} (unalloc=$0.0) vs expected={('ad_53', 'scope_101'): 75.0, ('ad_53', 'scope_46'): 50.0} (unalloc=$0.0)

## Most Frequent Warnings

- (1x) Missing decision_metrics entry for ran pair ad_12@scope_04.
- (1x) Missing decision_metrics entry for ran pair ad_12@scope_103.
- (1x) Missing decision_metrics entry for ran pair ad_12@scope_32.
- (1x) Missing decision_metrics entry for ran pair ad_13@scope_04.
- (1x) Missing decision_metrics entry for ran pair ad_13@scope_103.
- (1x) Missing decision_metrics entry for ran pair ad_13@scope_32.
- (1x) Missing decision_metrics entry for ran pair ad_14@scope_04.
- (1x) Missing decision_metrics entry for ran pair ad_14@scope_103.
- (1x) Missing decision_metrics entry for ran pair ad_14@scope_32.
- (1x) Missing decision_metrics entry for ran pair ad_15@scope_04.

## Per-Case Verdicts

| case_id | verdict | retrieval | grounding | policy_budget | attempts | relevant_steps | reason |
| --- | --- | --- | --- | --- | ---: | --- | --- |
| case_01 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $15 unallocated, 2 grounded citation(s). |
| case_02 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $17 unallocated, 3 grounded citation(s). |
| case_03 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $112 unallocated, 1 grounded citation(s). |
| case_04 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_12@scope_04.; Missing decision_metrics entry for ran pair ad_12@scope_103. |
| case_05 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_18@scope_33.; Missing decision_metrics entry for ran pair ad_18@scope_67. |
| case_06 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $0 unallocated, 2 grounded citation(s). |
| case_07 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 2 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=2; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_28@scope_31.; Missing decision_metrics entry for ran pair ad_28@scope_52. |
| case_08 | PASS_WITH_WARNINGS | WARN | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | Ran ads without cached media analysis: ad_33, ad_36. |
| case_09 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $36 unallocated, 2 grounded citation(s). |
| case_10 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $0 unallocated, 2 grounded citation(s). |
| case_11 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $56 unallocated, 2 grounded citation(s). |
| case_12 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_50@scope_102.; Missing decision_metrics entry for ran pair ad_50@scope_41. |
| case_13 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 0 allocation(s), $200 unallocated, 2 grounded citation(s). |
| case_14 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $3 unallocated, 2 grounded citation(s). |
| case_15 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $101 unallocated, 2 grounded citation(s). |
| case_16 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_67@scope_121.; Missing decision_metrics entry for ran pair ad_67@scope_30. |
| case_17 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_71@scope_114.; Missing decision_metrics entry for ran pair ad_71@scope_13. |
| case_18 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_75@scope_16.; Missing decision_metrics entry for ran pair ad_75@scope_20. |
| case_19 | PASS | PASS | PASS | PASS | 2 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=2; status=passed | All checks passed: 1 allocation(s), $101 unallocated, 2 grounded citation(s). |
| case_20 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $23 unallocated, 2 grounded citation(s). |
| case_21 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_92@scope_89.; Missing decision_metrics entry for ran pair ad_92@scope_97. |
| case_22 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_100@scope_106.; Missing decision_metrics entry for ran pair ad_100@scope_23. |
| case_23 | PASS_WITH_WARNINGS | WARN | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Ran ads without cached media analysis: ad_103, ad_104, ad_106.; Missing decision_metrics entry for ran pair ad_101@scope_06. |
| case_24 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_111@scope_19.; Missing decision_metrics entry for ran pair ad_111@scope_66. |
| case_25 | PASS | PASS | PASS | PASS | 2 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=2; status=passed | All checks passed: 1 allocation(s), $106 unallocated, 2 grounded citation(s). |
| case_26 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Unrecognized source_id(s): scopes.; Missing decision_metrics entry for ran pair ad_117@scope_107. |
| case_27 | PASS_WITH_WARNINGS | PASS | WARN | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | Primary drift on ad_126@scope_26: reported 620.0 vs computed 727.0. |
| case_28 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_130@scope_62.; Missing decision_metrics entry for ran pair ad_130@scope_86. |
| case_29 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $49 unallocated, 2 grounded citation(s). |
| case_30 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Missing decision_metrics entry for ran pair ad_135@scope_03.; Missing decision_metrics entry for ran pair ad_135@scope_116. |
| case_31 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 2 allocation(s), $0 unallocated, 2 grounded citation(s). |
| case_32 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $0 unallocated, 4 grounded citation(s). |
| case_33 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $0 unallocated, 2 grounded citation(s). |
| case_34 | PASS_WITH_WARNINGS | PASS | WARN | WARN | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed_with_warnings | Unrecognized source_id(s): computed_metrics_by_ad_scope.; evidence_refs[2]: source_id 'computed_metrics_by_ad_scope' not in exact case ID list. |
| case_35 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $20 unallocated, 4 grounded citation(s). |
| case_636 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $60 unallocated, 2 grounded citation(s). |
| case_637 | PASS | PASS | PASS | PASS | 1 | tools=get_client_brief,get_case_evidence,get_media_description; attempts=1; status=passed | All checks passed: 1 allocation(s), $30 unallocated, 2 grounded citation(s). |
