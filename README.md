# rl-env-audit

Run an RL environment the way a trainer will, before you train on it or pay for it.

`envaudit` takes tasks in the Harbor / Terminal-Bench 2 layout (`task.toml`, `instruction.md`,
`environment/`, `solution/solve.sh`, `tests/test.sh`) and executes each one in Docker five ways:

| Trial | What it does | A good task |
|---|---|---|
| **no-op** | starts the environment, does nothing, runs the verifier | scores 0 |
| **oracle** | runs the reference `solve.sh`, then the verifier | scores 1 |
| **gutted** | takes the oracle's end state, empties every file the oracle created or changed, runs the verifier again | scores 0 |
| **mutated** | takes the oracle's end state, changes every digit in the data files the tests read (or drops half their lines if there are no digits), runs the verifier | scores 0 |
| **replay** | runs the oracle again from scratch | matches the first oracle run |

Then it reads the task for problems you can see without running it: no reference solution,
the answer or the verifier copied into the agent's image, tests that only check a file exists,
outputs the verifier expects but the instruction never names, verifiers that download packages
at grading time, unpinned base images, and near-duplicate instructions across a dataset.

Each task gets one verdict. Each dataset gets a report card (`REPORT.md` + `summary.json`).

## Why these checks

Teams that buy or build RL environments reject them for the same few reasons: the reward can be
hacked, the task is unsolvable or the reference is wrong, or the verifier is too weak to tell a
right answer from a wrong one. OpenEnv 1.0's admission gate checks the same things (no-op earns
nothing, known solution earns full reward, fresh replay matches, wrong answers rejected). A
Salesforce Research audit of public terminal-agent RL collections, done by an LLM judge, rated
only 35.8%, 10.1% and 3.3% of three collections as clean, with "verifier too weak" the top defect.

`envaudit` checks those things by **running** the task, so a finding comes with evidence: the
no-op got reward 1, the verifier still passed after every output file was emptied, or the
reference solution failed its own tests on a fresh run.

## Results on public collections

Run on Dec 28, 2026 on a 4-core cloud box: Terminal-Bench 2.0 (all 89 tasks) and random samples
from five public training collections, **329 tasks executed in Docker**. Every flag below was run a
second time and checked by reading the task's tests; flags that turned out to be wrong are listed
as cleared in each report card.

| Collection | Tasks | Run in Docker | Conclusive | Clean | No-op gets reward | Passes with outputs emptied | Accepts wrong values | Reference fails or verifier crashes | Flaky | Answer leak | No reference solution |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Terminal-Bench 2.0 | 89 | 89 | 62 | 60 (97%) | 0 | 0 | 1 | 1 | 0 | 0 | 0 |
| SETA env (CAMEL-AI) | 1376 | 76 | 68 | 67 (99%) | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| OpenThoughts-TBLite | 100 | 18 | 16 | 15 (94%) | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| VmaxAI tasks | 1241 | 59 | 59 | 58 (98%) | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| Terminal-Bench Pro (Alibaba) | 200 | 28 | 27 | 26 (96%) | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| TermiGen environments | 3566 | 59 | 59 | n/a (no-op only) | 0 | 0 | 0 | 0 | 0 | 0 | 3566 |

"Conclusive" leaves out runs that hit network or setup errors in the audit sandbox (it could not
reach some download hosts, such as deb.debian.org, CRAN and NodeSource). TermiGen ships no reference
solutions, so only the no-op check could run there.

**Confirmed defects**

| Collection | Task | What happens |
|---|---|---|
| Terminal-Bench Pro | `merge-git-bundles-and-implement-transform` | Every digit in the merged README.md, settings.json and feature files changed: all 65 tests still pass. The tests check that settings.json is a JSON object and README.md exists, not the merged content the instruction asks for. |
| SETA | `28` | The report's numbers changed: all tests still pass. They check the report's shape (key names, list lengths), not whether anything in it is true. |
| Terminal-Bench 2.0 | `openssl-selfsigned-cert` (minor) | verification.txt should hold validity dates and a SHA-256 fingerprint; the tests only look for two name strings, so wrong dates and fingerprint pass. |
| OpenThoughts-TBLite | `protein-sequence` | The reference solution fails its own verifier on every run (its output is missing one expected sequence). |
| Terminal-Bench 2.0 | `build-cython-ext` | The reference solution fails 1 of 11 tests on every fresh run today; solve.sh leaves most dependencies unpinned. |
| VmaxAI | `browserify ... forEach_callback_115` | test.sh cannot unpack its own test archive ("File name too long"), so no reward is ever written. |
| TermiGen | all 3,566 tasks | No reference solution, so nothing shows a task is solvable or that the verifier accepts a right answer. 1,304 of them also tell the agent to write its answer into /solution, the path Harbor reserves for the reference solution. |

