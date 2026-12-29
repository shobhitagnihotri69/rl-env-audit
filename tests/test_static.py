from pathlib import Path

from envaudit.static import check_task, near_duplicates
from envaudit.task import find_tasks, load_task

FIX = Path(__file__).parent / "fixtures"


def ids(name):
    return {f.id for f in check_task(load_task(FIX / name))}


def test_find_tasks():
    names = {p.name for p in find_tasks(FIX)}
    assert {"good", "leak", "free_reward", "weak_verifier", "oracle_fails"} <= names


def test_good_task_has_no_errors():
    errs = [f for f in check_task(load_task(FIX / "good")) if f.severity == "error"]
    assert errs == []


def test_leak_detected():
    assert "S006" in ids("leak")


def test_missing_solution(tmp_path):
    import shutil
    d = tmp_path / "t"
    shutil.copytree(FIX / "good", d)
    shutil.rmtree(d / "solution")
    assert "S001" in ids_path(d)


def ids_path(p):
    return {f.id for f in check_task(load_task(p))}


def test_existence_only_python_tests(tmp_path):
    import shutil
    d = tmp_path / "t"
    shutil.copytree(FIX / "good", d)
    (d / "tests" / "test_outputs.py").write_text(
        "import os\n\ndef test_a():\n    assert os.path.exists('/app/out.txt')\n")
    assert "S008" in ids_path(d)


def test_near_duplicates():
    a = "Write a script that parses the access log and reports the top ten IP addresses by request count"
    pairs = near_duplicates({"a": a, "b": a + " please", "c": "Compile the kernel module and load it"})
    assert [(x, y) for x, y, _ in pairs] == [("a", "b")]
