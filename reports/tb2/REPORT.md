# Report card: Terminal-Bench 2.0

Source: https://github.com/laude-institute/terminal-bench-2

- Tasks audited: **89** (statically), **89** executed in Docker
- Conclusive runs: **62**; clean: **60** (97% of conclusive)
- Flagged with a defect: **2** (2% of all tasks)

| Verdict | Tasks |
|---|---|
| Verifier accepts outputs with wrong values | 1 |
| Reference solution fails its own verifier | 1 |
| Inconclusive (sandbox network or setup) | 27 |
| Passed every check | 60 |

## Flagged tasks

### `openssl-selfsigned-cert`: Verifier accepts outputs with wrong values
- **Reviewed by hand:** Confirmed, minor. The instruction asks verification.txt to hold the subject, validity dates and SHA-256 fingerprint; the tests only look for the Common Name and Organization strings, so wrong dates and a wrong fingerprint still pass.
- **Verifier accepts outputs with wrong values.** Every digit in the output files the tests read was changed (or, with no digits, half the lines were dropped), and the verifier still gave full reward.
  - `/app/ssl/verification.txt`

### `build-cython-ext`: Reference solution fails its own verifier
- **Reviewed by hand:** Confirmed on four fresh runs (two audits). 10 of 11 tests pass; test_pyknotid_repository_tests, which runs the pyknotid repo's own test suite, fails. solve.sh pins cython and setuptools but runs `pip install -e .`, so the other dependencies float; that is the likely cause. A result like this can change with the day it runs.
- **Reference solution fails its own verifier.** The reference solution scored 0, so correct agents can be marked wrong.
  - `pytest: 10 passed, 1 failed`
  - `d conflicting behaviour with the system package manager, possibly rendering your system unusable. It is recommended to use a virtual environment instead: https://pip.pypa.io/warnings/venv. Use the --root-user-action option if you know what you are doing and want to suppress this warning.  [notice] A`
  - `st_pyknotid_core_import PASSED ../tests/test_outputs.py::test_chelpers_cython_extension PASSED ../tests/test_outputs.py::test_ccomplexity_cython_extension PASSED ../tests/test_outputs.py::test_cinvariants_cython_extension PASSED ../tests/test_outputs.py::test_chelpers PASSED ../tests/test_outputs.py`

## Flags cleared on review

- `break-filter-js-from-html` (auto: Verifier accepts outputs with wrong values): Not a defect. out.html is an XSS payload and the verifier checks, in a real browser, that it still fires an alert after filtering. Changing its digits does not stop it working, so passing is correct. (The verifier copy at /app/test_outputs.py is intended: the instruction tells the agent to run it.)
- `modernize-scientific-stack` (auto: Verifier accepts outputs with wrong values): Not a defect. The changed file is requirements.txt, which the task only needs to exist; the analysis script itself is checked by output.

## Tests that pass before the agent does anything

These verifiers are all-or-nothing, but some of their individual tests already pass on the untouched environment, which means those tests carry no signal.

| Task | Tests passing on no-op |
|---|---|
| `largest-eigenval` | 23 of 27 |
| `custom-memory-heap-crash` | 5 of 6 |
| `git-leak-recovery` | 4 of 5 |
| `overfull-hbox` | 3 of 4 |
| `circuit-fibsqrt` | 2 of 3 |
| `video-processing` | 2 of 5 |
| `cobol-modernization` | 1 of 3 |
| `fix-code-vulnerability` | 2 of 6 |
| `install-windows-3.11` | 1 of 3 |
| `mcmc-sampling-stan` | 2 of 6 |
| `query-optimize` | 2 of 6 |
| `sanitize-git-repo` | 1 of 3 |
| `winning-avg-corewars` | 1 of 3 |
| `prove-plus-comm` | 1 of 4 |
| `tune-mjcf` | 1 of 4 |
| `pytorch-model-recovery` | 1 of 5 |
| `llm-inference-batching-scheduler` | 1 of 6 |
| `portfolio-optimization` | 1 of 6 |
| `rstan-to-pystan` | 1 of 6 |
| `build-cython-ext` | 1 of 11 |

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S013 Verifier downloads things at grading time | info | 89 |
| S009 Verifier expects outputs the instruction never names | warn | 2 |
| S005 Verifier code is copied into the agent's image | warn | 1 |

