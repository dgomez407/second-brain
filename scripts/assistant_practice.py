"""Reviewable learning paths and procedure drafts derived only from permitted experience."""
from collections import Counter, defaultdict
import hashlib
import json
import re
import unicodedata

from assistant_progress import declined_cards, prerequisite_met, recall_samples, recent_periods, small_number, trial_observation, rating_warning


def task_key(text):
    """Match equivalent whole-number counts and cosmetic edits without losing task context."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    key = re.sub(r"[\s.!?。]+$", "", " ".join(normalized.split()))
    if parts := task_counts(key):
        setting = re.search(r" (?:indoors|outdoors)$", key)
        counts = (count_key(part, interval) for _, part, interval in parts)
        return " and ".join(counts) + (setting[0] if setting else "")
    return key


def matching_tasks(records, topic, key, *, exclude=None):
    """A planned, active or previously attempted task cannot establish fresh transfer."""
    return [r for r in records if r["kind"] in ("decision", "experience")
            and r["state"] in ("pending", "active", "completed") and r["id"] != exclude
            and r.get("topic", "").strip().casefold() == topic and task_key(r["text"]) == key]


def validate_trial(records, row):
    topic = row.get("topic", "").strip().casefold()
    draft = next((d for d in procedure_drafts(records)
                  if d["draft_id"] == row["tests_draft"] and d["topic"] == topic), None)
    if not draft:
        raise ValueError("This plan must match the current procedure draft. Review the task again locally without sharing.")
    key = task_key(row["text"])
    if not key or matching_tasks(records, topic, key, exclude=row.get("id")):
        raise ValueError("Choose a different task and describe what changes in the new setting")
    return draft["trial_plan"]


def trial_support(plan):
    return {item["source"] for field in ("checks", "exceptions", "previous_trials") for item in plan[field]}


def procedure_conditions(records, sources):
    """Resolve limits only from the supporting records in this reader's view."""
    conditions = []
    for row in records:
        if row["id"] not in sources or not (row.get("constraints") or row.get("expected")):
            continue
        condition = dict(source=row["id"], constraints=row.get("constraints", ""),
                         expected=row.get("expected", ""), observed=row["outcome"])
        if warning := rating_warning(row):
            condition["rating_warning"] = warning
        conditions.append(condition)
    return conditions


def rating_reviews(records, topic=None):
    """Use only the reader's current reports. A mismatch never changes the reported rating."""
    reviews = []
    for row in records:
        if row.get("state") != "completed" or row["kind"] not in ("decision", "experience"):
            continue
        if topic is not None and row.get("topic", "").strip().casefold() != topic:
            continue
        if warning := rating_warning(row):
            kind = "trial" if row.get("tests_draft") else row["kind"]
            rating = "passed" if row["result"] == "pass" else "failed"
            text = f'{kind.capitalize()} reported {rating} — {row["text"]}. {row["outcome"]}'
            if row.get("constraints"):
                text += " Conditions — " + row["constraints"]
            reason = warning + f" Review locally with “Find {kind} outcomes”."
            reviews.append(dict(id=row["id"], text=text, reason=reason))
    return reviews


def mixed_request(query):
    return re.fullmatch(r"(?:which|what) tasks (?:had|have|have had) mixed results"
                        r"(?: (?:for|in) (?P<topic>.+?))?(?: page (?P<page>[1-9][0-9]{0,5}))?",
                        " ".join((query or "").split()).rstrip(".?!"), re.I)


def mixed_tasks(records, topic=""):
    """Pair the latest visible pass and failure without treating either as a correction."""
    groups = defaultdict(lambda: defaultdict(list))
    for row in records:
        if (row["kind"] not in ("experience", "decision") or row["state"] != "completed"
                or row.get("result") not in ("pass", "fail")):
            continue
        name = row.get("topic", "").strip().casefold()
        if name and (not topic or topic == name) and (key := task_key(row["text"])):
            groups[name, key][row["result"]].append(row)

    def example(rows):
        latest = max(rows, key=lambda r: (r.get("closed", ""), r["id"]))
        detail = {k: latest[k] for k in ("id", "text", "closed", "expected", "constraints", "outcome") if k in latest}
        if warning := rating_warning(latest):
            detail["warning"] = warning
        tied = sum(r.get("closed") == latest.get("closed") for r in rows) > 1
        return dict(detail, count=len(rows), tied=tied)

    def compare(left, right):
        if not left or not right:
            return "unknown"
        return "same" if " ".join(left.split()) == " ".join(right.split()) else "different"

    pairs = []
    for (name, _), results in sorted(groups.items()):
        if not results["pass"] or not results["fail"]:
            continue
        passed, failed = example(results["pass"]), example(results["fail"])
        pairs.append(dict(topic=name, passed=passed, failed=failed,
                          conditions=compare(passed.get("constraints"), failed.get("constraints")),
                          criteria=compare(passed.get("expected"), failed.get("expected"))))
    return pairs


