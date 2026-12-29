"""Turn static findings and dynamic trials into one verdict per task."""

from __future__ import annotations

from .static import ERROR, INFO, WARN, Finding
from .task import Task

# verdict codes, worst first
FREE_REWARD = "free_reward"            # doing nothing gets full reward
PARTIAL_FREE = "partial_free_reward"   # doing nothing gets some reward
WEAK_VERIFIER = "weak_verifier"        # emptied outputs still get full reward
ORACLE_FAILS = "oracle_fails"          # reference solution is not rewarded
VERIFIER_CRASH = "verifier_crash"      # oracle ran but no reward was written
FLAKY = "flaky"                        # two oracle runs disagree
WRONG_ACCEPTED = "accepts_wrong_values"  # every digit in the outputs changed, still full reward
LEAK = "answer_leak"                   # static: answer visible to the agent
NO_ORACLE = "no_oracle"                # static: no reference solution
CLEAN = "clean"
NOT_RUN = "not_run"
INCONCLUSIVE = "inconclusive"

BAD = {FREE_REWARD, PARTIAL_FREE, WEAK_VERIFIER, WRONG_ACCEPTED, ORACLE_FAILS, VERIFIER_CRASH, FLAKY, LEAK, NO_ORACLE}

LABELS = {
    FREE_REWARD: "Doing nothing gets full reward",
    PARTIAL_FREE: "Doing nothing gets partial reward",
    WEAK_VERIFIER: "Verifier passes with the outputs emptied",
    WRONG_ACCEPTED: "Verifier accepts outputs with wrong values",
    ORACLE_FAILS: "Reference solution fails its own verifier",
    VERIFIER_CRASH: "Verifier writes no reward after the reference solution",
    FLAKY: "Two reference runs score differently",
    LEAK: "Answer or verifier visible to the agent",
    NO_ORACLE: "No reference solution",
    CLEAN: "Passed every check",
    NOT_RUN: "Not run",
    INCONCLUSIVE: "Inconclusive (sandbox network or setup)",
}


