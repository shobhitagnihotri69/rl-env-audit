# Report card: SETA env (CAMEL-AI)

Source: https://github.com/camel-ai/seta-env

- Tasks audited: **1376** (statically), **76** executed in Docker
- Conclusive runs: **68**; clean: **67** (99% of conclusive)
- Flagged with a defect: **1** (0% of all tasks)

| Verdict | Tasks |
|---|---|
| Verifier accepts outputs with wrong values | 1 |
| Inconclusive (sandbox network or setup) | 8 |
| Not run | 1300 |
| Passed every check | 67 |

## Flagged tasks

### `28`: Verifier accepts outputs with wrong values
- **Reviewed by hand:** Confirmed. The tests check only the report's structure (a 'commands' dict with at least 5 entries, a 'differences' list with at least 3 non-empty descriptions), not whether any recorded exit code, count or output is true.
- **Verifier accepts outputs with wrong values.** Every digit in the output files the tests read was changed (or, with no digits, half the lines were dropped), and the verifier still gave full reward.
  - `/app/apt_comparison_report.json`

## Flags cleared on review

- `1145` (auto: Inconclusive (sandbox network or setup)): Not a defect. Emptying the PDF still passed because the verifier re-runs the generator and checks the new PDF.

## Tests that pass before the agent does anything

These verifiers are all-or-nothing, but some of their individual tests already pass on the untouched environment, which means those tests carry no signal.

| Task | Tests passing on no-op |
|---|---|
| `117` | 2 of 3 |
| `2` | 2 of 3 |
| `290` | 2 of 3 |
| `169` | 1 of 2 |
| `1374` | 1 of 3 |
| `331` | 1 of 3 |
| `36` | 1 of 3 |
| `47` | 1 of 3 |
| `756` | 1 of 3 |
| `769` | 1 of 3 |
| `77` | 1 of 3 |
| `806` | 1 of 4 |
| `843` | 1 of 4 |

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S013 Verifier downloads things at grading time | info | 1357 |
| S010 Base image not pinned | info | 73 |
| S009 Verifier expects outputs the instruction never names | warn | 61 |
| S016 Multi-container task | info | 5 |
| S008 Python tests contain no assertions | warn | 1 |
| S008 Tests only check that files exist | warn | 1 |

