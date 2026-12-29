# Report card: OpenThoughts-TBLite

Source: https://github.com/open-thoughts/OpenThoughts-TBLite

- Tasks audited: **100** (statically), **18** executed in Docker
- Conclusive runs: **16**; clean: **15** (94% of conclusive)
- Flagged with a defect: **1** (1% of all tasks)

| Verdict | Tasks |
|---|---|
| Reference solution fails its own verifier | 1 |
| Inconclusive (sandbox network or setup) | 2 |
| Not run | 82 |
| Passed every check | 15 |

## Flagged tasks

### `protein-sequence`: Reference solution fails its own verifier
- **Reviewed by hand:** Confirmed on four fresh runs (two audits). solve.sh finishes, but tests/ref_eval.py reports that clean_train.fasta is missing 1 expected sequence, so the reference scores 0. No network errors in either log.
- **Reference solution fails its own verifier.** The reference solution scored 0, so correct agents can be marked wrong.
  - `Processed 5 unique sequences for training Processed 5 unique sequences for testing  [envaudit] ... Processed 5 unique sequences for training Processed 5 unique sequences for testing`
  - `[EVAL] clean_train.fasta: Missing 1 expected sequences:   - DQASPIADFDRPQVKV... [EVAL] clean_train.fasta does not match expected content. [TEST] Evaluation failed.  [envaudit] ... [EVAL] clean_train.fasta: Missing 1 expected sequences:   - DQASPIADFDRPQVKV... [EVAL] clean_train.fasta does not match `

## Tests that pass before the agent does anything

These verifiers are all-or-nothing, but some of their individual tests already pass on the untouched environment, which means those tests carry no signal.

| Task | Tests passing on no-op |
|---|---|
| `fix_async_worker_queue` | 6 of 11 |
| `maven-slf4j-conflict` | 2 of 10 |
| `service-deployment-wave-planner` | 2 of 35 |
| `chained-forensic-extraction_20260101_011957` | 2 of 38 |
| `neutron-submission` | 1 of 71 |

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S013 Verifier downloads things at grading time | info | 56 |
| S015 Instruction is a long step list | info | 7 |
| S008 Python tests contain no assertions | warn | 2 |
| S005 Verifier code is copied into the agent's image | warn | 1 |
| S009 Verifier expects outputs the instruction never names | warn | 1 |

## Near-duplicate instructions (2 pairs)

- `pandas-numpy-data-analysis` and `word-derangement-mapping` (97% overlap)
- `publisher-market-analysis` and `publisher-market-analysis-v2` (92% overlap)

