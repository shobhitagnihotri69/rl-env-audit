# Report card: VmaxAI tasks

Source: https://github.com/VmaxAI/tasks

- Tasks audited: **1241** (statically), **59** executed in Docker
- Conclusive runs: **59**; clean: **58** (98% of conclusive)
- Flagged with a defect: **1** (0% of all tasks)

| Verdict | Tasks |
|---|---|
| Verifier writes no reward after the reference solution | 1 |
| Not run | 1182 |
| Passed every check | 58 |

## Flagged tasks

### `browserify__browserify.1a672802.forEach_callback_115.01823d83`: Verifier writes no reward after the reference solution
- **Reviewed by hand:** Confirmed on two audits. test.sh restores the test suite from an embedded tarball; extraction fails on a recursive test/symlink_dedupe/.../dir/dir path ('File name too long', 'Unexpected EOF in archive'), so no reward file is ever written, for the reference or any agent.
- **Verifier writes no reward after the reference solution.** verifier wrote no reward
  - `r/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/dir/di`

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S010 Base image not pinned | info | 1241 |

