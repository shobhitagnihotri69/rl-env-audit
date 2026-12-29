"""Write per-collection report cards (Markdown + JSON)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .grade import BAD, CLEAN, INCONCLUSIVE, LABELS, NOT_RUN

ORDER = ["free_reward", "answer_leak", "weak_verifier", "accepts_wrong_values", "partial_free_reward", "oracle_fails",
         "verifier_crash", "flaky", "no_oracle", "inconclusive", "not_run", "clean"]


def load_results(out_dir: Path) -> list[dict]:
    res = []
    for p in sorted((out_dir / "tasks").glob("*.json")):
        try:
            res.append(json.loads(p.read_text()))
        except ValueError:
            continue
    return res


def summarize(results: list[dict], dupes: list | None = None, title: str = "") -> dict:
    verdicts = Counter(r["grade"]["verdict"] for r in results)
    ran = [r for r in results if (r.get("dynamic") or {}).get("trials")]
    conclusive = [r for r in ran if r["grade"]["verdict"] != INCONCLUSIVE]
    static_counts = Counter()
    for r in results:
        for f in r.get("static", []):
            static_counts[(f["id"], f["severity"], f["title"])] += 1
    free_tests = []
    for r in results:
        noop = ((r.get("dynamic") or {}).get("trials") or {}).get("noop") or {}
        if noop.get("passed") and noop.get("failed") is not None and noop["passed"] + noop["failed"] > 0:
            free_tests.append((r["task"], noop["passed"], noop["passed"] + noop["failed"]))
    return {
        "title": title,
        "tasks": len(results),
        "ran": len(ran),
        "conclusive": len(conclusive),
        "clean": verdicts.get(CLEAN, 0),
        "flagged": sum(v for k, v in verdicts.items() if k in BAD),
        "verdicts": dict(verdicts),
        "static": [{"id": i, "severity": s, "title": t, "tasks": n}
                   for (i, s, t), n in sorted(static_counts.items(), key=lambda x: (-x[1], x[0]))],
        "noop_tests_passing": free_tests,
        "near_duplicates": [list(d) for d in (dupes or [])],
    }


def _pct(a: int, b: int) -> str:
    return f"{(100 * a / b):.0f}%" if b else "n/a"


def write_markdown(out_dir: Path, results: list[dict], summary: dict, source: str = "") -> Path:
    L: list[str] = []
    title = summary.get("title") or out_dir.name
    L.append(f"# Report card: {title}\n")
    if source:
        L.append(f"Source: {source}\n")
    n, ran, conc = summary["tasks"], summary["ran"], summary["conclusive"]
    L.append(f"- Tasks audited: **{n}** (statically), **{ran}** executed in Docker")
    L.append(f"- Conclusive runs: **{conc}**; clean: **{summary['clean']}** ({_pct(summary['clean'], conc)} of conclusive)")
    L.append(f"- Flagged with a defect: **{summary['flagged']}** ({_pct(summary['flagged'], n)} of all tasks)\n")
    L.append("| Verdict | Tasks |")
    L.append("|---|---|")
    for code in ORDER:
        if summary["verdicts"].get(code):
            L.append(f"| {LABELS[code]} | {summary['verdicts'][code]} |")
    L.append("")

    flagged = [r for r in results if r["grade"]["verdict"] in BAD]
    flagged.sort(key=lambda r: (ORDER.index(r["grade"]["verdict"]), r["task"]))
    big = {}
    for r in flagged:
        big.setdefault(r["grade"]["verdict"], []).append(r)
    listed = []
    for code, rs in big.items():
        if len(rs) > 25:
            names = ", ".join(f"`{x['task']}`" for x in rs[:10])
            L.append(f"**{LABELS[code]}: {len(rs)} tasks** (first ten: {names}).\n")
        else:
            listed += rs
    flagged = [r for r in flagged if r in listed]
    if flagged:
        L.append("## Flagged tasks\n")
        for r in flagged[:400]:
            g = r["grade"]
            L.append(f"### `{r['task']}`: {g['label']}")
            if g.get("review"):
                L.append(f"- **Reviewed by hand:** {g['review']}")
            for i in g["issues"]:
                if i["code"] not in BAD:
                    continue
                L.append(f"- **{i['label']}.** {i['why']}")
                for e in i["evidence"][:4]:
                    e = str(e).strip().replace("\n", " ")[:300]
                    if e:
                        L.append(f"  - `{e}`")
            L.append("")
    reviewed = [r for r in results if r["grade"].get("review") and r["grade"]["verdict"] not in BAD]
    if reviewed:
        L.append("## Flags cleared on review\n")
        for r in reviewed:
            L.append(f"- `{r['task']}` (auto: {LABELS.get(r['grade']['auto_verdict'], r['grade']['auto_verdict'])}): {r['grade']['review']}")
        L.append("")
    if summary["noop_tests_passing"]:
        L.append("## Tests that pass before the agent does anything\n")
        L.append("These verifiers are all-or-nothing, but some of their individual tests already pass on "
                 "the untouched environment, which means those tests carry no signal.\n")
        L.append("| Task | Tests passing on no-op |")
        L.append("|---|---|")
        for name, p, tot in sorted(summary["noop_tests_passing"], key=lambda x: -x[1] / x[2])[:60]:
            L.append(f"| `{name}` | {p} of {tot} |")
        L.append("")
    if summary["static"]:
        L.append("## Static findings\n")
        L.append("| Check | Severity | Tasks |")
        L.append("|---|---|---|")
        for s in summary["static"]:
            L.append(f"| {s['id']} {s['title']} | {s['severity']} | {s['tasks']} |")
        L.append("")
    if summary["near_duplicates"]:
        L.append(f"## Near-duplicate instructions ({len(summary['near_duplicates'])} pairs)\n")
        for a, b, j in summary["near_duplicates"][:40]:
            L.append(f"- `{a}` and `{b}` ({j:.0%} overlap)")
        L.append("")
    p = out_dir / "REPORT.md"
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return p


def collection_row(out_dir: Path) -> dict:
    s = json.loads((out_dir / "summary.json").read_text())
    v = s["verdicts"]
    static_ids = {x["id"]: x["tasks"] for x in s["static"]}
    return {
        "title": s.get("title") or out_dir.name,
        "tasks": s["tasks"], "ran": s["ran"], "conclusive": s["conclusive"], "clean": s["clean"],
        "free_reward": v.get("free_reward", 0) + v.get("partial_free_reward", 0),
        "weak_verifier": v.get("weak_verifier", 0),
        "wrong_accepted": v.get("accepts_wrong_values", 0),
        "oracle_fails": v.get("oracle_fails", 0) + v.get("verifier_crash", 0),
        "flaky": v.get("flaky", 0),
        "answer_leak": v.get("answer_leak", 0),
        "no_oracle": static_ids.get("S001", 0),
        "inconclusive": v.get("inconclusive", 0),
        "near_dupe_pairs": len(s.get("near_duplicates", [])),
    }


def write_overview(out_dirs: list[Path], dest: Path) -> Path:
    rows = [collection_row(d) for d in out_dirs if (d / "summary.json").exists()]
    L = ["| Collection | Tasks | Run in Docker | Conclusive | Clean | No-op gets reward | Passes with outputs emptied "
         "| Accepts wrong values | Reference fails or verifier crashes | Flaky | Answer leak | No reference solution |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        clean = (f"{r['clean']} ({_pct(r['clean'], r['conclusive'])})" if r["no_oracle"] < r["tasks"]
                 else "n/a (no-op only)")
        L.append(f"| {r['title']} | {r['tasks']} | {r['ran']} | {r['conclusive']} | {clean} | {r['free_reward']} | "
                 f"{r['weak_verifier']} | {r['wrong_accepted']} | {r['oracle_fails']} | {r['flaky']} | {r['answer_leak']} | {r['no_oracle']} |")
    dest.write_text("\n".join(L) + "\n", encoding="utf-8")
    (dest.with_suffix(".json")).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return dest