def mixed_lines(pairs):
    for pair in pairs:
        yield (f'Mixed results for {pair["topic"]} — {pair["conditions"]} conditions, '
               f'{pair["criteria"]} criteria by recorded wording.')
        for label in ("passed", "failed"):
            row = pair[label]
            when = "one report from" if row["tied"] else "latest"
            yield (f'Reported {label} ({row["count"]} total, {when} {row.get("closed") or "date unknown"}) — '
                   f'{row["text"]} — Observed — {row["outcome"]}')
            if row.get("constraints"):
                yield "Conditions — " + row["constraints"]
            if row.get("expected"):
                yield "Success criterion — " + row["expected"]
            if row.get("warning"):
                yield row["warning"]
    if pairs:
        yield "What changed between attempts? Similar wording cannot establish the cause."


def mixed_review(records, request):
    topic = (request["topic"] or "").casefold()
    pairs = mixed_tasks(records, topic)
    page = int(request["page"] or 1)
    start = (page - 1) * 5
    shown = pairs[start:start + 5]
    lines = list(mixed_lines(shown))
    if not shown:
        lines.append("No matching pairs on this page. Only visible rated tasks with a named topic are compared.")
    if start + 5 < len(pairs):
        subject = f" for {topic}" if topic else ""
        lines.append(f'Ask “Which tasks had mixed results{subject} page {page + 1}?”')
    return dict(saved=False, mixed_tasks=shown, total=len(pairs), page=page, reuse_text="\n".join(lines))


def mixed_notice(records, topic):
    pairs = mixed_tasks(records, topic)
    if not pairs:
        return []
    lines = list(mixed_lines(pairs[:1]))
    if len(pairs) > 1:
        lines.append(f'{len(pairs) - 1} more. Ask “Which tasks had mixed results for {topic}?”')
    return lines


def procedure_drafts(records):
    """A third successful task can demonstrate transfer. Failures remain visible as exceptions."""
    retired = {r["trial_id"] for r in records if r.get("withdrawn_trial") and r.get("trial_id")}
    groups = defaultdict(list)
    for r in records:
        if (r["kind"] in ("decision", "experience") and r["state"] == "completed"
                and r.get("topic", "").strip()):
            groups[r["topic"].strip().casefold()].append(r)
    drafts = []
    for topic, group in groups.items():
        successes, exceptions, previous = {}, [], set()
        tested = set()
        for record in group:
            key = task_key(record["text"])
            if record.get("result") not in ("pass", "fail"):
                # The task was attempted, but its outcome supports neither success nor failure.
                previous.add(key)
                continue
            detail = dict(id=record["id"], action=record["text"], outcome=record["outcome"],
                          origin=record["outcome_origin"])
            if record["result"] == "pass":
                if rating_warning(record):
                    # A disputed attempt still counts as prior use of this task.
                    previous.add(key)
                    continue
                if key:
                    successes.setdefault(key, detail)
                if key not in previous and record.get("tests_draft"):
                    tested.add((record["id"], record["tests_draft"]))
            else:
                exceptions.append(detail)
            previous.add(key)
        if len(successes) < 2:
            continue
        examples = list(successes.values())
        steps = "\n".join(f"{i}. {r['action']} [{r['id']}]" for i, r in enumerate(examples[:2], 1))
        text = f"Procedure for {topic}\n{steps}"
        for failed in exceptions:
            text += f"\nException to review: {failed['outcome']} [{failed['id']}]"
        draft = dict(topic=topic, text=text, examples=examples[:2], exceptions=exceptions)
        digest = hashlib.sha256(json.dumps(draft, sort_keys=True).encode()).hexdigest()
        trials = [e for e in examples[2:] if (e["id"], digest) in tested and e["id"] not in retired and e["outcome"].strip()]
        plan = dict(
            prompt=f"Choose a different {topic} task. What would count as success before you start?",
            checks=[dict(action=e["action"], observed=e["outcome"], source=e["id"]) for e in examples[:2]],
            exceptions=[dict(action=e["action"], observed=e["outcome"], source=e["id"]) for e in exceptions],
            review="Which steps helped? What changed in this setting? Record the outcome before deciding whether to reuse it.")
        # Resolve conditions at read time so existing links and approvals keep their identities.
        plan["conditions"] = procedure_conditions(group, {e["id"] for e in examples[:2] + exceptions + trials})
        plan["previous_trials"] = [dict(action=e["action"], observed=e["outcome"], source=e["id"]) for e in trials]
        drafts.append(dict(draft_id=digest, trials=trials, requires_trial=not trials, trial_plan=plan, **draft))
    return drafts


def supported_procedure(row, drafts):
    return next((d for d in drafts if d["draft_id"] == row.get("draft_id") and d["text"] == row["text"]
                 and any(t["id"] == row.get("trial_id") for t in d["trials"])), None)


def unrated_trial(row):
    return (row["kind"] == "experience" and row.get("tests_draft") and row["state"] == "completed"
            and row.get("closed") and row.get("result") not in ("pass", "fail"))


