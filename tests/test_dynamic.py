from pathlib import Path

import pytest

from envaudit.dynamic import RunConfig, Runner, docker_available, parse_reward
from envaudit.grade import grade
from envaudit.static import check_task
from envaudit.task import load_task

FIX = Path(__file__).parent / "fixtures"
needs_docker = pytest.mark.skipif(not docker_available(), reason="docker not available")


def test_parse_reward():
    assert parse_reward("TXT\n1\n") == (1.0, "1")
    assert parse_reward('JSON\n{"reward": 0.5}')[0] == 0.5
    assert parse_reward('JSON\n{"a": 1, "b": 0}')[0] == 0.5
    assert parse_reward("NONE")[0] is None


def verdict(name):
    t = load_task(FIX / name)
    dyn = Runner(RunConfig()).audit(t)
    return grade(t, check_task(t), dyn)["verdict"], dyn


@needs_docker
@pytest.mark.parametrize("name,expected", [
    ("good", "clean"),
    ("free_reward", "free_reward"),
    ("weak_verifier", "weak_verifier"),
    ("oracle_fails", "oracle_fails"),
    ("leak", "answer_leak"),
    ("format_only", "accepts_wrong_values"),
])
def test_fixture_verdicts(name, expected):
    v, dyn = verdict(name)
    assert v == expected, dyn