def _mentions(task: Task, path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    if len(base) < 3:
        return False
    for src in task.test_sources().values():
        if path in src or base in src:
            return True
    return False


def grade(task: Task, static: list[Finding], dyn: dict | None) -> dict:
    issues: list[dict] = []

    def add(code: str, why: str, evidence: list[str] | None = None):
        issues.append({"code": code, "label": LABELS[code], "why": why, "evidence": evidence or []})

    for f in static:
        if f.id == "S006" and f.severity == ERROR:
            add(LEAK, f.title + ". " + f.detail, f.evidence)
        if f.id == "S001":
            add(NO_ORACLE, f.detail)

    ran = False
    if dyn and dyn.get("trials"):
        t = dyn["trials"]
        noop, oracle, replay, gutted = (t.get(k) for k in ("noop", "oracle", "replay", "gutted"))
        mutated = t.get("mutated")
        if noop and noop["ok"]:
            ran = True
            if noop["reward"] >= 1:
                add(FREE_REWARD, f"The verifier gave reward {noop['reward']:g} to an agent that did nothing.",
                    _pytest_ev(noop))
            elif noop["reward"] > 0:
                add(PARTIAL_FREE, f"The verifier gave reward {noop['reward']:g} to an agent that did nothing.",
                    _pytest_ev(noop))
        oracle_good = False
        if oracle:
            ran = True
            if oracle["ok"]:
                if oracle["reward"] >= 1:
                    oracle_good = True
                elif dyn.get("base_substituted"):
                    add(INCONCLUSIVE, f"Reference solution scored {oracle['reward']:g}, but this run used a "
                        "substitute base image, so the failure may come from the substitution.", _pytest_ev(oracle))
                elif oracle["infra_suspect"] or oracle.get("solve_infra") or oracle.get("error") == "solution timed out":
                    add(INCONCLUSIVE, "Reference solution scored "
                        f"{oracle['reward']:g}, but the log shows network or setup errors.", _pytest_ev(oracle))
                else:
                    why = f"The reference solution scored {oracle['reward']:g}, so correct agents can be marked wrong."
                    if oracle.get("solve_rc") not in (0, None):
                        why += f" solve.sh itself exited with code {oracle['solve_rc']}."
                    add(ORACLE_FAILS, why, _pytest_ev(oracle) + [oracle.get("solve_log_tail", "")[-400:],
                                                                 oracle.get("log_tail", "")[-600:]])
            elif oracle.get("error", "").startswith("container start"):
                add(INCONCLUSIVE, oracle["error"])
            elif oracle["infra_suspect"] or oracle.get("solve_infra") or dyn.get("base_substituted"):
                add(INCONCLUSIVE, "Verifier wrote no reward and the log shows network or setup errors.")
            else:
                add(VERIFIER_CRASH, oracle.get("error") or "no reward written",
                    [oracle.get("log_tail", "")[-600:]])
        if oracle_good and replay and replay["ok"] and abs(replay["reward"] - oracle["reward"]) > 1e-9:
            if not (replay["infra_suspect"] or replay.get("solve_infra") or replay.get("error")):
                add(FLAKY, f"Reference run 1 scored {oracle['reward']:g}, run 2 scored {replay['reward']:g}.")
        if (oracle_good and gutted and gutted["ok"] and replay and replay["ok"]
                and replay["reward"] >= 1 and gutted["reward"] >= 1
                and not any(i["code"] == FREE_REWARD for i in issues)):
            refilled = set(gutted.get("refilled_files") or [])
            named = [p for p in gutted.get("mutated_files", []) if _mentions(task, p)]
            checked = [p for p in named if p not in refilled]
            if named and not checked:
                add(INCONCLUSIVE, "Emptied outputs still passed, but the verifier wrote those files again "
                    "(it regenerates the output rather than reading the agent's copy).", named[:4])
            elif checked and "refilled_files" not in gutted:
                add(INCONCLUSIVE, "Emptied outputs still passed; needs a re-run with this version to check "
                    "whether the verifier regenerates them.", checked[:4])
            elif checked:
                add(WEAK_VERIFIER, "Every file the reference solution wrote was emptied, including files "
                    "the tests name, and the verifier still gave full reward.", checked[:6])
            else:
                add(INCONCLUSIVE, "Emptying the reference solution's files did not change the reward, "
                    "but the tests name none of those files (the answer may live elsewhere).",
                    gutted.get("mutated_files", [])[:4])

        if (oracle_good and mutated and mutated["ok"] and mutated["reward"] >= 1
                and not any(i["code"] in (FREE_REWARD, WEAK_VERIFIER) for i in issues)):
            kept = [p for p in mutated.get("mutated_files", []) if p not in set(mutated.get("refilled_files") or [])]
            if kept:
                add(WRONG_ACCEPTED, "Every digit in the output files the tests read was changed (or, with no "
                    "digits, half the lines were dropped), and the verifier still gave full reward.", kept[:6])

    codes = [i["code"] for i in issues]
    bad = [c for c in codes if c in BAD]
    if bad:
        verdict = bad[0]
        order = [FREE_REWARD, LEAK, WEAK_VERIFIER, WRONG_ACCEPTED, PARTIAL_FREE, ORACLE_FAILS, VERIFIER_CRASH, FLAKY, NO_ORACLE]
        verdict = min(bad, key=order.index)
    elif ran and INCONCLUSIVE not in codes:
        verdict = CLEAN
    elif ran:
        verdict = INCONCLUSIVE
    elif dyn is None:
        verdict = NOT_RUN
    else:
        verdict = NOT_RUN
    warns = [f.to_dict() for f in static if f.severity in (WARN, INFO) or f.id not in ("S006", "S001")]
    return {"verdict": verdict, "label": LABELS[verdict], "issues": issues, "static": warns}


def _pytest_ev(trial: dict) -> list[str]:
    if trial.get("passed") is None:
        return []
    return [f"pytest: {trial['passed']} passed, {trial['failed']} failed"]
