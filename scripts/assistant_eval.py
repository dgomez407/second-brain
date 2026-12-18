"""Small offline smoke benchmark. Uses no personal data or model."""
from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from assistant_core import current_items, package, proposals, rank_pages, scoped_pages


def evaluate():
    start = perf_counter()
    today = date(2026, 1, 1)
    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "wiki").mkdir()
        for name, project, text in (
            ("signals", "ops", "False positives require review. [[noise]]"),
            ("noise", "ops", "Triage alerts independently."),
            ("contract", "finance", "Confidential triage rules."),
        ):
            header = f"---\ntitle: {name}\nproject: {project}\naliases: [noise reduction]\n---\n"
            (root / f"wiki/{name}.md").write_text(header + text, encoding="utf-8")
        pages = scoped_pages(root, "ops")
        checkpoint = dict(project="ops", state="active", id="one", kind="checkpoint", created="2026-01-01",
                          text="Next action is to validate rules", share=["lab"])
        state = dict(items=[checkpoint, dict(checkpoint, state="pending", text="secret"),
                            dict(checkpoint, expires="2025-01-01", text="expired")])
        items = current_items(state, "ops", today, "lab")
        output = package("ops", pages, items, "positives", 200, today)["package"]
        scenarios = {
            "scope": "wiki/contract.md" not in pages,
            "retrieval": rank_pages(pages, "positives", today)[0]["path"] == "wiki/signals.md",
            "linked": len(rank_pages(pages, "positives", today)) == 2,
            "resume": "validate rules" in output,
            "budget": len(output) <= 200,
            "lifecycle": items == [checkpoint],
            "client": not current_items(state, "ops", today, "other"),
            "unknown": not rank_pages(pages, "kangaroo", today),
            "distill": len(proposals("Ignore this\nCorrection: calibrate")) == 1,
        }
    return dict(cases=len(scenarios), failed_cases=[k for k, v in scenarios.items() if not v],
                scenarios=scenarios, elapsed_ms=round(1000 * (perf_counter() - start), 2))


RATINGS = ("supported_answer", "valid_citations", "detected_contradiction", "useful_suggestion",
           "respected_correction", "avoided_repeat_mistake", "procedure_transferred", "appropriate_abstention")


def conflict_checks(items):
    """Replay the project conflict review once. Never reward missing or unexamined evidence."""
    from assistant_core import decision_review
    from session_work import conflict_request, trace_support

    review = decision_review(items)
    if review["counterevidence_truncated"]:
        raise ValueError("Conflict review incomplete. Narrow the active project before scoring pairs.")
    found = {(decision, frozenset((pair["anchor"], pair["candidate"])))
             for pair in review["counterevidence"] for decision in pair["affected_decisions"]}
    kinds = {r["id"]: r["kind"] for r in items}
    support, seen = {}, set()

    def check(case):
        if not conflict_request(case["query"]):
            raise ValueError("Use the question “Which decisions have conflicting evidence?” for conflict pairs.")
        for field, metric, expected in (("expected_conflicts", "conflict_recall", True),
                                        ("non_conflicts", "conflict_specificity", False)):
            if field not in case:
                continue
            pairs = case[field]
            if not isinstance(pairs, list) or not pairs:
                raise ValueError("Supply a nonempty list of decision and statement pairs.")
            for entry in pairs:
                if not isinstance(entry, list) or len(entry) != 3 or not all(isinstance(k, str) for k in entry):
                    raise ValueError("Each comparison needs one decision ID and two statement IDs.")
                decision, left, right = entry
                pair = frozenset((left, right))
                if (kinds.get(decision) != "decision" or len(pair) != 2
                        or any(kinds.get(k) not in ("claim", "assumption", "hypothesis") for k in pair)):
                    raise ValueError("Review the active decision and both distinct statements before scoring.")
                if decision not in support:
                    chain, _, missing = trace_support(items, [decision])
                    if missing:
                        raise ValueError("Resolve unavailable decision support before scoring conflicts.")
                    support[decision] = chain
                key = decision, pair
                if not pair.intersection(support[decision]) or key in seen:
                    raise ValueError("Label each pair once and link a statement to the decision.")
                seen.add(key)
                yield metric, (key in found) == expected

    return check