def unrated_trials(records):
    return [dict(trial_observation(r), prompt=f'Closed without a rating on {r["closed"]}. Is the result known now?')
            for r in records if unrated_trial(r)]


def trial_questions(items, records, include_unrated, alerts=()):
    active = open_trials(items, records, alerts)
    waiting = unrated_trials(records) if include_unrated else []
    lines = [f"Open trials — {len(active)}"]
    if include_unrated:
        lines.append(f"Closed without a rating — {len(waiting)}")
    for trial in active + waiting:
        lines.append(f'{trial["topic"]} — {trial["task"]}')
        if trial["expected"]:
            lines.append("Success criterion — " + trial["expected"])
        if trial["constraints"]:
            lines.append("Limit — " + trial["constraints"])
        if trial.get("observed"):
            lines.append("Earlier observation — " + trial["observed"])
        lines.append(trial["prompt"])
    if waiting:
        lines.append("To report a late result, start with “We now know”, name the trial and say what happened.")
    return dict(open_trials=active, unrated_trials=waiting, progress_text="\n".join(lines))


def open_trials(items, records, alerts=()):
    plans = [row for row in items if row["kind"] == "experience" and row.get("tests_draft")]
    if not plans:
        return []
    available = {d["draft_id"] for d in procedure_drafts(records)}
    issues = defaultdict(set)
    for alert in alerts:
        for key in alert["affected"]:
            issues[key].add(alert["state"])
    result = []
    for row in plans:
        visible = row["tests_draft"] in available
        warnings = sorted(issues[row["id"]])
        notes = []
        if not visible:
            notes.append("The original draft is unavailable. Review the supporting examples first.")
        if warnings:
            notes.append("Evidence " + ", ".join(warnings) + ". Check the original sources locally before continuing.")
        prompt = (" ".join(notes) + " Outcome unknown. You can still report what happened." if notes else
                  "What happened compared with the success criterion? Which steps helped?")
        result.append(dict(id=row["id"], topic=row["topic"], task=row["text"],
                           expected=row.get("expected", ""), constraints=row.get("constraints", ""),
                           draft_visible=visible, source_warnings=warnings, prompt=prompt))
    return result


def procedure_reviews(items, records, alerts=()):
    available = {r["id"] for r in items}
    reviews = [dict(id=r["id"], topic=r.get("topic"), reason="Supporting experience changed or is unavailable.",
                 next_step="Review exceptions and test a current draft on a new task before approval.")
            for r in records if r["kind"] == "procedure" and r.get("draft_id")
            and (r.get("review_required") or r["state"] == "active" and r["id"] not in available)]
    if reviews:
        tested = {d["topic"] for d in procedure_drafts(records) if d["trials"]}
        for review in reviews:
            if review["topic"] in tested:
                review["next_step"] = "Review the successful trial and exceptions locally before adopting a replacement."
    for item in items:
        if item["kind"] != "procedure":
            continue
        reasons = sorted({a["state"] for a in alerts if item["id"] in a["affected"]})
        if reasons:
            reviews.append(dict(id=item["id"], topic=item.get("topic"), reason="Evidence " + ", ".join(reasons),
                                next_step="Check the cited sources before applying the procedure."))
    return reviews


def validate_procedure(records, draft_id, trial_id):
    draft = next((d for d in procedure_drafts(records) if d["draft_id"] == draft_id), None)
    if not draft or not any(ex["id"] == trial_id for ex in draft["trials"]):
        raise ValueError("Refresh the draft and cite an independent successful transfer trial")
    return draft


def reuse_request(query):
    return re.fullmatch(r"(?:(?:can|should|could) (?:i|we) (?:re)?use|how (?:can|should) (?:i|we) test) "
                        r"(?:the |my |our )?(.+?) procedure "
                        r"(?:for|on|with) (.+)", " ".join(query.split()).rstrip("?!"), re.I)


SETTING_LIMIT = re.compile(r"(indoor|outdoor)s?(?: (?:testing|use|operation))? only[.!]?", re.I)


COUNT_NUMBER = r"(?:0|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})"
ONES = r"(?:one|two|three|four|five|six|seven|eight|nine)"
SMALL_COUNT = (rf"(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[ -]{ONES})?|"
               rf"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|{ONES})")
SPOKEN_COUNT = rf"(?:(?:{ONES}|a) hundred(?: (?:and )?{SMALL_COUNT})?|{SMALL_COUNT}|zero)"
COUNT_VALUE = rf"(?:{COUNT_NUMBER}|{SPOKEN_COUNT})"
BETWEEN_COUNTS = rf"between (?P<first>{COUNT_VALUE}) and (?P<last>{COUNT_VALUE})"
COUNT_LITERAL = re.compile(rf"\b(?:{BETWEEN_COUNTS}|{COUNT_VALUE})\b", re.I | re.ASCII)
COUNT_UNIT = r"row|record|page|file|document|participant|reviewer|respondent|item|sample|entry|person"
COUNT_RANGE = re.compile(
    rf"(?:(?:between (?P<low>{COUNT_NUMBER}) and |(?P<bound>up to|at most|at least|under|over|"
    rf"more than|fewer than|less than|no more than|no fewer than|exactly) )?"
    rf"(?P<count>{COUNT_NUMBER}) (?P<unit>(?:{COUNT_UNIT})s?|entries|people))"
    rf"(?: per (?P<per>{COUNT_UNIT}|team|batch|hour|day|week|month))?[.!]?", re.I)
