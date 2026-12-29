# Report card: Terminal-Bench Pro (Alibaba)

Source: https://github.com/alibaba/terminal-bench-pro

- Tasks audited: **200** (statically), **28** executed in Docker
- Conclusive runs: **27**; clean: **26** (96% of conclusive)
- Flagged with a defect: **1** (0% of all tasks)

| Verdict | Tasks |
|---|---|
| Verifier accepts outputs with wrong values | 1 |
| Inconclusive (sandbox network or setup) | 1 |
| Not run | 172 |
| Passed every check | 26 |

## Flagged tasks

### `merge-git-bundles-and-implement-transform`: Verifier accepts outputs with wrong values
- **Reviewed by hand:** Confirmed on two runs. The instruction asks for README.md and config/settings.json to be merged; the tests only check that settings.json is a JSON object and that README.md exists, so wrong merged values still pass all 65 tests.
- **Verifier accepts outputs with wrong values.** Every digit in the output files the tests read was changed (or, with no digits, half the lines were dropped), and the verifier still gave full reward.
  - `/app/workspace/README.md`
  - `/app/workspace/config/settings.json`
  - `/app/workspace/feature_b.txt`
  - `/app/workspace/feature_c.txt`

## Tests that pass before the agent does anything

These verifiers are all-or-nothing, but some of their individual tests already pass on the untouched environment, which means those tests carry no signal.

| Task | Tests passing on no-op |
|---|---|
| `fix-neural-net-weight-init` | 21 of 24 |
| `fix-game-server-turn-race-condition` | 13 of 15 |
| `stabilize-neural-network-training` | 11 of 13 |
| `fix-docker-python-dependency-conflicts` | 42 of 52 |
| `fix-web-app-security-vulnerability` | 24 of 41 |
| `improve-code-similarity-feature-extraction` | 7 of 13 |
| `setup-ubuntu-vm-ssh-key-auth` | 4 of 12 |
| `build-qemu-arm-user-emulator` | 3 of 12 |
| `diagnose-and-repair-broken-pip-installation` | 7 of 37 |
| `parse-bitcoin-tx-to-json` | 2 of 15 |
| `reproducible-latex-pdf-build-script` | 2 of 19 |
| `implement-nonogram-solver` | 1 of 12 |
| `detect-and-mitigate-ssti` | 1 of 14 |
| `reverse-engineer-physics-simulator` | 1 of 14 |
| `polyglot-text-stats-script` | 1 of 16 |
| `merge-git-bundles-and-implement-transform` | 1 of 65 |

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S013 Verifier downloads things at grading time | info | 198 |
| S009 Verifier expects outputs the instruction never names | warn | 15 |
| S015 Instruction is a long step list | info | 10 |
| S005 Verifier code is copied into the agent's image | warn | 1 |