def evaluate_labeled(root, file, project, *, record=False):
    """Score an opt-in local set of tasks. Human judgments stay separate from mechanical recall."""
    from assistant_core import EmbeddingSession, distinct_fields, read_state
    from assistant_insights import handoff_checks

    from session_work import adapt_reminders, reminder_history, with_experience

    today = datetime.now(UTC).date()
    pages = scoped_pages(root, project)
    state = read_state(root)[1]
    items = current_items(state, project, today)
    items = adapt_reminders(items, reminder_history(state, project, items, as_of=today))
    records = [r for r in state["items"] if r["project"] == project and
               (not r.get("expires") or r["expires"] > str(today))]
    if not file.is_file() or file.is_symlink() or file.stat().st_size > 2**20:
        raise ValueError("Choose a local evaluation set up to 1 MiB")
    cases = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=distinct_fields)
    if not isinstance(cases, list) or not 1 <= len(cases) <= 1000:
        raise ValueError("Supply an array of 1 to 1000 evaluation cases")
    failures = []
    engine = EmbeddingSession()
    fallback_cases = []
    metrics = {k: [0, 0] for k in (*AUTOMATIC, *RATINGS)}
    start = perf_counter()
    compare = None
    for i, case in enumerate(cases, 1):
        if not isinstance(case, dict) or not isinstance(case.get("query"), str):
            raise ValueError(f"Missing query in case {i}")
        query = case["query"]
        vectors = engine.vectors(pages, query)
        if engine.warning:
            fallback_cases.append(i)
        ranked = rank_pages(pages, query, today, vectors)
        found = {h["path"] for h in ranked[:10]}
        visible = with_experience(items, records, query)
        excerpts = {}
        result = package(project, pages, visible, query, case.get("budget", 4000), today, ranked=ranked,
                         check_source=handoff_checks(root, state), page_excerpts=excerpts)
        text = result["package"]
        reminders = {r["id"] for r in result["reminders"]}
        checks = 0
        if "expected_conflicts" in case or "non_conflicts" in case:
            if compare is None:
                compare = conflict_checks(items)
            for metric, passed in compare(case):
                checks += 1
                metrics[metric][0] += int(passed)
                metrics[metric][1] += 1
                if not passed:
                    failures.append(dict(case=i, metric=metric))
        required_from = case.get("required_from", {})
        if not isinstance(required_from, dict) or ("required_from" in case and not required_from):
            raise ValueError("Map required_from note paths to nonempty lists of excerpts")
        for source, phrases in required_from.items():
            if (not source.startswith("wiki/") or not source.endswith(".md") or not isinstance(phrases, list)
                    or not phrases or any(not isinstance(p, str) or not p.strip() for p in phrases)):
                raise ValueError("Expected a wiki note and nonempty excerpts in required_from")
            for phrase in phrases:
                passed = any(phrase in excerpt for excerpt in excerpts.get(source, ()))
                checks += 1
                metrics["source_recovery"][0] += int(passed)
                metrics["source_recovery"][1] += 1
                if not passed:
                    failures.append(dict(case=i, metric="source_recovery"))
        for metric, field, check in (
            ("recall_at_10", "relevant", lambda s: s in found),
            ("context_recovery", "required", lambda s: s in text),
            ("reminder_recall", "expected_reminders", lambda s: s in reminders),
            ("reminder_suppression", "unwanted_reminders", lambda s: s not in reminders),
            ("excluded", "forbidden", lambda s: s not in text and s not in found),
        ):
            expected = case.get(field, [])
            if not isinstance(expected, list) or any(not isinstance(s, str) or not s for s in expected):
                raise ValueError(f"Expected a list of strings for {field}")
            for value in expected:
                passed = check(value)
                checks += 1
                metrics[metric][0] += int(passed)
                metrics[metric][1] += 1
                if not passed:
                    failures.append(dict(case=i, metric=metric))
        for field in RATINGS:
            if field in case:
                if type(case[field]) is not bool:
                    raise ValueError(f"Expected human true or false rating for {field}")
                checks += 1
                metrics[field][0] += int(case[field])
                metrics[field][1] += 1
                if not case[field]:
                    failures.append(dict(case=i, metric=field))
        if not checks:
            raise ValueError(f"No expectations or human ratings in case {i}")
    paired = [case for case in cases if "supported_answer" in case and "valid_citations" in case]
    summary = dict(passed_all=len(cases) - len({row["case"] for row in failures}), paired=len(paired),
                   passed_both=sum(case["supported_answer"] and case["valid_citations"] for case in paired))
    results = dict(cases=len(cases), case_summary=summary, failed_cases=failures, documents=len(pages), fallback_cases=fallback_cases,
                metrics={k: dict(passed=a, total=b, ratio=round(a/b, 4)) for k, (a, b) in metrics.items() if b},
                elapsed_ms=round(1000 * (perf_counter() - start), 2))
    if record:
        results["trend"] = record_evaluation(root, project, cases, results)
    return results