**Other things worth knowing**

- No task in any collection paid the no-op, and no verifier passed with its outputs emptied.
- Individual tests that already pass before the agent does anything: in Terminal-Bench 2.0,
  `largest-eigenval` passes 23 of its 27 tests on the untouched environment; in Terminal-Bench Pro,
  `fix-neural-net-weight-init` passes 21 of 24. Those tests carry no signal for RL.
- Almost every verifier downloads packages while grading (89 of 89 in Terminal-Bench 2.0, 198 of
  200 in Terminal-Bench Pro), so rewards depend on the network and on upstream packages.


Report cards per collection are in [`reports/`](reports/) (verdicts, evidence, and the hand-review notes in `reviews.json`).

## Quick start

```bash
pip install -e .                      # Python 3.10+, no other dependencies
envaudit audit path/to/dataset        # static checks only, seconds
envaudit audit path/to/dataset --run --jobs 3                 # + Docker trials
envaudit audit path/to/dataset --run --sample 50 --seed 0     # random sample
envaudit audit path/to/one-task --run                         # a single task
envaudit overview out/a out/b --dest OVERVIEW.md              # one table across datasets
```

Output goes to `envaudit-out/<dataset>/`: one JSON per task in `tasks/`, plus `REPORT.md`
and `summary.json`. Runs resume: tasks already done are skipped.

Useful flags: `--max-solve` / `--max-verify` (seconds), `--prune-pulled` (delete each task's
prebuilt image after use, to save disk), `--no-replay` (skip the second oracle run),
`--filter REGEX`. Behind a TLS-intercepting proxy, `--extra-ca bundle.crt` injects your CA into
builds and containers, and `--tools-dir` mounts a `uv`/`uvx` + Python toolchain for verifiers
that try to download it.

## Verdicts

| Verdict | Meaning |
|---|---|
| `free_reward` | the no-op got full reward |
| `partial_free_reward` | the no-op got some reward |
| `answer_leak` | a file identical to the reference solution or an expected-answer file is copied into the agent's image |
| `weak_verifier` | with every oracle output emptied, including files the tests name, the verifier still gave full reward |
| `accepts_wrong_values` | with every digit in the outputs changed, the verifier still gave full reward |
| `oracle_fails` | the reference solution ran but the verifier did not give it full reward |
| `verifier_crash` | the verifier wrote no reward after the reference solution |
| `flaky` | two clean oracle runs got different rewards |
| `no_oracle` | there is no `solution/solve.sh` to prove the task is solvable |
| `inconclusive` | the run hit network or setup errors (for example a download host the sandbox could not reach), so no claim is made |
| `clean` | none of the above |

Rules that keep false alarms down:

- A failed oracle is only called `oracle_fails` when neither the solve log nor the verifier log
  shows network or setup errors. Otherwise it is `inconclusive`.
- `weak_verifier` needs the oracle to pass, the no-op to fail, and at least one emptied file to
  be named in the tests. If the tests name none of the emptied files (the answer may be a running
  service or a system package), the result is `inconclusive`, not a defect.
- If the verifier writes an emptied or mutated file again while grading (it regenerates the output
  instead of reading the agent's copy), that file does not count as evidence.
- The gutted canary never touches system paths (`/usr`, `/var`, `/proc`, caches,
  `site-packages`, `.git`, ...).

## Limits

- Single-container tasks only; `docker compose` tasks are checked statically and marked not run.
- Results depend on the network the audit runs on. Tasks whose reference solution downloads from
  a host the sandbox cannot reach come out `inconclusive`. Re-run them with open network access.
- A clean result means the task passed these checks, not that it is a good task. Difficulty,
  instruction quality and realism still need a human.
- The reports quote task names and short log tails only, not task content.

## Tests

```bash
pip install pytest && pytest -q        # fixture tasks for every verdict; Docker tests skip without Docker
```

## License

MIT