COUNT_TASK = re.compile(
    r"(?:(?:a |an |the )?(?:new )?(?:spreadsheet|report|file|document|dataset|table|survey|batch|group|team|panel)"
    r" (?:of|with|containing) )?(.+)", re.I)
COUNT_DESCRIPTION = re.compile(
    rf"(?:a |an |the )?(?:new )?({COUNT_NUMBER})-({COUNT_UNIT}) "
    r"(?:report|note|document|spreadsheet|file|batch|dataset|table|survey|panel|team|group)[.!]?", re.I)


def count_digits(value):
    text = value.casefold()
    if text[0].isdigit():
        return text.replace(",", "")
    hundreds, separator, rest = text.partition(" hundred")
    if not separator:
        return str(small_number(text))
    remainder = small_number(rest.strip().removeprefix("and ")) if rest else 0
    return str(100 * small_number(hundreds) + remainder)


def normalize_count(match):
    # Match both endpoints before interpreting the 'and' inside a spoken number.
    if match["first"]:
        return f'between {count_digits(match["first"])} and {count_digits(match["last"])}'
    return count_digits(match[0])


def count_range(text, *, task=False):
    """Parse one integer interval. Keep an explicit denominator as part of the unit."""
    if task and (description := COUNT_DESCRIPTION.fullmatch(text)):
        text = f"{description[1]} {description[2]}"
    elif task and (phrase := COUNT_TASK.fullmatch(text)):
        text = phrase[1]
    match = COUNT_RANGE.fullmatch(text)
    if not match or not (task or match["low"] or match["bound"]):
        return None
    unit = match["unit"].lower()
    unit = {"entries": "entry", "people": "person"}.get(unit, unit.removesuffix("s"))
    if match["per"]:
        unit += " per " + match["per"].casefold()
    n = int(match["count"].replace(",", ""))
    bound = (match["bound"] or "").lower()
    if match["low"]:
        low, high = int(match["low"].replace(",", "")), n
    elif bound in ("up to", "at most", "no more than", "under", "fewer than", "less than"):
        low, high = 0, n - int(bound in ("under", "fewer than", "less than"))
    elif bound in ("at least", "no fewer than", "over", "more than"):
        low, high = n + int(bound in ("over", "more than")), float("inf")
    else:
        low = high = n
    if low <= high:
        return unit, low, high


COUNT_EVENT = re.compile(
    r"(.+?) ((?:attended|arrived|registered|responded|participated|passed|failed|completed|withdrew|"
    r"were (?:approved|rejected|processed|received|reviewed|submitted|tested))"
    r"(?: in (?:19|20)[0-9]{2})?)\.?", re.ASCII)


def event_count(text):
    """Recognize one complete observation. Keep the event, year and denominator together."""
    if len(text) > 240:
        return None
    match = COUNT_EVENT.fullmatch(" ".join(text.casefold().split()))
    if not match:
        return None
    amount = COUNT_LITERAL.sub(normalize_count, match[1])
    if not COUNT_RANGE.fullmatch(amount) or amount.endswith((".", "!")):
        return None
    if interval := count_range(amount, task=True):
        unit, low, high = interval
        return (unit, match[2]), (low, high)


def disjoint_counts(first, second):
    return first[1] < second[0] or second[1] < first[0]


def describe_count(bounds):
    low, high = bounds
    if low == high:
        return str(low)
    if high == float("inf"):
        return f"at least {low}"
    return f"{low} through {high}"


CLAUSE_BREAK = re.compile(rf"\b{BETWEEN_COUNTS}\b|\b{SPOKEN_COUNT}\b|(?P<join> and )", re.I | re.ASCII)


def count_phrases(text):
    """Keep the original spans, including 'and' inside a range or number."""
    start = 0
    for match in CLAUSE_BREAK.finditer(text):
        if match["join"]:
            yield text[start:match.start()].strip()
            start = match.end()
    yield text[start:].strip()


COUNT_ACTION = re.compile(
    r"^(?:review|inspect|audit|read|check|test|compare|validate|verify|analyze|analyse|process|"
    r"sort|count|collect|prepare|summarize|summarise|write|edit|translate|interview|survey|recruit) "
    r"(?!of |with |containing )", re.I)


