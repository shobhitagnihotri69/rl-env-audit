"""Load RL environment tasks in the Harbor / Terminal-Bench 2 layout.

A task directory looks like:

    task.toml            config (timeouts, docker_image, resources)
    instruction.md       what the agent is told
    environment/         docker build context (Dockerfile, data files)
    solution/solve.sh    reference (oracle) solution
    tests/test.sh        verifier, writes /logs/verifier/reward.txt or reward.json
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib  # py3.11+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


@dataclass
class Task:
    path: Path
    name: str
    config: dict = field(default_factory=dict)
    instruction: str = ""
    env_dir: Path | None = None
    dockerfile: Path | None = None
    compose_file: Path | None = None
    docker_image: str | None = None
    solution_dir: Path | None = None
    solve_script: Path | None = None
    tests_dir: Path | None = None
    test_script: Path | None = None
    load_errors: list[str] = field(default_factory=list)
    _tests_cache: dict | None = field(default=None, repr=False)

    # ---- convenience accessors -------------------------------------------
    def _section(self, name: str) -> dict:
        v = self.config.get(name, {})
        return v if isinstance(v, dict) else {}

    @property
    def agent_timeout(self) -> float:
        return float(self._section("agent").get("timeout_sec", 1800) or 1800)

    @property
    def verifier_timeout(self) -> float:
        return float(self._section("verifier").get("timeout_sec", 600) or 600)

    @property
    def build_timeout(self) -> float:
        return float(self._section("environment").get("build_timeout_sec", 600) or 600)

    @property
    def allow_internet(self) -> bool:
        return bool(self._section("environment").get("allow_internet", True))

    @property
    def cpus(self) -> float:
        try:
            return float(self._section("environment").get("cpus", 1) or 1)
        except (TypeError, ValueError):
            return 1.0

    @property
    def memory_mb(self) -> int:
        env = self._section("environment")
        if "memory_mb" in env:
            try:
                return int(env["memory_mb"])
            except (TypeError, ValueError):
                pass
        mem = str(env.get("memory", "") or "")
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?\s*", mem, re.I)
        if m:
            n, unit = float(m.group(1)), m.group(2).upper()
            mult = {"": 1 / (1024 * 1024), "K": 1 / 1024, "M": 1, "G": 1024, "T": 1024 * 1024}[unit]
            return int(n * mult)
        return 2048

    def test_sources(self) -> dict[str, str]:
        """All readable text files of the verifier, keyed by relative path (cached)."""
        if self._tests_cache is None:
            self._tests_cache = _read_text_files(self.tests_dir, max_bytes=40_000_000)
        return self._tests_cache

    def solution_sources(self) -> dict[str, str]:
        return _read_text_files(self.solution_dir)

    def env_sources(self, max_bytes: int = 2_000_000) -> dict[str, str]:
        return _read_text_files(self.env_dir, max_bytes=max_bytes)


def _read_text_files(root: Path | None, max_bytes: int = 2_000_000) -> dict[str, str]:
    out: dict[str, str] = {}
    if not root or not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            if p.stat().st_size > max_bytes:
                continue
            data = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        try:
            out[str(p.relative_to(root))] = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return out


def is_task_dir(p: Path) -> bool:
    return (p / "task.toml").is_file()


def find_tasks(root: Path) -> list[Path]:
    root = Path(root)
    if is_task_dir(root):
        return [root]
    dirs = {toml.parent for toml in root.rglob("task.toml")}
    # drop nested copies such as tests/fixtures/task.toml inside another task
    found = [d for d in dirs if not any(a in dirs for a in d.parents)]
    return sorted(found)


def load_task(path: Path) -> Task:
    path = Path(path)
    t = Task(path=path, name=path.name)
    toml_path = path / "task.toml"
    try:
        t.config = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        t.load_errors.append(f"task.toml unreadable: {e}")
    task_sec = t.config.get("task") if isinstance(t.config.get("task"), dict) else {}
    if task_sec.get("name"):
        t.name = str(task_sec["name"]).split("/")[-1]

    instr = path / "instruction.md"
    if instr.is_file():
        t.instruction = instr.read_text(encoding="utf-8", errors="replace")

    env = path / "environment"
    if env.is_dir():
        t.env_dir = env
        if (env / "Dockerfile").is_file():
            t.dockerfile = env / "Dockerfile"
        for n in ("docker-compose.yaml", "docker-compose.yml", "compose.yaml"):
            if (env / n).is_file():
                t.compose_file = env / n
    img = t._section("environment").get("docker_image")
    if img:
        t.docker_image = str(img)

    sol = path / "solution"
    if sol.is_dir():
        t.solution_dir = sol
        for n in ("solve.sh",):
            if (sol / n).is_file():
                t.solve_script = sol / n

    tests = path / "tests"
    if tests.is_dir():
        t.tests_dir = tests
        if (tests / "test.sh").is_file():
            t.test_script = tests / "test.sh"
    return t