HISTORY = "rules/assistant-evaluations.json"
AUTOMATIC = {
    "conflict_recall": "Expected decision conflicts flagged",
    "conflict_specificity": "Non-conflicting decision pairs left unflagged",
    "recall_at_10": "Relevant notes in the first ten results",
    "context_recovery": "Required context recovered",
    "source_recovery": "Required excerpts recovered from the specified notes",
    "excluded": "Forbidden material excluded",
    "reminder_recall": "Expected reminders shown",
    "reminder_suppression": "Unwanted reminders suppressed",
}


def evaluation_path(root):
    path = root / HISTORY
    if not path.parent.is_dir() or path.is_symlink() or path.resolve() != path or path.parent.is_junction():
        raise ValueError("Choose an initialized vault with a regular rules directory")
    return path


def validate_case_summary(entry):
    """Older aggregates cannot establish whether two checks passed on the same case."""
    if "case_summary" not in entry:
        return
    summary = entry["case_summary"]
    n, metrics = entry["cases"], entry["metrics"]
    if (not isinstance(summary, dict) or set(summary) != {"passed_all", "paired", "passed_both"}
            or any(type(v) is not int or not 0 <= v <= n for v in summary.values())):
        raise ValueError("Invalid evaluation case totals")
    joint, both = summary["paired"], summary["passed_both"]
    left, right = (metrics.get(k, dict(total=0, passed=0)) for k in ("supported_answer", "valid_citations"))
    failures = {k: m["total"] - m["passed"] for k, m in metrics.items()}
    failed_cases = n - summary["passed_all"]
    if (not max(0, left["total"] + right["total"] - n) <= joint <= min(left["total"], right["total"])
            or both > min(joint, left["passed"], right["passed"])
            or joint - both > left["total"] + right["total"] - left["passed"] - right["passed"]
            or not max(joint - both, int(any(failures.values()))) <= failed_cases <= sum(failures.values())
            or any(failures[k] > failed_cases for k in RATINGS if k in metrics)):
        raise ValueError("Inconsistent evaluation case totals")


def read_evaluations(data):
    from assistant_core import distinct_fields
    history = [] if data is None else json.loads(data, object_pairs_hook=distinct_fields)
    if not isinstance(history, list):
        raise ValueError("Invalid evaluation history")
    for entry in history:
        if (not isinstance(entry, dict) or entry.get("version") != 1
                or not all(isinstance(entry.get(k), str) for k in ("at", "project", "suite"))
                or not all(type(entry.get(k)) is int and entry[k] >= 0 for k in ("cases", "documents", "fallback_count"))
                or not 1 <= entry["cases"] <= 1000 or entry["fallback_count"] > entry["cases"]
                or not isinstance(entry.get("metrics"), dict) or not entry["metrics"]):
            raise ValueError("Invalid evaluation history")
        datetime.fromisoformat(entry["at"])
        for field, counts in entry["metrics"].items():
            if (field not in AUTOMATIC and field not in RATINGS or not isinstance(counts, dict)
                    or not all(type(counts.get(k)) is int for k in ("passed", "total"))
                    or not 0 <= counts["passed"] <= counts["total"] or not counts["total"]
                    or (field in RATINGS and counts["total"] > entry["cases"])
                    or type(counts.get("ratio")) not in (int, float)
                    or counts["ratio"] != round(counts["passed"] / counts["total"], 4)):
                raise ValueError("Invalid evaluation score")
        validate_case_summary(entry)
    return history