def task_counts(text):
    """Keep the action in the task identity while comparing the quantities separately."""
    if action := COUNT_ACTION.match(text):
        text = text[action.end():]
    text = re.sub(r" (?:indoors|outdoors)[.!]?$", "", text, flags=re.I)
    result = []
    for phrase in count_phrases(text):
        normalized = COUNT_LITERAL.sub(normalize_count, phrase)
        if interval := count_range(normalized, task=True):
            result.append((phrase, normalized, interval))
            continue
        pair = re.fullmatch(r"(.+) with (.+)", phrase, re.I)
        if not pair:
            return []
        container, content = pair.groups()
        outer = COUNT_LITERAL.sub(normalize_count, container)
        inner = COUNT_LITERAL.sub(normalize_count, content)
        parent = count_range(outer, task=True)
        if not parent or " per " in parent[0] or COUNT_DESCRIPTION.fullmatch(outer):
            return []
        inner = re.sub(r" each(?=[.!]?$)", " per " + parent[0], inner, flags=re.I)
        child = count_range(inner, task=True)
        if not child or " per " not in child[0]:
            return []
        result.extend(((container, outer, parent), (content, inner, child)))
    if action and result:
        phrase, normalized, interval = result[0]
        result[0] = action[0] + phrase, action[0] + normalized, interval
    return result


def count_key(part, interval):
    """Use the accepted integer range for identity while retaining the object and action."""
    verb = COUNT_ACTION.match(part)
    action = verb[0] if verb else ""
    phrase = part[len(action):]
    unit, low, high = interval
    if low == high:
        amount = str(low)
    elif high == float("inf"):
        amount = f"at least {low}"
    elif low == 0:
        amount = f"up to {high}"
    else:
        amount = f"between {low} and {high}"
    if description := COUNT_DESCRIPTION.fullmatch(phrase):
        container = phrase[:description.start(1)] + phrase[description.end(2):].strip()
        if low != 1:
            unit = {"entry": "entries", "person": "people"}.get(unit, unit + "s")
        return f"{action}{container} with {amount} {unit}"
    task = COUNT_TASK.fullmatch(phrase)
    if not task or not (count := COUNT_RANGE.fullmatch(task[1])):
        return part
    prefix = phrase[:task.start(1)]
    if prefix:
        prefix = re.sub(r" (?:of|containing) $", " with ", prefix)
    return action + prefix + amount + " " + task[1][count.start("unit"):]


def limit_clauses(text):
    """Accept a conjunction only if every clause is understood."""
    result = []
    for part in count_phrases(text):
        interval = count_range(COUNT_LITERAL.sub(normalize_count, part))
        if not interval and not SETTING_LIMIT.fullmatch(part):
            return []
        result.append((part, interval))
    return result


def count_checks(task, conditions, plan=None, proposed=""):
    """Compare each visible limit independently, including limits from failed examples."""
    actual = defaultdict(list)
    for phrase, _, (unit, start, end) in task_counts(task):
        actual[unit].append((phrase, start, end))
    examples = {}
    if plan:
        for group in ("checks", "exceptions", "previous_trials"):
            basis = "failure" if group == "exceptions" else "success"
            for row in plan[group]:
                examples[row["source"]] = dict(basis=basis, action=row["action"], observed=row["observed"])
    checks = []
    for condition in [*conditions, dict(source=None, constraints=proposed)]:
        source = condition["source"]
        example = examples.get(source, dict(basis="proposed" if source is None else "example"))
        for constraint, limit in limit_clauses(condition["constraints"]):
            if not limit:
                continue
            unit, low, high = limit
            relation, quote = "unknown", ""
            if len(actual[unit]) == 1:
                quote, start, end = actual[unit][0]
                if start > high or end < low:
                    relation = "outside"
                elif low <= start and end <= high:
                    relation = "inside"
                else:
                    relation = "overlap"
            checks.append(dict(source=source, **example, constraint=constraint, quote=quote, relation=relation))
    return checks


def count_questions(checks):
    questions = []
    priority = {"outside": 0, "overlap": 1, "unknown": 2, "inside": 3}
    if len({c["source"] for c in checks}) < len(checks):
        checks = sorted(checks, key=lambda c: priority[c["relation"]])
    for check in checks:
        rule, quote = check["constraint"], check["quote"]
        basis = check["basis"]
        label = {"proposed": "Proposed limit", "failure": "Earlier failure", "success": "Earlier success",
                 "example": "Earlier example", "open": "Open plan", "unrated": "Unrated attempt",
                 "prior": "Prior attempt"}[basis]
        if "action" in check:
            label += f' ({check["action"]})'
        match check["relation"]:
            case "outside":
                question = f'"{quote}" falls outside "{rule}". What changes at this scale?'
            case "overlap":
                question = f'"{quote}" only partly overlaps "{rule}". What count will you actually test?'
            case "unknown":
                if " per " in rule.casefold():
                    question = f'What count should we compare with "{rule}"? Specify the rate separately from the total.'
                else:
                    question = f'What count should we compare with "{rule}"?'
            case "inside":
                prompt = {"failure": "What will prevent the same failure?",
                          "proposed": "How will you check the result?"}.get(basis, "What else needs to match?")
                question = f'"{quote}" fits "{rule}" by count alone. {prompt}'
        questions.append(f"{label} — {question}")
    return questions


