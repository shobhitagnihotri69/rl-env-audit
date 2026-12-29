"""Command line: envaudit audit <task-or-dataset> [--run]"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import __version__
from .dynamic import RunConfig, Runner, default_tools_dir, docker_available
from .grade import LABELS, grade
from .report import load_results, summarize, write_markdown, write_overview
from .static import near_duplicates, check_task
from .task import find_tasks, load_task

_lock = threading.Lock()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:150]


def audit_one(path: Path, root: Path, runner: Runner | None) -> dict:
    task = load_task(path)
    rel = str(path.relative_to(root)) if path != root else path.name
    static = check_task(task)
    dyn = None
    if runner is not None:
        try:
            dyn = runner.audit(task)
        except Exception as e:  # noqa: BLE001
            dyn = {"image": None, "image_error": f"runner error: {e}", "trials": {},
                   "traceback": traceback.format_exc()[-2000:]}
    g = grade(task, static, dyn)
    return {"task": rel, "name": task.name, "static": [f.to_dict() for f in static], "dynamic": dyn,
            "grade": g, "envaudit_version": __version__,
            "audited_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def cmd_audit(a) -> int:
    root = Path(a.path).resolve()
    tasks = find_tasks(root)
    if not tasks:
        print(f"no task.toml found under {root}", file=sys.stderr)
        return 2
    if a.filter:
        tasks = [t for t in tasks if re.search(a.filter, str(t))]
    total = len(tasks)
    run_set = set(tasks)
    if a.run and a.sample and a.sample < len(tasks):
        rnd = random.Random(a.seed)
        run_set = set(rnd.sample(tasks, a.sample))
    out = Path(a.out or f"envaudit-out/{_safe(root.name)}").resolve()
    (out / "tasks").mkdir(parents=True, exist_ok=True)

    runner = None
    if a.run:
        if not docker_available(a.docker):
            print("docker is not available; run without --run for static checks only", file=sys.stderr)
            return 2
        cfg = RunConfig(docker=a.docker, max_solve_sec=a.max_solve, max_verify_sec=a.max_verify,
                        extra_ca=a.extra_ca, tools_dir=a.tools_dir or default_tools_dir(),
                        keep_images=a.keep_images, prune_pulled=a.prune_pulled,
                        replay=not a.no_replay,
                        base_map=dict(x.split('=', 1) for x in (a.base_map or [])))
        runner = Runner(cfg)

    print(f"envaudit {__version__}: {total} tasks in {root} "
          f"({len(run_set) if a.run else 0} to execute) -> {out}", file=sys.stderr)

    def work(p: Path):
        dest = out / "tasks" / (_safe(str(p.relative_to(root)) if p != root else p.name) + ".json")
        do_run = runner is not None and p in run_set
        if a.resume and dest.exists():
            try:
                old = json.loads(dest.read_text())
                if (not do_run) or (old.get("dynamic") and old["dynamic"].get("trials")
                                    or (old.get("dynamic") or {}).get("image_error")):
                    return old, True
            except ValueError:
                pass
        r = audit_one(p, root, runner if do_run else None)
        dest.write_text(json.dumps(r, indent=1))
        return r, False

    done = 0
    t0 = time.time()
    # static-only tasks are cheap: do them first, inline
    order = sorted(tasks, key=lambda p: p in run_set)
    with ThreadPoolExecutor(max_workers=max(1, a.jobs if a.run else 8)) as ex:
        futs = {ex.submit(work, p): p for p in order}
        for fu in as_completed(futs):
            done += 1
            try:
                r, cached = fu.result()
            except Exception as e:  # noqa: BLE001
                print(f"[{done}/{total}] {futs[fu].name}: ERROR {e}", file=sys.stderr)
                continue
            if r.get("dynamic") is not None and not cached:
                with _lock:
                    print(f"[{done}/{total}] {r['task']}: {r['grade']['label']} "
                          f"({time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
    finish(out, root, title=a.title or root.name, source=a.source or str(root))
    return 0


def finish(out: Path, root: Path | None, title: str, source: str = ""):
    results = load_results(out)
    dupes = []
    if root is not None:
        instr = {}
        for r in results:
            p = root / r["task"] if r["task"] != root.name else root
            ip = p / "instruction.md"
            if ip.is_file():
                instr[r["task"]] = ip.read_text(encoding="utf-8", errors="replace")
        dupes = near_duplicates(instr)
    summary = summarize(results, dupes, title=title)
    md = write_markdown(out, results, summary, source=source)
    print(f"report: {md}", file=sys.stderr)
    v = summary["verdicts"]
    for code, n in sorted(v.items(), key=lambda x: -x[1]):
        print(f"  {LABELS.get(code, code)}: {n}", file=sys.stderr)


def cmd_report(a) -> int:
    out = Path(a.out).resolve()
    finish(out, Path(a.path).resolve() if a.path else None, title=a.title or out.name, source=a.source or "")
    return 0


def cmd_regrade(a) -> int:
    """Re-apply the current grading rules to stored results (no Docker needed)."""
    from .dynamic import INFRA_PATTERNS
    out = Path(a.out).resolve()
    root = Path(a.path).resolve()
    reviews = json.loads(Path(a.reviews).read_text()) if a.reviews else {}
    n = 0
    for p in sorted((out / "tasks").glob("*.json")):
        r = json.loads(p.read_text())
        tdir = root / r["task"] if r["task"] != root.name else root
        if not tdir.exists():
            continue
        task = load_task(tdir)
        static = check_task(task)
        dyn = r.get("dynamic")
        for tr in ((dyn or {}).get("trials") or {}).values():
            tr["infra_suspect"] = bool(INFRA_PATTERNS.search(tr.get("log_tail", "")))
            tr["solve_infra"] = bool(INFRA_PATTERNS.search(tr.get("solve_log_tail", "")))
        r["static"] = [f.to_dict() for f in static]
        r["grade"] = grade(task, static, dyn)
        if r["task"] in reviews:
            rv = reviews[r["task"]]
            r["grade"]["auto_verdict"] = r["grade"]["verdict"]
            r["grade"]["verdict"] = rv["verdict"]
            r["grade"]["label"] = LABELS.get(rv["verdict"], rv["verdict"])
            r["grade"]["review"] = rv["note"]
        p.write_text(json.dumps(r, indent=1))
        n += 1
    print(f"regraded {n} tasks", file=sys.stderr)
    finish(out, root, title=a.title or out.name, source=a.source or "")
    return 0


def cmd_overview(a) -> int:
    p = write_overview([Path(x).resolve() for x in a.outs], Path(a.dest))
    print(p.read_text())
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="envaudit", description="Audit RL environments (Harbor / Terminal-Bench "
                                 "layout): static checks plus no-op, oracle, replay and gutted-output runs.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("audit", help="audit one task dir or a dataset of task dirs")
    s.add_argument("path")
    s.add_argument("--run", action="store_true", help="execute tasks in Docker (no-op, oracle, replay, gutted)")
    s.add_argument("--jobs", type=int, default=2)
    s.add_argument("--sample", type=int, default=0, help="execute only a random sample of N tasks")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--filter", help="regex on task path")
    s.add_argument("--out")
    s.add_argument("--title")
    s.add_argument("--source", help="where the dataset came from, for the report")
    s.add_argument("--docker", default="docker")
    s.add_argument("--max-solve", type=float, default=1200)
    s.add_argument("--max-verify", type=float, default=900)
    s.add_argument("--extra-ca", help="CA bundle to trust inside builds/containers (for TLS-intercepting proxies)")
    s.add_argument("--tools-dir", help="dir with uv, uvx and python/ to mount into containers")
    s.add_argument("--keep-images", action="store_true")
    s.add_argument("--prune-pulled", action="store_true", help="delete each task's pulled docker_image after use")
    s.add_argument("--base-map", action="append", metavar="FROM=TO",
                   help="substitute a base image in FROM lines (for registries you cannot reach); recorded in results")
    s.add_argument("--no-replay", action="store_true", help="skip the second oracle run (flakiness check)")
    s.add_argument("--no-resume", dest="resume", action="store_false")
    s.set_defaults(func=cmd_audit)
    r = sub.add_parser("report", help="rebuild REPORT.md from an output dir")
    r.add_argument("out")
    r.add_argument("--path", help="dataset root, for near-duplicate detection")
    r.add_argument("--title")
    r.add_argument("--source")
    r.set_defaults(func=cmd_report)
    g = sub.add_parser("regrade", help="re-apply grading rules to stored results")
    g.add_argument("out")
    g.add_argument("--path", required=True, help="dataset root")
    g.add_argument("--reviews", help="JSON {task: {verdict, note}} with human review outcomes")
    g.add_argument("--title")
    g.add_argument("--source")
    g.set_defaults(func=cmd_regrade)
    o = sub.add_parser("overview", help="one table across several audited collections")
    o.add_argument("outs", nargs="+")
    o.add_argument("--dest", default="OVERVIEW.md")
    o.set_defaults(func=cmd_overview)
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
