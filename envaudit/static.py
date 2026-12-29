"""Static checks: things we can see by reading a task, without running it."""

from __future__ import annotations

import ast
import hashlib
import re
import warnings
from dataclasses import asdict, dataclass, field

from .task import Task

ERROR, WARN, INFO = "error", "warn", "info"


@dataclass
class Finding:
    id: str
    severity: str
    title: str
    detail: str = ""
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- helpers

ANSWER_NAME = re.compile(r"(expected|answer|golden|gold|reference|truth|solution|correct|oracle)", re.I)
NET_IN_VERIFIER = re.compile(
    r"\b(apt-get\s+(?:update|install)|apk\s+add|curl\s|wget\s|pip3?\s+install|uv\s+pip\s+install|uvx\s|"
    r"git\s+clone|npm\s+(?:i|install)\b|cargo\s+install)"
)
ABS_PATH = re.compile(r"""(?<![\w.])(/(?:app|root|home|tmp|output|outputs|data|workspace|srv|opt|mnt|var/www|testbed)/[\w./\-]+)""")
EXISTENCE_CALLS = {"exists", "isfile", "isdir", "is_file", "is_dir", "access"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _iter_assert_kinds(tree: ast.AST):
    """Yield ('exist'|'other') per assert statement / unittest assertion."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            yield "exist" if _only_existence(node.test) else "other"
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if name.startswith("assert") and name not in {"assert_called", "assert_called_once"}:
                args_exist = node.args and all(_only_existence(a) for a in node.args[:1])
                yield "exist" if (name in {"assertTrue"} and args_exist) else "other"
            elif name in {"fail", "raises", "approx"} and isinstance(f, ast.Attribute):
                yield "other"


def _only_existence(expr: ast.AST) -> bool:
    """True if the expression only checks that paths exist."""
    if isinstance(expr, ast.BoolOp):
        return all(_only_existence(v) for v in expr.values)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return False
    if isinstance(expr, ast.Call):
        f = expr.func
        name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
        return name in EXISTENCE_CALLS
    return False


def _python_test_stats(sources: dict[str, str]) -> dict:
    stats = {"files": 0, "test_funcs": 0, "asserts": 0, "exist_asserts": 0, "parse_errors": 0}
    for rel, src in sources.items():
        if not rel.endswith(".py"):
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(src)
        except (SyntaxError, ValueError):
            stats["parse_errors"] += 1
            continue
        stats["files"] += 1
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                stats["test_funcs"] += 1
        for kind in _iter_assert_kinds(tree):
            stats["asserts"] += 1
            if kind == "exist":
                stats["exist_asserts"] += 1
    return stats


def _copied_into_image(task: Task, dockerfile: str) -> list[str]:
    """Files under environment/ that COPY/ADD put into the image and that a later RUN does not delete."""
    if not task.env_dir or not dockerfile:
        return []
    root = task.env_dir
    text = re.sub(r"\\\n", " ", dockerfile)
    lines = text.splitlines()
    out: set[str] = set()
    for idx, line in enumerate(lines):
        m = re.match(r"(?i)^\s*(COPY|ADD)\s+(.*)$", line)
        if not m:
            continue
        rest = m.group(2).strip()
        if any(t.lower().startswith("--from") for t in rest.split()):
            continue
        if rest.startswith("["):
            try:
                import json as _json
                toks = _json.loads(rest)
            except ValueError:
                continue
        else:
            toks = rest.split()
        toks = [t for t in toks if not t.startswith("--")]
        if len(toks) < 2:
            continue
        dest = toks[-1]
        later_runs = " ".join(l for l in lines[idx + 1:] if re.match(r"(?i)^\s*RUN\s", l))
        for src in toks[:-1]:
            if "://" in src:
                continue
            for p in (root.glob(src.lstrip("/")) if src not in (".", "./") else [root]):
                files = [q for q in p.rglob("*") if q.is_file()] if p.is_dir() else ([p] if p.is_file() else [])
                for q in files:
                    rel = str(q.relative_to(root))
                    # destination path inside the image, for the "deleted later" check
                    if dest.endswith("/") or p.is_dir() or len(toks) > 2:
                        target = dest.rstrip("/") + "/" + (str(q.relative_to(p)) if p.is_dir() else q.name)
                    else:
                        target = dest
                    if re.search(r"\brm\b[^;&|]*" + re.escape(target) + r"(\s|$|;|&|\|)", later_runs) or (
                            re.search(r"\brm\b", later_runs) and target in later_runs):
                        continue
                    out.add(rel)
    return sorted(out)


# --------------------------------------------------------------------------- checks

def check_task(task: Task) -> list[Finding]:
    f: list[Finding] = []
    for e in task.load_errors:
        f.append(Finding("S000", ERROR, "Task config does not load", e))

    # ---- required pieces
    if not task.instruction.strip():
        f.append(Finding("S011", ERROR, "No instruction", "instruction.md is missing or empty."))
    if task.solve_script is None:
        f.append(Finding("S001", ERROR, "No reference solution",
                         "solution/solve.sh is missing, so nobody can show the task is solvable "
                         "or that the verifier accepts a correct answer."))
    if task.test_script is None:
        f.append(Finding("S002", ERROR, "No verifier", "tests/test.sh is missing."))
    if task.dockerfile is None and not task.docker_image:
        f.append(Finding("S012", ERROR, "No environment", "No environment/Dockerfile and no docker_image."))

    tests = task.test_sources()
    sols = task.solution_sources()
    envs = task.env_sources()
    test_sh = tests.get("test.sh", "")

    # ---- verifier writes a reward
    if task.test_script is not None:
        all_tests = "\n".join(tests.values())
        if "reward" not in all_tests:
            f.append(Finding("S003", ERROR, "Verifier never writes a reward",
                             "Nothing under tests/ mentions reward.txt or reward.json, so the harness "
                             "has no score to read."))
        writes_one = re.search(r"echo\s+['\"]?1(?:\.0)?['\"]?\s*>+\s*\S*reward\.txt", test_sh)
        has_logic = re.search(r"\b(if|then|\|\||&&|\$\?|exit|case)\b|\|\||&&", test_sh)
        if writes_one and not has_logic:
            f.append(Finding("S004", ERROR, "Reward is written unconditionally",
                             "test.sh writes 1 to reward.txt with no condition around it."))

    # ---- answer leaks into what the agent can see
    df = task.dockerfile.read_text(encoding="utf-8", errors="replace") if task.dockerfile else ""
    for line in df.splitlines():
        m = re.match(r"(?i)^\s*FROM\s+(\S+)", line)
        if m:
            img = m.group(1)
            if img.lower() == "scratch" or "$" in img:
                continue
            last = img.split("/")[-1]
            if "@sha256:" not in img and (":" not in last or last.endswith(":latest")):
                f.append(Finding("S010", INFO, "Base image not pinned",
                                 "FROM uses no tag or :latest, so rebuilds can drift.", [line.strip()[:160]]))
    visible = _copied_into_image(task, df)
    sol_hashes = {_sha(v): k for k, v in sols.items() if len(v.strip()) >= 32}
    answer_hashes = {_sha(v): k for k, v in tests.items() if len(v.strip()) >= 32 and ANSWER_NAME.search(k)}
    verifier_hashes = {_sha(v): k for k, v in tests.items()
                       if len(v.strip()) >= 32 and re.search(r"(^|/)(test[^/]*\.(py|sh)|[^/]*_test\.py|conftest\.py)$", k)}
    leak_ev, ver_ev = [], []
    for rel in visible:
        txt = envs.get(rel)
        if txt is None or len(txt.strip()) < 32:
            continue
        h = _sha(txt)
        if h in sol_hashes:
            leak_ev.append(f"environment/{rel} is identical to solution/{sol_hashes[h]}")
        elif h in answer_hashes:
            leak_ev.append(f"environment/{rel} is identical to expected-answer file tests/{answer_hashes[h]}")
        elif h in verifier_hashes:
            ver_ev.append(f"environment/{rel} is identical to verifier file tests/{verifier_hashes[h]}")
    if leak_ev:
        f.append(Finding("S006", ERROR, "Answer is copied into the agent's image",
                         "The Dockerfile copies a file that is identical to the reference solution or to "
                         "an expected-answer file, so an agent can read the answer.", leak_ev[:6]))
    if ver_ev:
        f.append(Finding("S005", WARN, "Verifier code is copied into the agent's image",
                         "The agent can read the exact checks it will be graded on. This can be "
                         "intended (public tests), but it invites fitting the tests instead of the task.",
                         ver_ev[:6]))

    # ---- verifier reads files that only exist in oracle runs
    joined_tests = "\n".join(v for k, v in tests.items())
    if re.search(r"(?<![\w.])/solution(/|\b)", joined_tests):
        f.append(Finding("S007", WARN, "Verifier reads /solution",
                         "The tests reference /solution, the path the harness reserves for the reference "
                         "solution, so oracle runs and agent runs can see different files there."))

    # ---- weak tests
    stats = _python_test_stats({k: v for k, v in tests.items()})
    if stats["files"]:
        if stats["asserts"] == 0:
            f.append(Finding("S008", WARN, "Python tests contain no assertions",
                             f"{stats['test_funcs']} test functions but no assert / pytest.fail found."))
        elif stats["exist_asserts"] == stats["asserts"]:
            f.append(Finding("S008", WARN, "Tests only check that files exist",
                             f"All {stats['asserts']} assertions are existence checks; any file passes."))

    # ---- instruction / verifier mismatch: verifier expects outputs the instruction never names
    if task.instruction and tests:
        instr = task.instruction
        env_names = {p.split("/")[-1] for p in envs} | {p.split("/")[-1] for p in tests}
        df_text = task.dockerfile.read_text(encoding="utf-8", errors="replace") if task.dockerfile else ""
        missing = []
        for rel, src in tests.items():
            if not (rel.endswith(".py") or rel.endswith(".sh")):
                continue
            for p in set(ABS_PATH.findall(src)):
                p = p.rstrip(".,)'\"")
                base = p.split("/")[-1]
                if "." not in base or len(base) < 4:
                    continue
                if p in instr or base in instr or base in env_names or p in df_text or base in df_text:
                    continue
                if base in "\n".join(sols.values()):
                    missing.append(p)
        if missing:
            f.append(Finding("S009", WARN, "Verifier expects outputs the instruction never names",
                             "The reference solution writes these paths and the tests read them, but "
                             "instruction.md does not mention them, so an agent has to guess.",
                             sorted(set(missing))[:8]))

    # ---- verifier depends on the internet at grading time
    if NET_IN_VERIFIER.search(test_sh):
        hits = sorted(set(m.group(0).strip() for m in NET_IN_VERIFIER.finditer(test_sh)))[:6]
        f.append(Finding("S013", INFO, "Verifier downloads things at grading time",
                         "test.sh installs or fetches packages when grading, so scores depend on the "
                         "network and on upstream packages staying the same.", hits))

    # ---- instruction shape
    words = len(task.instruction.split())
    if 0 < words < 15:
        f.append(Finding("S014", WARN, "Instruction is very short", f"{words} words."))
    steps = len(re.findall(r"(?m)^\s*\d+[.)]\s", task.instruction))
    if steps >= 15:
        f.append(Finding("S015", INFO, "Instruction is a long step list",
                         f"{steps} numbered steps; reviewers often reject over-prescriptive tasks."))
    if task.compose_file is not None:
        f.append(Finding("S016", INFO, "Multi-container task",
                         "Uses docker compose; the dynamic checks here only run single-image tasks."))
    return f


# --------------------------------------------------------------------------- dataset-level

def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def _shingles(words: list[str], k: int = 5) -> set[int]:
    return {hash(" ".join(words[i:i + k])) for i in range(max(1, len(words) - k + 1))}


def near_duplicates(instructions: dict[str, str], threshold: float = 0.85) -> list[tuple[str, str, float]]:
    """Return (task_a, task_b, jaccard) pairs whose instructions are near-identical.

    Uses MinHash + banding so it stays fast on thousands of tasks.
    """
    import random

    rnd = random.Random(1234)
    n_hash, bands = 64, 16
    rows = n_hash // bands
    mask = (1 << 61) - 1
    coeffs = [(rnd.randrange(1, mask), rnd.randrange(0, mask)) for _ in range(n_hash)]
    sh: dict[str, set[int]] = {}
    sigs: dict[str, list[int]] = {}
    for name, text in instructions.items():
        words = _normalize(text).split()
        if len(words) < 8:
            continue
        s = _shingles(words)
        sh[name] = s
        sigs[name] = [min(((a * x + b) & mask) for x in s) for a, b in coeffs]
    buckets: dict[tuple, list[str]] = {}
    for name, sig in sigs.items():
        for bi in range(bands):
            buckets.setdefault((bi, tuple(sig[bi * rows:(bi + 1) * rows])), []).append(name)
    pairs: dict[tuple[str, str], float] = {}
    for members in buckets.values():
        if len(members) < 2 or len(members) > 200:
            continue
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = sorted((members[i], members[j]))
                if (a, b) in pairs:
                    continue
                inter = len(sh[a] & sh[b])
                jac = inter / max(1, len(sh[a] | sh[b]))
                if jac >= threshold:
                    pairs[(a, b)] = jac
    return sorted(((a, b, j) for (a, b), j in pairs.items()), key=lambda x: -x[2])