def setting_checks(task, conditions):
    """Compare explicit setting words only. A wording match cannot establish suitability."""
    words = re.findall(r"\b(?:indoor|outdoor)s?\b", task, flags=re.I)
    uncertain = re.search(r"\b(?:not|no|never|except|without|unless|possibly|maybe|or|if|but|instead|rather|"
                          r"avoid|unsure|unknown|from|formerly|isn.t|won.t|don.t)\b", task, re.I)
    quote = words[0] if len(words) == 1 and not uncertain else ""
    checks = []
    for condition in conditions:
        for constraint, interval in limit_clauses(condition["constraints"]):
            if interval:
                continue
            rule = SETTING_LIMIT.fullmatch(constraint)
            relation = "unknown"
            if quote:
                relation = "inside" if quote.casefold().rstrip("s") == rule[1].casefold() else "outside"
            checks.append(dict(source=condition["source"], constraint=constraint, quote=quote, setting=relation))
    return checks


def setting_questions(checks, proposed_checks=()):
    questions = []
    if any(c["setting"] == "outside" for c in checks):
        questions.append("The task mentions a setting outside the stated limit. Where will you actually test it?")
    elif any(c["setting"] == "unknown" for c in checks):
        questions.append("What setting will you use? The task does not specify one unambiguous setting.")
    settings = {SETTING_LIMIT.fullmatch(c["constraint"].strip())[1].casefold() for c in checks}
    if len(settings) > 1:
        questions.append("The examples cover different settings. Which steps and exceptions apply here?")
    for check in proposed_checks:
        if check["setting"] == "outside":
            questions.append(f'The task conflicts with the proposed setting “{check["constraint"]}”. Where will you test it?')
        elif check["setting"] == "unknown":
            questions.append(f'Can you confirm the proposed setting “{check["constraint"]}” for this task?')
    if any(settings - {SETTING_LIMIT.fullmatch(c["constraint"])[1].casefold()} for c in proposed_checks):
        questions.append("The proposed limit differs from an earlier limit. What changes in the new setting?")
    return questions


def reuse_text(review):
    """Render source-linked findings without asking a client to join records by ID."""
    status = review["reuse_status"]
    if status == "draft_only":
        summary = ("This is a draft. Verify its evidence before planning a trial." if review.get("source_warnings")
                   else "This is a draft. Test it on a new task before adopting it.")
    elif status == "awaiting_approval":
        summary = "A trial succeeded. This draft still needs separate local review and approval."
    elif status == "verify_sources":
        summary = "This procedure has an approved trial. Check the original sources first."
    else:
        summary = "This procedure has an approved trial. Check whether it applies to this task."
    limits = {c["source"]: c for c in review["conditions"]}
    counts = defaultdict(list)
    for check in review["count_checks"]:
        counts[check["source"]].append(check)
    if review["distinct_wording"]:
        lines = [summary, f'Proposed task — {review["task"]}',
                 "No visible task matches this wording. What makes this a different test?"]
    else:
        lines = [f'Proposed task — {review["task"]}', "New transfer test? No. This task already appears in the visible work."]
        matches = review["matching_plans"] + review["prior_attempts"]
        if any(m.get("task") and m["task"].casefold() != review["task"].casefold() for m in matches):
            key = task_key(review["task"])
            if parts := task_counts(key):
                lines.append(f"Both descriptions allow the same whole-number counts — {key}.")
                for _, _, (unit, low, high) in parts:
                    name, _, denominator = unit.partition(" per ")
                    if denominator:
                        lines.append(f"{name.title()} count applies per {denominator} — {describe_count((low, high))}.")
        for match in matches:
            state = match.get("state") or match["result"]
            label = {"active": "open", "pending": "awaiting review", "fail": "failed",
                     "pass": "passed", "unrated": "unrated"}[state]
            lines.append("Matching task status — " + label)
            if state == "pending":
                lines.append("Check the matching proposal before planning another trial.")
                continue
            if state == "active":
                lines.append(f'A matching {match["kind"]} is already open — {match["task"]}')
            else:
                lines.append(f'Previous attempt — {match["task"]}. Observed — {match["outcome"]}')
            comparisons = counts[match["id"]]
            for check in comparisons:
                lines.append(f'Count — {check["relation"]}. Limit — {check["constraint"]}')
            if match["constraints"] and not any(c["constraint"] == match["constraints"] for c in comparisons):
                lines.append("Limit — " + match["constraints"])
            if match["expected"]:
                lines.append("Success criterion — " + match["expected"])
        lines.append("This procedure is still a draft." if status == "draft_only" else summary)
    examples = [("Earlier success", row) for row in review["checks"]]
    examples.extend(("Earlier failure", row) for row in review["exceptions"])
    if trial := review.get("trial"):
        examples.append(("Successful trial", dict(action=trial["action"], observed=trial["outcome"], source=trial["id"])))
    examples.extend(("Trial awaiting review", row) for row in review.get("candidate_trials", []))
    for label, example in examples:
        warnings = review.get("example_warnings", {}).get(example["source"], [])
        caution = " Evidence " + ", ".join(warnings) + "." if warnings else ""
        lines.append(f'{label} — {example["action"]}.{caution} Observed — {example["observed"]}')
        if condition := limits.get(example["source"]):
            comparisons = counts[example["source"]]
            if condition["constraints"] and not any(c["constraint"] == condition["constraints"] for c in comparisons):
                lines.append(f'Limit — {condition["constraints"]}')
            for count in comparisons:
                phrase = f'{count["quote"]} — ' if len(comparisons) > 1 and count["quote"] else ""
                lines.append(f'{phrase}Count comparison — {count["relation"]}. Limit — {count["constraint"]}')
            if condition["expected"]:
                lines.append(f'Success criterion — {condition["expected"]}')
            if condition.get("rating_warning"):
                lines.append(condition["rating_warning"])
    if review.get("source_warnings"):
        affected = [row["action"] for _, row in examples if row["source"] in review.get("example_warnings", {})]
        scope = (f' for “{affected[0]}”' if len(affected) == 1 and len(affected[0]) <= 120 else
                 f" for {len(affected)} of {len(examples)} examples and trials")
        guidance = ("Check the original sources locally before reuse." if status == "verify_sources" else
                    "Check the original sources locally before testing or adopting these steps.")
        lines.insert(0, "Evidence " + ", ".join(review["source_warnings"]) + (scope if affected else "") +
                     ". " + guidance)
    return "\n".join([*lines, *review["questions"]])