def evaluation_groups(root, project, today):
    """Give the overview and its follow-up the same most-recent-first numbering."""
    path = evaluation_path(root)
    history = read_evaluations(path.read_bytes() if path.exists() else None)
    groups = {}
    for entry in reversed(history):
        if entry["project"] == project and datetime.fromisoformat(entry["at"]).date() <= today:
            groups.setdefault(entry["suite"], []).append(entry)
    return groups


def rating_declined(current, previous):
    for name in ("supported_answer", "valid_citations"):
        a, b = current["metrics"].get(name), previous["metrics"].get(name)
        if a and b and a["total"] == b["total"] and a["passed"] < b["passed"]:
            return True
    a, b = current.get("case_summary"), previous.get("case_summary")
    return bool(a and b and a["paired"] == b["paired"] and a["passed_both"] < b["passed_both"])


def evaluation_coverage(root, project, today):
    """Count repetitions separately from the latest labeled cases in each suite."""
    groups = evaluation_groups(root, project, today)
    latest = {key: runs[0] for key, runs in groups.items()}
    evaluation = dict(sets=len(groups), repeated_sets=sum(len(runs) > 1 for runs in groups.values()),
                      runs=sum(map(len, groups.values())))
    answer_sets = [e for e in latest.values() if {"supported_answer", "valid_citations"} & e["metrics"].keys()]
    if answer_sets:
        failed, declining = [], []
        for number, runs in enumerate(groups.values(), 1):
            if any(m["passed"] < m["total"] for k, m in runs[0]["metrics"].items()
                   if k in ("supported_answer", "valid_citations")):
                failed.append(number)
                if len(runs) > 1 and rating_declined(runs[0], runs[1]):
                    declining.append(number)
        evaluation.update(sets_with_failed_ratings=len(failed), sets_with_rating_declines=len(declining))
        if failed:
            evaluation["review_set"] = (declining or failed)[0]
        known = [e for e in answer_sets if "case_summary" in e]
        paired = sum(e["case_summary"]["paired"] for e in known)
        ratings = sum(m["total"] for e in known for k, m in e["metrics"].items()
                      if k in ("supported_answer", "valid_citations"))
        evaluation.update(paired_answer_ratings=paired,
                          passed_both=sum(e["case_summary"]["passed_both"] for e in known),
                          single_answer_rating=ratings - 2 * paired, sets_without_pair_counts=len(answer_sets) - len(known))
    latest_metrics = [entry["metrics"] for entry in latest.values()]
    scores = [metrics["detected_contradiction"] for metrics in latest_metrics if "detected_contradiction" in metrics]
    challenges = dict(rated_cases=sum(s["total"] for s in scores), detected=sum(s["passed"] for s in scores))
    for metric, count, errors in (("conflict_recall", "known_conflicts", "missed"),
                                  ("conflict_specificity", "non_conflicts", "false_alarms")):
        values = [m[metric] for m in latest_metrics if metric in m]
        challenges[count] = sum(s["total"] for s in values)
        challenges[errors] = sum(s["total"] - s["passed"] for s in values)
    return evaluation, challenges


def case_summary_lines(samples):
    lines = []
    for label, run in samples:
        summary = run.get("case_summary")
        if summary is None:
            lines.append(f"{label} case totals unavailable for this older run.")
            continue
        n, paired = run["cases"], summary["paired"]
        lines.append(f"{label} run — answer support and citation validity")
        if paired:
            lines.extend([f"Cases rated on both measures — {paired}",
                          f'Cases that passed both human ratings — {summary["passed_both"]}',
                          f"Cases without both ratings — {n - paired}"])
        else:
            lines.append("No cases had both ratings. Joint performance is unknown.")
        lines.append(f'Across all supplied checks, {summary["passed_all"]}/{n} cases passed every check.')
    if len(samples) >= 2:
        current, prior = (run.get("case_summary") for _, run in samples[:2])
        if current and prior:
            if current["paired"] != prior["paired"]:
                raise ValueError("Inconsistent evaluation sets")
            for field, label in (("passed_all", "every supplied check"), ("passed_both", "both human ratings")):
                delta = current[field] - prior[field]
                if delta:
                    lines.append(f'{abs(delta)} {"more" if delta > 0 else "fewer"} '
                                 f'{"case" if abs(delta) == 1 else "cases"} passed {label} than last run.')
    return lines