def matching_drafts(records, topic):
    topic = topic.casefold()
    return [d for d in procedure_drafts(records) if topic in ("this", "that") or d["topic"] == topic]


def transfer_review(request, items, records, alerts):
    topic, task = request.groups()
    topic = topic.casefold()
    drafts = matching_drafts(records, topic)
    key = task_key(task)
    if len(drafts) != 1 or not key:
        if not drafts and topic not in ("this", "that"):
            if notice := mixed_notice(records, topic):
                prompt = "No procedure draft is ready. Review the mixed results before reusing these steps."
                return dict(saved=False, prompt=prompt, reuse_text="\n".join([prompt, *notice]))
            if reviews := rating_reviews(records, topic):
                return dict(saved=False, prompt=reviews[0]["text"] + " " + reviews[0]["reason"])
        return dict(saved=False, prompt="Which available procedure and new task should we compare?")
    draft, = drafts
    topic = draft["topic"]
    approved = [r for r in items if r["kind"] == "procedure" and supported_procedure(r, drafts)]
    if len(approved) > 1:
        return dict(saved=False, prompt="Which approved trial should we compare?", choices=[r["id"] for r in approved])
    matches = matching_tasks(records, topic, key)
    plans, prior = [], []
    for row in matches:
        if row["state"] == "pending":
            plans.append(dict(state="pending"))
            continue
        kind = "trial" if row.get("tests_draft") else row["kind"]
        detail = dict(id=row["id"], kind=kind, task=row["text"], expected=row.get("expected", ""),
                      constraints=row.get("constraints", ""))
        if row["state"] == "active":
            plans.append(dict(detail, state="active"))
        else:
            result = row.get("result")
            prior.append(dict(detail, outcome=row["outcome"], result=result if result in ("pass", "fail") else "unrated"))
    plan = draft["trial_plan"]
    review = dict(saved=False, topic=topic, task=task, reuse_status="draft_only", draft_id=draft["draft_id"],
                  checks=plan["checks"],
                  exceptions=plan["exceptions"], prior_attempts=prior, matching_plans=plans, distinct_wording=not matches,
                  prompt="What changes in this setting, which exceptions apply, and what would count as success?")
    sources = {check["source"] for check in plan["checks"] + plan["exceptions"]}
    questions = mixed_notice(records, topic)
    questions.extend(r["text"] + " " + r["reason"] for r in rating_reviews(records, topic)
                     if r["id"] not in sources)
    if any(row["result"] == "fail" for row in prior):
        questions.append("This task failed before. What has changed since that attempt?")
    if any(row["state"] == "active" and row["kind"] == "trial" for row in plans):
        questions.append("What happened in the open trial? Leave the plan open if you don’t know yet.")
    if any(row["result"] == "unrated" and row["kind"] in ("trial", "decision") for row in prior):
        questions.append("A previous attempt closed without a rating. If the result is known, start with "
                         "“We now know” and name the decision or trial, the result and the observation.")
    if matches:
        review["prompt"] = "Choose a different task to test transfer. What changes in the new setting?"
    if approved:
        procedure, = approved
        if warning := procedure.get("practice_warning"):
            questions.insert(0, warning)
        trial = next(t for t in draft["trials"] if t["id"] == procedure["trial_id"])
        sources.add(trial["id"])
        warnings = sorted({a["state"] for a in alerts if procedure["id"] in a["affected"]})
        if warnings:
            questions.insert(0, "Can you verify the original evidence before relying on this procedure?")
        review.update(procedure_id=procedure["id"], trial=trial, source_warnings=warnings,
                      reuse_status="verify_sources" if warnings else "review_fit")
    elif draft["trials"]:
        review.update(reuse_status="awaiting_approval", candidate_trials=plan["previous_trials"])
        sources.update(t["id"] for t in draft["trials"])
    issues = defaultdict(set)
    for alert in alerts:
        for key in sources.intersection(alert["affected"]):
            issues[key].add(alert["state"])
    review["example_warnings"] = {key: sorted(states) for key, states in issues.items()}
    if not approved:
        warnings = sorted({state for states in issues.values() for state in states})
        review["source_warnings"] = warnings
        if warnings:
            questions.insert(0, "Can you verify the original evidence behind the examples and exceptions?")
        elif draft["trials"]:
            questions.append(f'Did the trial test a genuinely different task? To review locally, say “Adopt the {topic} procedure”.')
        elif not matches:
            questions.append("Which example steps will you test before considering this draft for approval?")
    conditions = procedure_conditions(records, sources)
    if conditions:
        questions.append("Do the original constraints and success criteria still apply to the new task?")
    # Keep matching plans and unrated reports out of the evidence for the draft.
    extra = [r for r in plans + prior if r.get("id") and r["id"] not in sources and r.get("constraints")]
    checks = setting_checks(task, conditions)
    counts = count_checks(task, conditions, plan)
    for row in extra:
        limits = [dict(source=row["id"], constraints=row["constraints"])]
        checks.extend(setting_checks(task, limits))
        basis = "open" if row.get("state") == "active" else "unrated" if row["result"] == "unrated" else "prior"
        counts.extend(dict(check, basis=basis, action=row["task"]) for check in count_checks(task, limits))
    review.update(conditions=conditions, setting_checks=checks, count_checks=counts,
                  questions=[*count_questions(counts), *setting_questions(checks), *questions, review["prompt"]])
    review["reuse_text"] = reuse_text(review)
    return review


def focused_quiz(query):
    return re.fullmatch(r"(?:quiz|test) me on (?:what i(?:['’]m| am) forgetting|"
                        r"my weak areas|what i(?:['’]ve| have) forgotten)(?: (?:in|for|on) (.+))?",
                        " ".join(query.casefold().split()).rstrip(".?!"))


def declining_cards(cards, due, topic):
    scoped = [card for card in cards if not topic or " ".join(card.get("topic", "").casefold().split()) == topic]
    periods = recent_periods(recall_samples(scoped))
    if not periods:
        return dict(recall=[], prompt="I need two months of recall results to compare. Try a regular quiz.")
    start, end, first, last = periods
    declined = declined_cards(first, last)
    prompts = [card for card in due if card["id"] in declined]
    result = dict(recall=prompts, from_month=start, to_month=end, declined=len(declined))
    if not prompts:
        result["prompt"] = "No repeated card with a lower score is available for practice right now."
    return result


def learning(items, today, records=(), alerts=(), query=""):
    if query in ("open_trials", "unresolved_trials"):
        return trial_questions(items, records, query == "unresolved_trials", alerts)
    if request := mixed_request(query):
        return mixed_review(records, request)
    if request := reuse_request(query):
        return transfer_review(request, items, records, alerts)
    cards = {r["id"]: r for r in items if r["kind"] == "card"}
    due, progress, blocked = [], [], []
    for key, card in cards.items():
        attempts = card.get("attempts", [])
        progress.append(dict(id=key, topic=card.get("topic", "general"), attempts=len(attempts),
                             passed=sum(a["success"] for a in attempts), interval=card.get("interval", 0)))
        prereq = card.get("prerequisite")
        if not prerequisite_met(card, cards, today):
            blocked.append(dict(id=key, prerequisite=prereq))
        elif card.get("due", card["created"]) <= str(today):
            due.append(dict(id=key, prompt=card["text"], evidence=card["evidence"]))
    topics = defaultdict(Counter)
    for row in progress:
        topics[row["topic"]].update(attempts=row["attempts"], passed=row["passed"], cards=1)
    progress.sort(key=lambda row: (row["interval"], row["id"]))
    order = {row["id"]: i for i, row in enumerate(progress)}
    due.sort(key=lambda card: order[card["id"]])
    if quiz := focused_quiz(query):
        return declining_cards(cards.values(), due, quiz[1])
    return dict(drafts=procedure_drafts(records), open_trials=open_trials(items, records, alerts),
                rating_reviews=rating_reviews(records),
                procedure_reviews=procedure_reviews(items, records, alerts),
                evidence_alerts=list(alerts), recall=due, performance=progress, blocked=blocked, topics=topics,
                procedures=[r for r in items if r["kind"] == "procedure"])