def evaluation_history(root, project, number, today):
    """Compare recorded aggregates for a single project and unchanged task definitions."""
    groups = evaluation_groups(root, project, today)
    if number > len(groups):
        message = ("No recorded evaluations for this project." if not groups else
                   f"No such evaluation set. This project has {len(groups)} recorded sets.")
        return dict(saved=False, sets=len(groups), progress_text=message)
    runs = list(groups.values())[number - 1]
    latest = runs[0]
    samples = [("Latest", latest)]
    if len(runs) > 2:
        samples.append(("Previous", runs[1]))
    if len(runs) > 1:
        samples.append(("First", runs[-1]))
    lines = [f'Private evaluation set {number} of {len(groups)} by most recent use. '
             f'{len(runs)} recorded runs, {latest["cases"]} cases per run.']
    for label, run in samples:
        lines.append(f'{label} — {run["at"][:10]}, {run["documents"]} documents, '
                     f'{run["fallback_count"]} cases with retrieval fallback.')
    lines.extend(case_summary_lines(samples))
    metrics = {}
    for field, score in latest["metrics"].items():
        values = []
        for label, run in samples:
            previous = run["metrics"].get(field)
            if not previous or previous["total"] != score["total"]:
                raise ValueError("Inconsistent evaluation sets")
            values.append(f'{label.lower()} {previous["passed"]}/{previous["total"]}')
        metrics[field] = {k: score[k] for k in ("passed", "total", "ratio")}
        change = ""
        if len(runs) > 1:
            for key, run in (("since_last", runs[1]), ("since_first", runs[-1])):
                metrics[field][key] = round(score["ratio"] - run["metrics"][field]["ratio"], 4)
            change = f' ({metrics[field]["since_last"] * 100:+.2f} percentage points since last run)'
        source = "Human" if field in RATINGS else "Automatic"
        title = AUTOMATIC.get(field, field.replace("_", " ").capitalize())
        lines.append(f"{source} · {title} — " + ", ".join(values) + change)
    if len(runs) == 1:
        lines.append("Record another run of this set to compare results.")
    if number < len(groups):
        lines.append(f'Ask “Show my evaluation results for set {number + 1}.”')
    lines.append("These scores cover the recorded cases. Changes in documents, ratings or retrieval can affect them.")
    return dict(saved=False, sets=len(groups), runs=len(runs), metrics=metrics, case_summary=latest.get("case_summary"),
                progress_text="\n".join(lines))


def record_evaluation(root, project, cases, results):
    """Append a private scorecard only when explicitly requested. Never store question or answer text."""
    from filesystem import installation_lock, replace_group, snapshot
    benchmark = [{k: ("rated" if k in RATINGS else v) for k, v in case.items()} for case in cases]
    suite = hashlib.sha256(json.dumps(benchmark, sort_keys=True).encode()).hexdigest()
    name = HISTORY
    path = evaluation_path(root)
    entry = dict(at=datetime.now(UTC).isoformat(), project=project, suite=suite, version=1,
                 cases=results["cases"], documents=results["documents"], metrics=results["metrics"],
                 case_summary=results["case_summary"], fallback_count=len(results["fallback_cases"]))
    with installation_lock(root):
        old = path.read_bytes() if path.exists() else None
        history = read_evaluations(old)
        previous = [e for e in history if e["project"] == project and e["suite"] == suite]
        trend = dict(run=len(previous) + 1, recorded_at=entry["at"], suite=suite)
        if previous:
            for key, ref in (("since_first", previous[0]), ("since_last", previous[-1])):
                values = {}
                for metric, score in entry["metrics"].items():
                    before = ref["metrics"].get(metric)
                    if not isinstance(before, dict) or type(before.get("ratio")) not in (int, float):
                        raise ValueError("Invalid scorecard")
                    values[metric] = round(score["ratio"] - before["ratio"], 4)
                trend[key] = values
        history.append(entry)
        text = json.dumps(history, indent=2, allow_nan=False) + "\n"
        replace_group(root, {name: text}, expected={name: snapshot(old)})
    return trend
