"""Voluntary reflections and read-only comparisons over already authorized project records."""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import UTC, datetime
import hashlib
import json
from statistics import mean, median
from fractions import Fraction
import re


# Record the category and optional time estimate, never the user's utterance.
RESEARCH_ITEMS = ("checkpoint", "claim", "lesson", "procedure", "decision")
RESEARCH_TIME = "research_minutes_saved"
TIME_METRICS = ("resume_minutes", RESEARCH_TIME)
RESUME_RATINGS = ("resumed", "repeated")
TIME_RATINGS = ("minutes", "research_saved", "research_cost")
RESEARCH_DURATION = r" (.+?)(?: of research(?: time)?| researching| on research)"
WRAP_SUBJECT = r"(?:that|this|the|my) (?:wrap[- ]?up|session summary)"
CLIENT_COMPARISON = "client_comparison"
CONFLICT_WARNING = "conflict_warning"
SELF_REPORTS = {
    "conflict_helped": (CONFLICT_WARNING, None, ("decision",),
                        r"(?:that|this|the) (?:conflict|contradiction) warning (?:helped|was (?:helpful|useful))"),
    "conflict_false_alarm": (CONFLICT_WARNING, None, ("decision",),
                             r"(?:that|this|the) (?:(?:conflict|contradiction) )?warning was a false alarm"),
    "conflict_missed": (CONFLICT_WARNING, None, ("decision",),
                        r"(?:you|(?:my|the) assistant) missed (?:a|the) (?:conflict|contradiction)"),
    "clients_matched": (CLIENT_COMPARISON, None, ("checkpoint",),
                        r"(?:both|my|the) (?:assistants|clients) gave (?:me )?the same answer|"
                        r"(?:both|the|their) answers matched|(?:both|my|the) (?:assistants|clients) agreed"),
    "clients_scoped": (CLIENT_COMPARISON, None, ("checkpoint",),
                       r"(?:the|their) answers (?:differed|were different) because of (?:different )?permissions"),
    "clients_differed": (CLIENT_COMPARISON, None, ("checkpoint",),
                         r"(?:my|the|both) (?:assistants|clients) disagreed unexpectedly|"
                         r"(?:the|their) answers differed unexpectedly"),
    "wrap_complete": ("wrap_coverage", True, ("checkpoint",),
                      WRAP_SUBJECT + r" (?:covered|captured|included) everything (?:important|that mattered)"),
    "wrap_missed": ("wrap_coverage", False, ("checkpoint",),
                    WRAP_SUBJECT + r" (?:missed|left out) something important"),
    "wrap_focused": ("wrap_relevance", True, ("checkpoint",),
                     WRAP_SUBJECT + r" (?:only included|included only|kept only) what mattered"),
    "wrap_extra": ("wrap_relevance", False, ("checkpoint",),
                   WRAP_SUBJECT + r" (?:included|kept) (?:too much|unnecessary details)"),
    "research_saved": (RESEARCH_TIME, None, RESEARCH_ITEMS, r"(?:(?:that|this|you) saved me|i saved)" + RESEARCH_DURATION),
    "research_cost": (RESEARCH_TIME, None, RESEARCH_ITEMS, r"(?:(?:that|this|you) cost me|i spent (?:an )?extra)" + RESEARCH_DURATION),
    "minutes": ("resume_minutes", None, ("checkpoint",), r"it took me (.+) to (?:resume|get back up to speed)"),
    "resumed": ("resume_without_repetition", True, ("checkpoint",), r"i (?:resumed|picked up) without repeating myself"),
    "repeated": ("resume_without_repetition", False, ("checkpoint",), r"i had to (?:repeat myself|explain that again)"),
    "reused": ("lesson_reuse", True, ("lesson", "procedure"), r"i (?:reused|applied) (?:that|this) (?:lesson|procedure)"),
    "not_reusable": ("lesson_reuse", False, ("lesson", "procedure"), r"i could(?:n.t| not) reuse (?:that|this) (?:lesson|procedure)"),
    "respected": ("correction_retained", True, ("correction",), r"you remembered (?:that|my) correction"),
    "forgotten": ("correction_retained", False, ("correction",), r"you forgot (?:that|my) correction"),
    "avoided": ("mistake_avoided", True, ("lesson", "correction", "procedure"), r"that helped me avoid (?:the same|a) mistake"),
    "recurred": ("mistake_avoided", False, ("lesson", "correction", "procedure"), r"i made the same mistake again"),
}


def small_number(text):
    if re.fullmatch(r"[0-9]{1,4}", text):
        return int(text)
    units = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
             "fourteen fifteen sixteen seventeen eighteen nineteen").split()
    if text in ("a", "an"):
        return 1
    if text in units:
        return units.index(text)
    tens = "twenty thirty forty fifty sixty seventy eighty ninety".split()
    parts = text.replace("-", " ").split()
    if parts and parts[0] in tens:
        base = (tens.index(parts[0]) + 2) * 10
        if len(parts) == 1:
            return base
        if len(parts) == 2 and parts[1] in units[1:10]:
            return base + units.index(parts[1])
    return None


def duration_minutes(text):
    """Parse one estimate. Never silently choose an endpoint of a range."""
    if text in ("half an hour", "half hour"):
        return 30
    if text in ("a quarter of an hour", "a quarter hour", "quarter of an hour"):
        return 15
    match = re.fullmatch(r"(.+?) hours?(?: (?:and )?(.+) minutes?)?", text)
    if match:
        hours = small_number(match[1])
        extra = small_number(match[2]) if match[2] else 0
        if hours is not None and extra is not None and extra < 60:
            return hours * 60 + extra
    match = re.fullmatch(r"(.+) minutes?", text)
    return small_number(match[1]) if match else None


def compare_choices(receipt, selection):
    """Check an independently supplied list against a verified numbered receipt."""
    def unknown(message):
        return dict(saved=False, comparison="unknown", approval_status=receipt["approval_status"], progress_text=message)

    if receipt["approval_status"] not in ("unchanged", "project_changed"):
        return unknown(receipt["progress_text"])
    if not receipt["numbered_review"]:
        return unknown("The latest approval was not a numbered review. Check the original review locally.")
    prompt = ("Give your original choices, for example “I accepted 1 and 4 and deferred 2.” "
              "Unlisted numbers count as skipped. Nothing will be changed.")
    expected = {}
    selection = " ".join(selection.casefold().split()).rstrip(".!?")
    group = None
    if re.search(r"\d,\d{3}\b", selection):
        return unknown(prompt)
    for part in re.split(r",\s*(?:and )?| and |[.;] (?=(?:i )?(?:accepted|approved|deferred|skipped) )", selection):
        if match := re.fullmatch(r"(?:i )?(accepted|approved|deferred|skipped) (.+)", part):
            group = "accepted" if match[1] == "approved" else match[1]
            part = match[2]
        part = re.sub(r"^(?:items?|numbers?) ", "", part)
        number = small_number(part)
        if not group or not number or number in expected or part in ("a", "an"):
            return unknown(prompt)
        expected[number] = group
    recorded = {n: group for group, numbers in receipt["positions"].items() for n in numbers}
    if expected.keys() - recorded.keys():
        return unknown("A number is outside the latest review. Check which preview you used.")
    changes = [dict(number=n, expected=expected.get(n, "skipped"), recorded=recorded[n])
               for n in sorted(recorded) if expected.get(n, "skipped") != recorded[n]]
    lines = ["Your choices differ from the receipt." if changes else "Your choices match the receipt."]
    for row in changes:
        lines.extend([f'Item {row["number"]}', f'Expected — {row["expected"]}', f'Recorded — {row["recorded"]}'])
    lines.append("Unlisted numbers count as skipped.")
    lines.append("The supplied preview reference matches the latest receipt." if receipt["preview_verified"] else
                 "Only the latest review numbers were compared. The original preview was not verified.")
    lines.append(receipt["progress_text"])
    return receipt | dict(comparison="different" if changes else "match", differences=changes, progress_text="\n".join(lines))


def evaluation_request(text):
    return re.fullmatch(r"(?:how (?:have you|has (?:my|the) assistant) performed on my evaluations|"
                        r"show (?:me )?my evaluation (?:history|results)|"
                        r"how (?:has|have) (?:my|our) evaluation (?:scores|results) changed)"
                        r"(?: for set ([1-9][0-9]{0,5}))?", " ".join((text or "").split()).rstrip(".!?"), re.I)


def progress_request(text):
    phrase = text.strip(".!?")
    changes = re.fullmatch(
        r"what(?:['’]s| has)? changed since (?:(?:(?:the|our|my) )?last (?:checkpoint|session)|"
        r"(?:we|i) (?:last worked on this|left off))(?:,? page ([1-9][0-9]{0,5}))?", phrase)
    if changes:
        return "progress", "checkpoint_changes=" + (changes[1] or "1")
    if re.fullmatch(r"(?:how (?:do|can) i (?:know|tell) (?:if |whether |that )?|"
                    r"what evidence (?:do (?:we|i) have|is there) that )"
                    r"(?:this is|you are|you're|you’re|(?:my|the) assistant is) helping(?: me)?", phrase):
        return "progress", "field_review"
    if re.fullmatch(r"how consistent are (?:my |the )?(?:assistants|clients)|"
                    r"(?:show|review) (?:me )?(?:my )?(?:assistant|client) comparisons", phrase):
        return "progress", "client_comparisons"
    if re.fullmatch(r"(?:(?:my|the|both) (?:assistants|clients) (?:disagreed|gave (?:me )?different answers)|"
                    r"(?:their|the) answers (?:differed|were different))", phrase):
        return "progress", "clarify_comparison"
    if re.fullmatch(r"how (?:reliable|accurate|useful) are (?:my |the )?(?:conflict|contradiction) warnings|"
                    r"review (?:my )?conflict warnings", phrase):
        return "progress", "conflict_reports"
    if compare := re.fullmatch(r"did (?:you|(?:my|the) assistant) save only what i approved(?:[?.!,:]* (.*))?", phrase):
        return "progress", "check_choices=" + (compare[1] or "")
    if re.fullmatch(r"did (?:my|the) last (?:approval|review) save correctly|"
                    r"(?:verify|check) (?:my|the) last (?:approval|review)", phrase):
        return "progress", "approval_check"
    if evaluation_request(phrase):
        return "progress", phrase
    difficulty = re.fullmatch(
        r"(?:which|what) (?:of )?(?:(?:my|our) )?(lessons|procedures) "
        r"(stopped working|(?:couldn['’]t|could not) (?:i|we) reuse)"
        r"(?: (?:in|on|for|about) (.+?))?(?: page ([1-9][0-9]{0,5}))?", phrase)
    if difficulty:
        kind = difficulty[1][:-1]
        mode = "changed" if difficulty[2] == "stopped working" else "all"
        return "progress", f"reuse_{kind}_{mode}_{difficulty[4] or 1}={difficulty[3] or ''}"
    checks = re.fullmatch(r"(?:which|what) (?:of )?(?:(?:my|our) )?decision (?:outcomes|ratings|results) "
                          r"(?:need (?:checking|review|a second look)|should (?:i|we) (?:check|revisit))"
                          r"(?: (?:about|for|on|in) (.+))?", phrase)
    if checks:
        return "progress", "rating_checks=" + (checks[1] or "")
    missing = re.fullmatch(
        r"(?:which|what) (?:of )?(?:(?:my|our|the) )?"
        r"(?:(decisions and trials|decisions|trials) (?:(?:still )?need (?:an? )?(?:outcomes?|results?|ratings?)|"
        r"are (?:still )?(due|open|unrated)(?: today)?)|(?:outcomes|results) are (?:still )?missing)"
        r"(?: (?:about|for|on|in) (.+?))?(?: page ([1-9][0-9]{0,5}))?", phrase)
    if missing:
        scope = {"decisions": "decision", "trials": "trial"}.get(missing[1], "all")
        return "progress", f"pending_{scope}_{missing[2] or 'all'}_{missing[4] or 1}={missing[3] or ''}"
    subject = r"(?:(?:my|our|the) )?(?:past )?decisions"
    retrospective = re.fullmatch(
        rf"(?:what did (?:i|we) learn from {subject}|how did {subject} (?:go|turn out|work out)|"
        rf"(?:which|what) (?:of )?{subject} (worked(?: out)?|succeeded|failed|didn['’]t work(?: out)?))"
        r"(?: (?:about|for|on|in) (.+))?", phrase)
    if retrospective:
        result, topic = retrospective.groups()
        mode = "outcomes" if not result else "wins" if result.startswith(("worked", "succeeded")) else "misses"
        return "progress", mode + "=" + (topic or "")
    if re.fullmatch(r"(?:how good are (?:my|our) (?:wrap[- ]?ups|session summaries)|"
                    r"are (?:my|our) wrap[- ]?ups (?:getting better|missing anything)|"
                    r"show (?:me )?my wrap[- ]?up feedback)", phrase):
        return "progress", "wrap_quality="
    resume_speed = re.fullmatch(
        r"(?:(?:am i|are we) (?:getting faster at (?:resuming(?: work)?|picking up where (?:i|we) left off|"
        r"getting back up to speed)|resuming(?: work)? faster)|how (?:long does it take me to resume|"
        r"quickly am i getting back up to speed)|does repeating myself slow me down|"
        r"does it take longer to resume when i have to repeat myself)(?: (?:on|in|for) (.+))?", phrase)
    if resume_speed:
        return "progress", "resume_speed=" + (resume_speed[1] or "")
    consistency = re.fullmatch(
        r"(?:how consistent are (?:my|our) research time savings|(?:am i|are we) (?:consistently saving research time|"
        r"saving research time consistently)|(?:does|did) one (?:item|day) skew (?:my|our) research time (?:estimate|savings))"
        r"(?: (?:on|in|for) (.+))?", phrase)
    if consistency:
        return "progress", "research=" + (consistency[1] or "")
    change = r"(?:did i save|have i saved|did i lose|have i lost)"
    research = re.fullmatch(rf"how much (?:research time {change}|time {change} (?:on research|researching))"
                            r"(?: (?:on|in|for) (.+))?", phrase)
    if research:
        return "progress", "research=" + (research[1] or "")

    followup = re.fullmatch(r"(?:which|what) (?:of )?(?:(?:my|our) )?(?:improvements|gains) "
                            r"(?:(?:still )?need (?:a )?(?:follow[- ]?up|recheck)|should (?:i|we) (?:recheck|revisit))"
                            r"(?: (?:in|on|with|at|for) (.+))?", phrase)
    if followup:
        return "progress", "followups=" + (followup[1] or "")
    period = r"this month|(?:over|during|in|for) (?:the )?(?:last|past) (?:year|[a-z0-9]+ months?)"
    duration = re.fullmatch(r"(?:(?:which|what) (?:of )?|(?:have|did|are) )(?:(?:my|our) )?(?:improvements|gains) "
                            r"(?:have )?(lasted|last|lasting|holding up|held up|slipped back|faded|didn't last|didn’t last)"
                            rf"(?: (?P<before>{period}))?(?: (?:in|on|with|at|for) (?P<topic>.+?))?"
                            rf"(?: (?P<after>{period}))?", phrase)
    if duration:
        span = duration["before"] or duration["after"]
        topic = duration["topic"] or ""
        if duration["before"] and duration["after"]:
            raise ValueError("Choose one review period")
        setbacks = duration[1] in ("slipped back", "faded", "didn't last", "didn’t last")
        if not span or span == "this month":
            if not setbacks:
                return "progress", ("current_gains=" if span else "sustained=") + topic
            months = 3
        else:
            months = 12 if span.endswith("year") else small_number(span.split()[-2])
        if months is None or not 3 <= months <= 12:
            raise ValueError("Choose a review period of three to twelve months")
        mode = "setbacks" if setbacks else "duration"
        return "progress", f"{mode}{months}=" + topic
    impact = re.fullmatch(r"(?:which|what|how many) (?:of )?(?:(?:my|our) )?(?:unresolved|pending|open|missing) "
                          r"(?:forecasts|predictions|(?:forecast )?(?:outcomes|results)) (?:could|would|can) "
                          r"(?:change|reverse|flip|break) (?:this|the|my|our) (?:forecast )?(?:picture|trend|comparison|result|tie)"
                          r"(?: (?:about|for|on|in) (.+))?", phrase)
    if impact:
        return "progress", "impact=" + (impact[1] or "")
    pending = re.fullmatch(r"(?:which|what) (?:of )?(?:(?:my|our) )?(?:forecasts|predictions) "
                           r"(?:(?:still )?need (?:an outcome|outcomes|review)|are (?:still )?(open|pending|due)(?: today)?)"
                           r"(?: (?:about|for|on|in) (.+))?", phrase)
    if pending:
        mode = "due_forecasts=" if pending[1] == "due" else "open_forecasts="
        return "progress", mode + (pending[2] or "")
    trend = re.fullmatch(r"(?:are (?:my|our) (?:forecasts|predictions) (?:getting (?:better|worse|more accurate)|improving)|"
                         r"(?:am i|are we) getting better at (?:forecasting|predicting))"
                         r"(?: (?:about|for|on|in) (.+))?", phrase)
    if trend:
        return "progress", "trend=" + (trend[1] or "")
    forecast = re.fullmatch(r"(?:how accurate (?:were|are|have) (?:my|our) (?:forecasts|predictions)(?: been)?|"
                            r"how (?:well )?calibrated (?:are|were) (?:my|our) (?:decisions|forecasts|predictions)|"
                            r"(?:am i|are we) (?:overconfident|underconfident)|"
                            r"(?:review|check) (?:my|our) forecasts)(?: (?:about|for|on|in) (.+))?", phrase)
    if forecast:
        return "progress", "forecasts=" + (forecast[1] or "")
    if match := re.fullmatch(r"(?:how )?(?:has|did) (?:the |our |my )?(.+?) procedure "
                             r"(?:(?:held|hold) up(?: since adoption)?|(?:performed|perform) since adoption)", phrase):
        return "progress", "adoption=" + match[1]
    if match := re.fullmatch(r"how did (?:the |our |my )?(?:(.+?) )?trials go", phrase):
        return "progress", "trials=" + (match[1] or "")
    focus = re.fullmatch(r"(?:where am i slipping|where am i improving|how am i doing|how am i improving|"
                         r"how have i improved|am i getting better|show(?: me)? my (full )?progress)"
                         r"(?: (?:in|on|with|at|for) (.+))?", phrase)
    if focus:
        topic = focus[2] if focus[2] and focus[2] != "this" else ""
        if phrase.startswith("where am i "):
            mode = "declines" if phrase.startswith("where am i slipping") else "improvements"
            return "progress", f"{mode}={topic}"
        if focus[1]:
            return "progress", "full_progress=" + topic
        return "progress", "topic=" + topic if topic else ""
    if re.fullmatch(r"review(?: me)? my progress|is my second brain helping(?: me)?", phrase):
        return "progress", ""
    # Try the complete observation before interpreting “about” as an item filter.
    page = re.search(r",? page ([1-9][0-9]{0,5})$", phrase)
    if page:
        phrase = phrase[:page.start()]
    rating = reflection_rating(phrase)
    focus = ""
    if not rating:
        for split in re.finditer(" about ", phrase):
            rating = reflection_rating(phrase[:split.start()])
            if rating:
                focus = phrase[split.end():]
                break
    if rating:
        if focus or page:
            rating = f"reflection_{page[1] if page else 1}={rating}:{focus}"
        return "progress", rating
    return None


def reflection_rating(phrase):
    duration = r"it took me (.+?) to (?:resume|get back up to speed)"
    repetition = r"(i (?:had to (?:repeat myself|explain that again)|(?:resumed|picked up) without repeating myself))"
    join = r"(?:,? (?:and|but) |[.,] )"
    if both := re.fullmatch(duration + join + repetition, phrase):
        estimate, experience = both.groups()
    elif both := re.fullmatch(repetition + join + duration, phrase):
        experience, estimate = both.groups()
    elif both := re.fullmatch(duration + r" without (?:repeating myself|having to repeat myself)", phrase):
        estimate, experience = both[1], "i resumed without repeating myself"
    else:
        experience = None
    if experience:
        minutes = duration_minutes(estimate)
        if minutes is None or minutes > 1440:
            return "clarify_time"
        name = "repeated" if experience.startswith("i had to") else "resumed"
        return f"{name}={minutes}"
    if extra := re.fullmatch(r"i spent (.+) extra (minutes?|hours?) on research", phrase):
        phrase = f"i spent extra {extra[1]} {extra[2]} on research"
    if phrase in ("i saved no research time", "that saved me no research time", "research took the same time"):
        return "research_saved=0"
    for rating, (_, _, _, pattern) in SELF_REPORTS.items():
        match = re.fullmatch(pattern, phrase)
        if match:
            if rating in TIME_RATINGS:
                value = duration_minutes(match[1])
                if value is None or value > 1440:
                    return "clarify_time"
                return f"{rating}={value}"
            return rating
    return None


def reflection_target(row, rating):
    return rating in SELF_REPORTS and (row["kind"] in SELF_REPORTS[rating][2]
                                      or rating in ("respected", "forgotten") and row.get("supersedes"))


# Keep identifiers, signed readings and dates intact. Punctuation between words
# is a boundary, except inside a compound identifier or a decimal.
REFLECTION_WORD = re.compile(r"[+−-]?\w+(?:[’'./-]\w+)*%?")
REFLECTION_FILLER = frozenset("a an the of in on at for and with".split())
ORDER_MATTERS = frozenset(
    "not no never without except only unless before after above below under over between from to "
    "less more than instead versus vs or exclude excluding".split()
)


def reflection_matches(items, rating, focus):
    """Rank exact phrases before suggestions. Only inspect eligible, visible items."""
    eligible = [r for r in reversed(items) if reflection_target(r, rating)]
    if not focus:
        return eligible, {}
    words = REFLECTION_WORD.findall(focus)
    terms = set(words) - REFLECTION_FILLER
    if not terms:
        return [], {}
    broaden = (len(terms) >= 2 and not terms & ORDER_MATTERS
               and not re.search(r"n['’]t\b|[<>=≤≥]", focus))
    exact, related, kinds = [], [], {}
    for row in eligible:
        fields = [" ".join(row.get(name, "").casefold().split()) for name in ("text", "topic", "constraints")]
        # Require whole tokens on both ends so station 1 never matches station 10 or 1.5.
        found = set()
        for field in fields:
            parts = list(REFLECTION_WORD.finditer(field))
            ends = {part.end() for part in parts}
            if any(field.startswith(focus, part.start()) and part.start() + len(focus) in ends for part in parts):
                exact.append(row)
                kinds[row["id"]] = "phrase"
                break
            found.update(part[0] for part in parts)
        else:
            if broaden and terms <= found:
                related.append(row)
                kinds[row["id"]] = "words"
    return exact + related, kinds


def reflection_details(row, kinds, *, short=False):
    details = {k: row[k] for k in ("id", "kind", "text", "topic", "constraints") if row.get(k)}
    if row["id"] in kinds:
        details["match"] = kinds[row["id"]]
    if short and len(details["text"]) > 160:
        details["text"] = details["text"][:160] + "…"
    return details


def reflection_lines(details):
    lines = [f"{details['kind'].capitalize()} — {details['text']}"]
    if details.get("topic"):
        lines.append("Topic — " + details["topic"])
    if details.get("constraints"):
        lines.append("Conditions — " + details["constraints"])
    if details.get("match") == "words":
        lines.append("Matched separate words. Check the meaning and conditions before choosing.")
    return lines


def reflection_preview(items, rating, key):
    page, focus = 1, ""
    if selection := re.fullmatch(r"reflection_([1-9][0-9]{0,5})=([^:]+):(.*)", rating):
        page, rating, focus = int(selection[1]), selection[2], selection[3]
        focus = " ".join(focus.casefold().split())
    if rating == "clarify_time":
        question = "What single estimate should I use, in minutes?"
        return dict(preview=True, saved=False, prompt=question, progress_text=question)
    minutes = None
    name, separator, amount = rating.partition("=")
    if name in (*TIME_RATINGS, *RESUME_RATINGS) and separator:
        minutes = int(amount)
        rating = name
    if (rating in TIME_RATINGS and minutes is None) or (minutes is not None and not 0 <= minutes <= 1440):
        raise ValueError("Provide an estimate from zero to 1440 minutes")
    if rating not in SELF_REPORTS:
        raise ValueError("Choose a supported reflection")
    preview = dict(preview=True, saved=False, rating=rating, metric=SELF_REPORTS[rating][0])
    if minutes is not None:
        preview["minutes"] = minutes
    matches, kinds = reflection_matches(items, rating, focus)
    start = (page - 1) * 5
    visible = matches[start:start + 5]
    # Existing callers may already have a selected ID independent of any page.
    eligible = visible if selection else matches
    row = next((r for r in eligible if r["id"] == key), None)
    preview.update(page=page, total=len(matches))
    if preview["metric"] == RESEARCH_TIME:
        change = research_estimate(-minutes if rating == "research_cost" else minutes)
        preview["progress_text"] = f"Research estimate — {change}. Nothing saved."
    if rating in ("recurred", "avoided"):
        effect = ("This can flag the item in briefings and related work for 30 days. "
                  "It also appears in a review of recurring mistakes until cleared."
                  if rating == "recurred" else "This clears the recurring mistake warning for readers of this report.")
        preview["progress_text"] = f"Nothing saved. {effect}"
    if preview["metric"] == CONFLICT_WARNING:
        observation = {"conflict_helped": "You found a conflict warning helpful.",
                       "conflict_false_alarm": "You reported a conflict warning as a false alarm.",
                       "conflict_missed": "You reported a missed contradiction."}[rating]
        preview["progress_text"] = observation + " This leaves the evidence and future warnings unchanged. Nothing saved."
    if preview["metric"] == CLIENT_COMPARISON:
        observation = {
            "clients_matched": "You reported matching answers.",
            "clients_scoped": "You attributed the difference to permissions.",
            "clients_differed": "You reported an unexplained difference.",
        }[rating]
        preview["progress_text"] = (observation + " Confirm you compared the same request at this checkpoint. "
                                    "Only the category is recorded with the checkpoint, date and readers. Nothing saved.")
    if "progress_text" not in preview:
        outcome = {
            "wrap_complete": "The wrap-up covered everything important.",
            "wrap_missed": "The wrap-up missed something important.",
            "wrap_focused": "The wrap-up included only what mattered.",
            "wrap_extra": "The wrap-up included unnecessary details.",
            "resumed": "You resumed without repeating yourself.",
            "repeated": "You had to repeat yourself.",
            "reused": "You reused this guidance. This clears the reuse warning for readers of this report.",
            "not_reusable": "You could not reuse this guidance. Related work may show a warning for 30 days.",
            "respected": "The assistant remembered your correction.",
            "forgotten": "The assistant forgot your correction.",
            "minutes": f"It took you {minutes} {'minute' if minutes == 1 else 'minutes'} to resume.",
        }[rating]
        if rating in RESUME_RATINGS and minutes is not None:
            outcome += f" It took you {minutes} {'minute' if minutes == 1 else 'minutes'} to resume."
            preview["reported_together"] = True
        if rating == "repeated":
            outcome += (" For 30 days, readers may see a related passage when resuming from this checkpoint "
                        "without a specific focus.")
        elif rating == "resumed":
            outcome += " This clears extra context suggestions for this checkpoint for readers of this report."
        preview["progress_text"] = f"{outcome} Nothing saved."
    if not row:
        choices = [reflection_details(r, kinds, short=True) for r in visible]
        question = ("Which active item does this refer to? Confirm it before saving." if choices
                    else "No matching active item is visible on this page. Nothing can be recorded yet.")
        lines = [preview["progress_text"], question]
        for item in choices:
            lines.extend(reflection_lines(item))
        if len(matches) > start + 5:
            lines.append(f"Repeat the observation with “page {page + 1}” or add “about” and words from the item.")
        preview["progress_text"] = "\n".join(lines)
        return dict(**preview, candidates=choices, prompt=question)
    target = reflection_details(row, kinds)
    preview["progress_text"] += "\n" + "\n".join(reflection_lines(target))
    detail = "estimate" if minutes is not None else "outcome"
    if preview.get("reported_together"):
        detail = "outcome, estimate"
    preview["progress_text"] += f"\nConfirm the item, {detail} and readers before saving."
    return dict(**preview, target=target)


def research_estimate(value):
    if value == 0:
        return "no time difference"
    unit = "minute" if abs(value) == 1 else "minutes"
    return f"{abs(value):g} extra {unit}" if value < 0 else f"{value:g} {unit} saved"


def research_sensitivity(ordered, column):
    """Compare the median with equal group weights and after dropping each group in turn."""
    groups = defaultdict(list)
    for index, row in enumerate(ordered):
        groups[row[column]].append(index)
    centers = [median(ordered[i][2] for i in positions) for positions in groups.values()]
    result = dict(groups=len(groups), largest=max(map(len, groups.values()), default=0),
                  balanced_median=median(centers) if centers else None, without_one=None)
    if len(groups) < 2:
        return result
    removed = []
    for positions in groups.values():
        # For each excluded observation count the retained values before it. A binary
        # search then maps either middle rank back to the original sorted array.
        offsets = [position - j for j, position in enumerate(positions)]
        size = len(ordered) - len(positions)
        left, right = (size - 1) // 2, size // 2
        a = ordered[left + bisect_right(offsets, left)][2]
        b = ordered[right + bisect_right(offsets, right)][2]
        removed.append((a + b) / 2)
    result["without_one"] = dict(low=min(removed), high=max(removed), saved=sum(v > 0 for v in removed),
                                 extra=sum(v < 0 for v in removed), unchanged=removed.count(0))
    return result


def research_consistency_text(sensitivity, overall, total):
    lines = []
    for key, label in (("items", "item"), ("days", "UTC day")):
        group = sensitivity[key]
        n = group["groups"]
        if n == 1:
            lines.append(f"Reports cover only one {label}. Consistency across {label}s is unknown.")
            continue
        balanced = group["balanced_median"]
        line = f"Across {n} {label}s, the typical estimate with equal weight per {label} is {research_estimate(balanced)}."
        if group["largest"] > 1:
            line += f" One {label} accounts for {group['largest']} of {total} reports."
        if overall * balanced < 0:
            line += f" Giving each {label} equal weight reverses the direction."
        elif (overall == 0) != (balanced == 0):
            line += f" Giving each {label} equal weight changes whether the estimate shows a difference."
        bounds = group["without_one"]
        if overall * bounds["low"] < 0 or overall * bounds["high"] < 0:
            line += f" The direction can reverse without one {label}."
        if bounds["low"] != bounds["high"]:
            line += (f" Leaving out one {label} at a time gives medians from {research_estimate(bounds['low'])} "
                     f"to {research_estimate(bounds['high'])}.")
        else:
            line += f" Leaving out any one {label} gives {research_estimate(bounds['low'])}."
        lines.append(line)
    return lines


def research_report(rows):
    values = [value for _, _, value, _ in rows]
    counts = dict(total=len(values), saved=sum(v > 0 for v in values), extra=sum(v < 0 for v in values),
                  unchanged=values.count(0))
    stats = dict(source="voluntary estimates", report_counts=counts, median_minutes_saved=median(values) if values else None,
                 measured_total_minutes_saved=None)
    ordered = sorted(rows, key=lambda row: row[2])
    sensitivity = dict(items=research_sensitivity(ordered, 1), days=research_sensitivity(ordered, 0))
    lines = ["No visible research time estimates. Missing reports are unknown."]
    pattern = "unknown"
    if values:
        if len(values) == 1:
            summary = "One report cannot establish a pattern."
        elif counts["saved"] == len(values):
            pattern, summary = "saved", "Every visible report estimates time saved."
        elif counts["extra"] == len(values):
            pattern, summary = "extra", "Every visible report estimates extra time spent."
        elif counts["unchanged"] == len(values):
            pattern, summary = "unchanged", "All visible reports estimate no time difference."
        else:
            pattern, summary = "mixed", "The visible estimates are mixed."
        lines = [summary, f"Median estimated change — {research_estimate(stats['median_minutes_saved'])}.",
                 f"Reports — {len(values)}. Time saved — {counts['saved']}. "
                 f"Extra time — {counts['extra']}. No difference — {counts['unchanged']}."]
        lines.extend(research_consistency_text(sensitivity, stats["median_minutes_saved"], len(values)))
    months = defaultdict(list)
    for day, _, value, _ in rows:
        months[day[:7]].append(value)
    history = {m: dict(reports=len(months[m]), median_minutes_saved=median(months[m])) for m in sorted(months)}
    for month in list(history)[-6:]:
        row = history[month]
        lines.append(f"{month} — {research_estimate(row['median_minutes_saved'])} (n={row['reports']}).")
    if len(history) > 6:
        lines.append("Showing the latest six observed months. The overall median covers all visible estimates.")
    lines.append("These are voluntary estimates. Total time saved is unknown. The last visible estimate per item per UTC day counts. "
                 "Tasks can overlap, so the estimates are not added together.")
    return dict(saved=False, research_time=stats, reported_pattern=pattern, sensitivity=sensitivity,
                months=history, progress_text="\n".join(lines))


def summarize_progress(samples):
    """Keep denominators visible. Decisions can have outcomes without probability forecasts."""
    report = {"observed": {}, "self_reports": {}}
    for metric, rows in samples.items():
        if metric in TIME_METRICS:
            report["self_reports"][metric] = dict(total=len(rows), median=median(row[2] for row in rows))
            continue
        passed = sum(success for _, _, success, _ in rows)
        score = dict(passed=passed, total=len(rows), ratio=round(passed / len(rows), 4))
        if metric == "decisions":
            errors = [(forecast - int(success)) ** 2 for _, _, success, forecast in rows if forecast is not None]
            score.update(predictions=len(errors), brier_score=round(sum(errors) / len(errors), 4) if errors else None)
        category = "observed" if metric in ("decisions", "recall", "linked_trials") else "self_reports"
        report[category][metric] = score
    return report


def paired_changes(samples):
    """Compare each repeated item's earliest and latest observed months, once per item."""
    changes = {}
    for metric, rows in samples.items():
        by_item = defaultdict(lambda: defaultdict(list))
        for day, key, success, _ in rows:
            by_item[key][day[:7]].append(success)
        improved = declined = same = 0
        for history in by_item.values():
            if len(history) < 2:
                continue
            first, last = history[min(history)], history[max(history)]
            delta = (median(last) - median(first) if metric in TIME_METRICS
                     else sum(last) * len(first) - sum(first) * len(last))
            if metric == "resume_minutes":
                delta = -delta
            improved += delta > 0
            declined += delta < 0
            same += delta == 0
        if improved + declined + same:
            changes[metric] = dict(paired=improved + declined + same, improved=improved,
                                   declined=declined, unchanged=same)
    return changes


REVIEW_PROMPTS = {
    "wrap_coverage": "What should the next wrap-up include that this one missed?",
    "wrap_relevance": "What should the next wrap-up leave out?",
    RESEARCH_TIME: "What took extra time to find or verify?",
    "recall": "Which concept can you explain from memory before checking the source?",
    "resume_minutes": "What did you need to look up again before resuming?",
    "resume_without_repetition": "What detail should the next handoff preserve?",
    "lesson_reuse": "Which constraint made a previous lesson harder to apply?",
    "mistake_avoided": "What cue could help you catch the recurring mistake earlier?",
    "correction_retained": "Which correction should we verify before the next session?",
}


def monthly_items(rows):
    history = defaultdict(lambda: defaultdict(list))
    for day, key, value, _ in rows:
        history[day[:7]][key].append(value)
    return history


def gain_window(latest, months=3):
    year, month = map(int, latest.split("-"))
    window = []
    for offset in reversed(range(months)):
        y, m = divmod(year * 12 + month - 1 - offset, 12)
        window.append(f"{y:04d}-{m + 1:02d}")
    return window


def gain_status(metric, history, window):
    first, middle, *later = (history[m] for m in window)
    score = median if metric in TIME_METRICS else mean
    sign = -1 if metric == "resume_minutes" else 1
    for key in set().union(first, middle, *later):
        if key not in first or key not in middle:
            yield key, "incomplete"
        elif sign * (score(middle[key]) - score(first[key])) <= 0:
            yield key, "no_gain"
        elif any(key in month and sign * (score(month[key]) - score(first[key])) <= 0 for month in later):
            yield key, "lost"
        elif any(key not in month for month in later):
            yield key, "missing_followup"
        else:
            yield key, "held"


def prerequisite_met(card, cards, today):
    prerequisite = card.get("prerequisite")
    return not prerequisite or any(a["success"] and a.get("date", "") <= str(today)
                                   for a in cards.get(prerequisite, {}).get("attempts", []))


def practice_ready(card, cards, today):
    return card.get("due", card.get("created", "")) <= str(today) and prerequisite_met(card, cards, today)


def gain_followups(samples, visible, cards, today):
    """Ask for fresh observations, never fill a gap retroactively."""
    prompts = {
        RESEARCH_TIME: "Did your research take less, more or the same time this time? Estimate the difference.",
        "wrap_coverage": "Did this wrap-up capture everything important?",
        "wrap_relevance": "Did this wrap-up include anything unnecessary?",
        "resume_minutes": "How long did it take to resume this time?",
        "resume_without_repetition": "Did you need to repeat yourself when you resumed?",
        "lesson_reuse": "Could you apply this again on another task?",
        "mistake_avoided": "Did this help you avoid the mistake or did it happen again?",
        "correction_retained": "Did the assistant remember this correction?",
    }
    window = gain_window(str(today)[:7])
    pending, not_ready = [], 0
    for metric in sorted(samples.keys() & REVIEW_PROMPTS.keys()):
        history = monthly_items(row for row in samples[metric] if row[0] <= str(today))
        for key, status in gain_status(metric, history, window):
            if status != "missing_followup":
                continue
            item = visible[key]
            if metric == "recall" and not practice_ready(item, cards, today):
                not_ready += 1
                continue
            prompt = item["text"] if metric == "recall" else item["text"] + "\n" + prompts[metric]
            pending.append(dict(id=key, metric=metric, prompt=prompt))
    pending.sort(key=lambda r: (r["metric"], r["prompt"], r["id"]))
    lines = [f"These items improved from {window[0]} to {window[1]} and have no visible follow-up in {window[2]}."
             if pending else f"No visible gains are ready to recheck in {window[2]}."]
    lines.extend(row["prompt"] for row in pending[:5])
    if not_ready:
        lines.append(f"Cards waiting for their due date or a prerequisite — {not_ready}.")
    if len(pending) > 5:
        lines.append(f"{len(pending) - 5} more to review. Ask about a specific topic to narrow the list.")
    lines.append("Missing observations leave the outcome unknown. Only report what you actually tried.")
    return dict(saved=False, window=window, followups=pending[:5], not_ready=not_ready,
                remaining=max(0, len(pending) - 5), progress_text="\n".join(lines))


def gain_detail(metric, key, item, status, history, window):
    score = median if metric in TIME_METRICS else mean
    baseline = score(history[window[0]][key])
    sign = -1 if metric == "resume_minutes" else 1
    observations = []
    for month in window:
        values = history[month].get(key, [])
        observations.append(dict(month=month, count=len(values),
                                 value=progress_value(metric, values) if values else "unknown",
                                 above_baseline=sign * (score(values) - baseline) > 0 if values else None))
    return dict(id=key, metric=metric, item=item["text"], status=status, observations=observations,
                recovered=status == "lost" and observations[-1]["above_baseline"] is True)


def sustained_progress(samples, today=None, *, months=3, visible=None, setbacks=False):
    """Use a common calendar window so an absent follow-up never becomes a success."""
    histories = {metric: monthly_items(rows) for metric, rows in samples.items() if metric in REVIEW_PROMPTS}
    latest = str(today)[:7] if today else max((month for history in histories.values() for month in history), default=None)
    basis = ("Only visible observations count. Small samples and changes in access can affect the result. "
             "These observations cannot establish what caused a change.")
    window = gain_window(latest, months) if latest else []
    details = []
    if not any(month in history for history in histories.values() for month in window):
        return dict(saved=False, sustained={}, retention_bounds={}, window=window, basis=basis, gain_details=[],
                    progress_text="Whether gains lasted is unknown. I found no visible recall attempts or reflections in this period.")
    lines = [f"The baseline is {window[0]}. I counted gains in {window[1]} that stayed above baseline in "
             f"{window[2]} for the same item. For time to resume, fewer minutes is better."]
    if visible is not None:
        lines = [f"Through {today} UTC, I checked gains from {window[0]} to {window[1]} against the "
                 f"{window[0]} baseline every month from {window[2]} through {window[-1]}. "
                 "I count any return to baseline or worse as a setback, even if the item recovered later. "
                 "I compare monthly rates and median minutes. Less time to resume is better."]
    results, bounds = {}, {}
    for metric, history in sorted(histories.items()):
        if not any(history[m] for m in window):
            continue
        counts = dict(held=0, lost=0, missing_followup=0, no_gain=0, incomplete=0)
        for key, status in gain_status(metric, history, window):
            counts[status] += 1
            if visible is not None and (status == "lost" or not setbacks and status in ("held", "missing_followup")):
                details.append((status, metric, key))
        checked = counts["held"] + counts["lost"]
        missing, held = counts["missing_followup"], counts["held"]
        if checked or missing:
            bounds[metric] = dict(minimum=held, maximum=held + missing, total=checked + missing)
        results[metric] = dict(**counts, checked=checked, can_evaluate_retention=checked > 0)
        label = "Recorded recall" if metric == "recall" else "Self-reported " + metric.replace("_", " ")
        outcome = (f"among gains we could check, {counts['held']} of {checked} still beat baseline"
                   if checked else "whether gains lasted is unknown")
        detail = [f"{label} — {outcome}."]
        if visible is not None and checked:
            detail[0] = f"{label} — {held} of {checked} checked gains beat baseline every month."
        if visible is not None and counts["lost"]:
            detail.append(f"Gains that slipped back — {counts['lost']}.")
        if counts["missing_followup"]:
            detail.append(f"Gains without follow-up — {counts['missing_followup']}.")
            detail.append(f"Depending on those missing results, between {held} and {held + missing} "
                          f"of {checked + missing} initial gains could have lasted.")
        if counts["no_gain"]:
            detail.append(f"Items without an initial gain — {counts['no_gain']}.")
        if counts["incomplete"]:
            detail.append(f"Items missing a baseline or second month — {counts['incomplete']}.")
        lines.append(" ".join(detail))
    details.sort(key=lambda r: (r[0] != "lost", r[1], visible[r[2]]["text"], r[2]))
    shown = [gain_detail(metric, key, visible[key], status, histories[metric], window)
             for status, metric, key in details[:5]]
    if setbacks and not shown:
        lines.append("No observed setbacks among initial gains. Missing results remain unknown.")
    for row in shown:
        status = {"lost": "slipped back", "held": "held", "missing_followup": "unknown"}[row["status"]]
        if row["recovered"]:
            status += " and recovered by the last month"
        lines.append(f'{row["metric"].replace("_", " ")} — {status} — {row["item"]}')
        lines.append(" · ".join(f'{m["month"]} {m["value"]}' for m in row["observations"]))
    if shown and shown[0]["status"] == "lost":
        lines.append(REVIEW_PROMPTS[shown[0]["metric"]])
    if len(details) > 5:
        lines.append(f"{len(details) - 5} more items. Ask about a specific topic to narrow the review.")
    return dict(saved=False, sustained=results, retention_bounds=bounds, window=window, basis=basis,
                gain_details=shown, remaining=max(0, len(details) - 5),
                progress_text="\n".join([*lines, basis]))


def recent_periods(rows):
    history = monthly_items(rows)
    if len(history) < 2:
        return None
    start, end = sorted(history)[-2:]
    return start, end, history[start], history[end]


def declined_cards(first, last):
    return {key for key in first.keys() & last.keys()
            if sum(first[key]) * len(last[key]) > sum(last[key]) * len(first[key])}


PROGRESS_CAUTION = "These observations cannot establish what caused a change."
PROGRESS_LABELS = {
    "recall": "Graded recall",
    "decisions": "Reported decision successes",
    "linked_trials": "Reported procedure trial successes",
    "wrap_coverage": "Wrap-ups you said covered everything important",
    "wrap_relevance": "Wrap-ups you said included only what mattered",
    "resume_minutes": "Self-reported median time to resume",
    RESEARCH_TIME: "Self-reported median research time saved",
    "resume_without_repetition": "Self-reported restarts without repetition",
    "correction_retained": "Self-reported corrections remembered",
    "lesson_reuse": "Self-reported lesson reuse",
    "mistake_avoided": "Self-reported mistakes avoided",
}


def progress_value(metric, values):
    if metric in TIME_METRICS:
        return f"{median(values):g} min (n={len(values)})"
    return f"{sum(values)} of {len(values)} ({mean(values):.1%})"


def recent_comparison(metric, rows, ready=None):
    """Hold the two observation months fixed. Give each overlapping item equal weight."""
    periods = recent_periods(rows)
    if periods is None:
        return None
    start, end, first, last = periods
    common = first.keys() & last.keys()
    duration = metric in TIME_METRICS
    aggregate = median if duration else mean

    def direction(before, after):
        if before == after:
            return "unchanged"
        better = after < before if metric == "resume_minutes" else after > before
        return "improved" if better else "declined"

    def display(value):
        return f"{value:g} min" if duration else f"{value:.1%}"

    prior, latest = ([v for batch in period.values() for v in batch] for period in (first, last))
    overall = direction(aggregate(prior), aggregate(latest))
    summary = (f"{PROGRESS_LABELS[metric]} — overall {overall_phrase(overall)} from "
               f"{progress_value(metric, prior)} in {start} to {progress_value(metric, latest)} in {end}. ")
    result = dict(from_month=start, to_month=end, observations=[len(prior), len(latest)],
                  paired=len(common), earlier_only=len(first) - len(common),
                  later_only=len(last) - len(common), overall=overall, matched="unknown", mix_warning=False)
    if metric == "recall" and ready is not None:
        result["ready_for_practice"] = len(ready & declined_cards(first, last))
    if common:
        before = [aggregate(first[key]) for key in common]
        after = [aggregate(last[key]) for key in common]
        changes = [direction(a, b) for a, b in zip(before, after)]
        initial, final = aggregate(before), aggregate(after)
        matched = direction(initial, final)
        summary += (f"On {len(common)} repeated {'item' if len(common) == 1 else 'items'}, "
                    f"the score {overall_phrase(matched)} ({display(initial)} to {display(final)}).")
        if overall != matched:
            summary += " The mix of items or attempts may explain the difference."
        if len(changes) > 1:
            summary += (f" Of those items, {changes.count('improved')} improved, {changes.count('declined')} "
                        f"declined and {changes.count('unchanged')} stayed the same.")
        result.update(before=round(initial, 4), after=round(final, 4), matched=matched, mix_warning=overall != matched,
                      improved=changes.count("improved"), declined=changes.count("declined"),
                      unchanged=changes.count("unchanged"))
    else:
        summary += "No items were observed in both months. Change on repeated items is unknown."
    result["summary"] = summary + " " + PROGRESS_CAUTION
    return result


def repetition_differences(groups):
    common = groups[True].keys() & groups[False].keys()
    return [median(groups[False][key]) - median(groups[True][key]) for key in common]


def repetition_effect(delta):
    return f"{abs(delta):g} min {'longer' if delta > 0 else 'shorter'}" if delta else "no difference"


def resume_speed_report(samples, today, paired_events):
    """Compare visible estimates only. One checkpoint-day is not necessarily a single session."""
    times = [row for row in samples["resume_minutes"] if row[0] <= str(today)]
    flags = {(day, key): clean for day, key, clean, _ in samples["resume_without_repetition"]}
    groups = {True: defaultdict(list), False: defaultdict(list)}
    combined = {True: defaultdict(list), False: defaultdict(list)}
    for day, key, minutes, _ in times:
        if (day, key) in flags:
            groups[flags[day, key]][key].append(minutes)
            if (day, key) in paired_events:
                combined[flags[day, key]][key].append(minutes)

    trend = recent_comparison("resume_minutes", times)
    report = dict(reports=len(times), paired_days=0, reported_together=0, trend=trend)
    if trend:
        lines = [trend["summary"].removesuffix(" " + PROGRESS_CAUTION)]
    elif times:
        lines = [f"Self-reported time to resume in {times[0][0][:7]} — "
                 f"{progress_value('resume_minutes', [r[2] for r in times])}. "
                 "Only one month is visible. Change over time is unknown."]
    else:
        lines = ["Time to resume is unknown. You can say “It took me five minutes to resume” after a handoff."]

    if times:
        together = sum((day, key) in paired_events for day, key, _, _ in times)
        report["reported_together"] = together
        lines.append(f"From {min(t[0] for t in times)} through {max(t[0] for t in times)}, "
                     "reports are paired by checkpoint and UTC day.")
    for clean, name, label in ((False, "with_repetition", "With repetition"), (True, "without_repetition", "Without repetition")):
        values = [v for batch in groups[clean].values() for v in batch]
        report[name] = dict(total=len(values), median=median(values) if values else None)
        report["paired_days"] += len(values)
        if values:
            lines.append(f"{label} — {progress_value('resume_minutes', values)}.")
    if report["paired_days"]:
        lines.append(f"Reported together — {report['reported_together']} of {report['paired_days']} pairs.")
        if report["reported_together"] < report["paired_days"]:
            lines.append("Separate same-day reports may describe different sessions.")
    differences = repetition_differences(groups)
    report.update(paired_checkpoints=len(differences), median_extra_minutes=median(differences) if differences else None)
    if differences:
        delta = report["median_extra_minutes"]
        effect = repetition_effect(delta)
        pooled = report["with_repetition"]["median"] - report["without_repetition"]["median"]
        report.update(longer=sum(d > 0 for d in differences), shorter=sum(d < 0 for d in differences),
                      unchanged=differences.count(0), mix_warning=(delta * pooled < 0 or (delta == 0) != (pooled == 0)))
        lines.append(f"Checkpoints with both experiences — {len(differences)}. Comparing each checkpoint’s medians, "
                     f"the typical difference with repetition was {effect}.")
        if len(differences) > 1:
            lines.append(f"Longer on {report['longer']}, shorter on {report['shorter']}, unchanged on {report['unchanged']}.")
        if report["mix_warning"]:
            lines.append("Giving each paired checkpoint equal weight changes the conclusion. "
                         "The mix of tasks or repeated reports may explain the difference.")
        if 0 < report["reported_together"] < report["paired_days"]:
            linked = repetition_differences(combined)
            strict = median(linked) if linked else None
            report["combined_only"] = dict(checkpoints=len(linked), median_extra_minutes=strict)
            if strict is None:
                lines.append("No checkpoint has both experiences when using only reports given together.")
            else:
                lines.append(f"Using only reports given together, the difference with repetition was "
                             f"{repetition_effect(strict)} (checkpoints compared — {len(linked)}).")
                if strict * delta < 0:
                    lines.append("The direction reverses when separate reports are excluded.")
    elif groups[True] and groups[False]:
        lines.append("These reports cover different checkpoints. The difference on the same checkpoint is unknown.")
    elif times:
        lines.append("The difference with and without repetition is unknown. Both kinds of reports are needed.")
    if len(times) > report["paired_days"]:
        missing = len(times) - report["paired_days"]
        label = "estimate was" if missing == 1 else "estimates were"
        lines.append(f"{missing} unpaired time {label} excluded from the repetition comparison.")
    if times:
        lines.append("The comparison cannot establish cause. What detail would help you resume without repeating yourself?")
    return dict(saved=False, resume_speed=report, progress_text="\n".join(lines))


def overall_phrase(change):
    return "was unchanged" if change == "unchanged" else change


def progress_brief(samples, recent, rating):
    """Lead with misleading averages and declines. Do not include record text or identifiers."""
    mode, _, topic = rating.partition("=")
    focus = {"declines": "declined", "improvements": "improved"}.get(mode)

    def priority(metric):
        change = recent.get(metric, {})
        if focus:
            return (not change.get(focus), change.get("overall") != focus, not change.get("mix_warning"), not change, metric)
        decline = change.get("declined") or change.get("overall") == "declined"
        return (not change.get("mix_warning"), not decline, not change, metric)

    ordered = sorted(samples, key=priority)
    shown = ordered if mode == "full_progress" else ordered[:3]
    remaining = len(ordered) - len(shown)
    lines = []
    for metric in shown:
        if metric in recent:
            lines.append(recent[metric]["summary"].removesuffix(" " + PROGRESS_CAUTION))
        else:
            rows = samples[metric]
            score = progress_value(metric, [row[2] for row in rows])
            lines.append(f"{PROGRESS_LABELS[metric]} — {score} in {rows[0][0][:7]}. Only one month is visible.")
    if not shown:
        lines.append("No visible observations yet. Progress is unknown. A graded recall attempt or a voluntary reflection can start a baseline.")
    else:
        scope = f" in {topic}" if topic else ""
        if remaining:
            lines.append(f"Other measures available — {remaining}. Ask “Show my full progress{scope}” for all measures.")
        if "resume_minutes" in shown:
            lines.append("For time to resume, fewer minutes is better.")
        if RESEARCH_TIME in shown:
            lines.append("Negative research savings mean extra time spent. Repeated reports can skew the median.")
        lines.append("Small samples, missing reports and access changes can affect results. " + PROGRESS_CAUTION)
        for metric in shown:
            if recent.get(metric, {}).get("declined") and metric in REVIEW_PROMPTS:
                if metric == "recall":
                    if not recent[metric]["ready_for_practice"]:
                        lines.append("No declining card is ready for practice yet.")
                        continue
                    lines.append(f"Want to practice? Ask “Quiz me on what I’m forgetting{scope}.”")
                else:
                    lines.append(REVIEW_PROMPTS[metric])
                break
    return dict(shown_metrics=shown, remaining_metrics=remaining, progress_text="\n".join(lines))


def recall_samples(cards):
    return [(a["date"], card["id"], a["success"], None)
            for card in cards if card["kind"] == "card" for a in card.get("attempts", []) if a.get("date")]


def trial_observation(row):
    result = row.get("result")
    if row["state"] == "active":
        result = "open"
    elif result not in ("pass", "fail"):
        result = "unrated"
    entry = dict(id=row["id"], topic=row.get("topic", ""), task=row["text"],
                 expected=row.get("expected", ""), constraints=row.get("constraints", ""),
                 observed=row.get("outcome", ""), result=result, closed=row.get("closed", ""))
    if warning := rating_warning(row):
        entry["rating_warning"] = warning
    return entry


def adoption_history(audit, project, items, records, topic, client):
    """Compare plans for the exact tested draft during each visible approval window."""
    visible = {r["id"] for r in items}
    scoped = [r for r in records if " ".join(r.get("topic", "").casefold().split()) == topic]
    trials = {r["id"]: r for r in scoped if r["kind"] == "experience" and r.get("tests_draft")
              and r["state"] in ("completed", "active")}
    procedures = {r["id"]: r for r in scoped if r["kind"] == "procedure" and r.get("draft_id")
                  and (r["id"] in visible or (not client and r.get("withdrawn_trial")))}
    first, approved, stopped, closed = {}, {}, {}, {}
    for index, event in enumerate(audit):
        if event.get("project") != project:
            continue
        action = event.get("action")
        for key in event.get("ids", []):
            if key not in procedures and key not in trials:
                continue
            if key in trials and key in first and action in ("wrap", "complete", "correct-outcome"):
                closed[key] = index
            first.setdefault(key, (index, action))
            if key in procedures:
                if action == "approve" or (action == "wrap" and first[key][0] == index):
                    approved[key] = (index, event.get("at", "")[:10])
                if action == "dismiss":
                    stopped[key] = index
        for key in event.get("withdrawn", []):
            stopped[key] = index

    plans = defaultdict(list)
    for key, trial in trials.items():
        planned, action = first.get(key, (-1, None))
        if action not in ("wrap", "propose") or (trial["state"] == "completed" and key not in closed):
            continue
        plans[trial["tests_draft"]].append((planned, trial))

    versions = []
    for key, (start, day) in sorted(approved.items(), key=lambda pair: pair[1][0], reverse=True):
        procedure = procedures[key]
        baseline = trials.get(procedure.get("trial_id"))
        if not baseline or baseline["tests_draft"] != procedure["draft_id"] or baseline.get("result") != "pass":
            continue
        end = stopped.get(key, len(audit))
        if key in visible:
            end = len(audit)
            status = "approved"
        elif end == len(audit) or end <= start:
            continue
        else:
            status = "superseded" if procedure["state"] == "superseded" else "withdrawn"
        later = []
        totals = dict.fromkeys(("pass", "fail", "open", "unrated"), 0)
        for planned, trial in plans[procedure["draft_id"]]:
            if trial["id"] == baseline["id"] or not start < planned < end:
                continue
            observation = trial_observation(trial)
            observation["planned_on"] = trial.get("created", "")
            if closed.get(trial["id"], -1) > end:
                observation["reported_after_withdrawal"] = True
            totals[observation["result"]] += 1
            later.append((planned, observation))
        later.sort(key=lambda pair: (pair[1]["result"] == "fail", pair[0]), reverse=True)
        versions.append(dict(approved_on=day, status=status, baseline=trial_observation(baseline), totals=totals,
                             followups=[row for _, row in later[:10]], omitted=max(0, len(later) - 10)))
    return dict(versions=versions[:5], omitted=max(0, len(versions) - 5),
                progress_text=adoption_text(topic, versions))


def adoption_text(topic, versions):
    lines = [f"Follow-up on the {topic} procedure"]
    if not versions:
        lines.append("No visible approval with a supporting trial and recorded approval order.")
    else:
        lines.append("Only visible trials planned for the same draft while approved count. "
                     "The approval trial is separate. Missing history is excluded.")
    for version in versions[:5]:
        totals = version["totals"]
        lines.append(f'Approved {version["approved_on"] or "on an unknown date"} · {version["status"]}')
        lines.append(f'Later plans — {totals["pass"]} passed, {totals["fail"]} failed, '
                     f'{totals["open"]} open, {totals["unrated"]} unrated.')
        for row in [version["baseline"], *version["followups"]]:
            label = "Approval trial" if row is version["baseline"] else row["result"].capitalize()
            if row.get("planned_on"):
                label += " · planned " + row["planned_on"]
            lines.append(f'{label} — {row["task"]}')
            if row["constraints"]:
                lines.append("Limit — " + row["constraints"])
            if row["expected"]:
                lines.append("Success criterion — " + row["expected"])
            if row["observed"]:
                lines.append(f'Reported {row["closed"]} — {row["observed"]}')
                if row.get("rating_warning"):
                    lines.append(row["rating_warning"])
                if row.get("reported_after_withdrawal"):
                    lines.append("This result was reported after withdrawal.")
        if version["omitted"]:
            lines.append(f'{version["omitted"]} more plans included in totals only. Failures are shown first.')
        if not version["followups"]:
            lines.append("No later plans are visible. Performance after approval is unknown.")
        elif totals["fail"]:
            lines.append("Which conditions changed in the failed trials? Review the exceptions before reuse.")
        elif totals["open"] or totals["unrated"]:
            lines.append("What happened in the open or unrated trials? Missing results are unknown.")
        else:
            lines.append("Which settings remain untested? Reported successes alone cannot establish transfer.")
    omitted = max(0, len(versions) - 5)
    if omitted:
        lines.append(f"{omitted} earlier approvals omitted.")
    return "\n".join(lines)


def trial_history(records, topic, earlier=None):
    """Report only visible linked results, including missing ratings and original criteria."""
    rows = []
    totals = dict.fromkeys(("pass", "fail", "unrated"), 0)
    for row in records:
        if row["kind"] != "experience" or not row.get("tests_draft") or row["state"] != "completed":
            continue
        if topic and " ".join(row.get("topic", "").casefold().split()) != topic:
            continue
        observation = trial_observation(row)
        if earlier and row["id"] in earlier:
            observation["earlier_unrated"] = earlier[row["id"]]
        totals[observation["result"]] += 1
        rows.append(observation)
    rows.sort(key=lambda r: r["closed"], reverse=True)
    basis = ("Reported outcomes for visible completed trials. Ratings are not independent verification. "
             "Totals include older trials omitted from the list.")
    prompt = ("Which conditions changed, and did the observations actually meet the planned criteria?"
              if rows else "No completed trials are visible for this selection.")
    lines = [f'{totals["pass"]} passed, {totals["fail"]} failed, {totals["unrated"]} unrated.', basis]
    for row in rows[:20]:
        lines.append(f'{row["topic"]} · {row["task"]} — {row["result"]}')
        if row["expected"]:
            lines.append("Success criterion — " + row["expected"])
        if row["constraints"]:
            lines.append("Limit — " + row["constraints"])
        if previous := row.get("earlier_unrated"):
            lines.append(f'Earlier unrated observation ({previous["closed"]}) — {previous["outcome"]}')
        lines.append(f'Reported {row["closed"]} — {row["observed"]}')
        if row.get("rating_warning"):
            lines.append(row["rating_warning"])
    if len(rows) > 20:
        lines.append(f"{len(rows) - 20} older trials omitted.")
    return dict(trials=rows[:20], totals=totals, omitted=max(0, len(rows) - 20),
                basis=basis, prompt=prompt, progress_text="\n".join([*lines, prompt]))


def forecast_decisions(records, topic):
    return [r for r in records if r["kind"] == "decision" and r["state"] in ("active", "completed")
            and (not topic or " ".join(r.get("topic", "").casefold().split()) == topic)]


# Each dimension uses a common small unit so decimal inputs need no rounding.
MEASUREMENT_SCALES = {
    alias: (unit, factor)
    for unit, factor, names in (
        ("ms", 1, "ms millisecond milliseconds"), ("ms", 1000, "s second seconds"),
        ("ms", 60000, "min minute minutes"), ("ms", 3600000, "h hour hours"),
        ("mm", 1, "mm millimeter millimeters millimetre millimetres"),
        ("mm", 10, "cm centimeter centimeters centimetre centimetres"),
        ("mm", 1000, "m meter meters metre metres"),
        ("mm", 1000000, "km kilometer kilometers kilometre kilometres"),
        ("mg", 1, "mg milligram milligrams"), ("mg", 1000, "g gram grams"),
        ("mg", 1000000, "kg kilogram kilograms"),
        ("mL", 1, "mL milliliter milliliters millilitre millilitres"),
        ("mL", 1000, "L liter liters litre litres"),
    ) for alias in names.split()
}
MEASUREMENT_NUMBER = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})(?:\.[0-9]{1,12})?"
LIMIT_WORDS = {
    "under": "<", "below": "<", "less than": "<", "at most": "<=", "no more than": "<=",
    "over": ">", "above": ">", "more than": ">", "at least": ">=", "no less than": ">=",
}
# Require the same leading words, one explicit comparison and one complete quantity.
DECISION_LIMIT = re.compile(
    r"(?:(?P<metric>[A-Za-z][A-Za-z0-9 -]{0,99}?) )??"
    r"(?P<limit>(?i:" + "|".join(LIMIT_WORDS) + r")) "
    rf"(?P<number>{MEASUREMENT_NUMBER}) ?(?P<unit>[A-Za-z]+|%)\.?")


OBSERVED_VALUE = re.compile(
    r"(?P<metric>[A-Za-z][A-Za-z0-9 -]{0,99}?)(?: (?i:is|was|measured)|:| =)"
    rf" (?P<number>{MEASUREMENT_NUMBER}) ?(?P<unit>[A-Za-z]+|%)\.?")


def scaled_quantity(match):
    if not match or match["unit"] == "m":  # Could mean minutes or metres.
        return None
    scale = ("%", 1) if match["unit"] in ("%", "percent") else MEASUREMENT_SCALES.get(match["unit"])
    if scale:
        unit, factor = scale
        return unit, Fraction(match["number"].replace(",", "")) * factor


# Match complete count statements only. Keep the object, scope and event together.
EVENT_COUNT = re.compile(
    r"(?:(?P<limit>" + "|".join(LIMIT_WORDS) + r"|fewer than) )?"
    r"(?P<count>[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18}|[a-z]+(?:[ -][a-z]+)??) "
    r"(?P<scope>(?:ignored|untracked|tracked|approved|private|public) )?"
    r"(?P<object>file|record|note|test|check|case|task|request|claim|citation)s? "
    r"(?:(?P<verb>is|are|was|were) )?"
    r"(?P<event>deleted|lost|preserved|changed|completed|skipped|passed|pass|failed|fail)\.?")


def event_count_measure(text, *, target):
    match = EVENT_COUNT.fullmatch(text.lower())
    if not match:
        return None
    limit, count, verb, event = match["limit"], match["count"], match["verb"], match["event"]
    if target:
        if verb in ("was", "were") or (limit is None) != (count == "no"):
            return None
    elif limit or verb in ("is", "are") or event in ("pass", "fail"):
        return None
    if event in ("pass", "fail"):
        event += "ed"
    elif not target and not verb and event not in ("passed", "failed"):
        return None
    if count == "no":
        value = 0
    elif count[0].isdigit():
        value = int(count.replace(",", ""))
    else:
        value = small_number(count)
    if value is None:
        return None
    unit = (match["scope"] or "") + match["object"]
    operator = "<" if limit == "fewer than" else LIMIT_WORDS.get(limit, "<=")
    return event, unit, operator, value


def rating_warning(row):
    """Flag a reported rating at odds with one explicit measurement. Never infer a missing rating."""
    if row.get("result") not in ("pass", "fail") or not row.get("expected") or not row.get("outcome"):
        return None
    expected = " ".join(row["expected"].split())
    outcome = " ".join(row["outcome"].split())
    if count := event_count_measure(expected, target=True):
        observed = event_count_measure(outcome, target=False)
        if not observed or count[:2] != observed[:2]:
            return None
        event, unit, operator, bound = count
        return measurement_warning(row, operator, bound, observed[3], unit, event)
    target = DECISION_LIMIT.fullmatch(expected)
    observed = OBSERVED_VALUE.fullmatch(outcome)
    limit, actual = scaled_quantity(target), scaled_quantity(observed)
    if not limit or not actual or limit[0] != actual[0] or not target["metric"]:
        return None
    metric = target["metric"].removesuffix(" is")
    if row["result"] == "pass":
        # One contrary reading can challenge a sustained pass. One good reading cannot prove it.
        metric = re.sub(r" (?:stays|remains)$", "", metric)
    if observed["metric"] not in (metric, metric[0].upper() + metric[1:]):
        return None
    if re.search(r"\b(?:not|never|no|approximately|about|around|estimated|predicted|expected)\b", metric, re.I):
        return None
    unit, bound = limit
    value = actual[1]
    operator = LIMIT_WORDS[target["limit"].lower()]
    return measurement_warning(row, operator, bound, value, unit)


def measurement_warning(row, operator, bound, value, unit, event=None):
    meets = {"<": value < bound, "<=": value <= bound, ">": value > bound, ">=": value >= bound}[operator]
    if meets == (row["result"] == "pass"):
        return None

    def number(n):
        if event:
            return f"{n} {unit}{'' if n == 1 else 's'} {event}"
        return format(n, ".12f").rstrip("0").rstrip(".") + " " + unit

    relation = "meets" if meets else "does not meet"
    advice = "Check the count, scope and reported result." if event else "Check rounding, conditions and the reported result."
    warning = (f"Check the outcome rating. {number(value)} {relation} the stated limit "
               f"({operator} {number(bound)}). {advice}")
    if row["result"] == "pass":
        warning += " This pass cannot support a procedure while the discrepancy remains."
    return warning


def decision_criterion(row):
    # Preserve case in criteria. Capitalization can change a unit.
    name = " ".join(row.get("topic", "").casefold().split())
    criterion = " ".join(row.get("expected", "").split())
    if not name or not criterion:
        return None
    if count := event_count_measure(criterion, target=True):
        return name, count
    match = DECISION_LIMIT.fullmatch(criterion)
    if quantity := scaled_quantity(match):
        unit, value = quantity
        metric = match["metric"] and match["metric"].removesuffix(" is")
        return name, (metric, unit, LIMIT_WORDS[match["limit"].lower()], value)
    return name, criterion


def decision_metric(key):
    """Only compare changed targets for an explicitly named measure on the same topic."""
    if key and isinstance(key[1], tuple) and key[1][0]:
        return key[0], *key[1][:2]
    return None


def decision_retrospective(records, topic, mode):
    """Compare visible reported outcomes. Keep unknowns out of both result groups."""
    counts = dict(passed=0, failed=0, unrated=0, open=0)
    rated = []
    selected = {"wins": "passed", "misses": "failed"}.get(mode)
    for row in forecast_decisions(records, topic):
        if row["state"] == "active":
            counts["open"] += 1
            continue
        status = {"pass": "passed", "fail": "failed"}.get(row.get("result"), "unrated")
        counts[status] += 1
        if status == "unrated" or selected and status != selected:
            continue
        entry = {k: row[k] for k in ("id", "text", "topic", "expected", "constraints", "outcome", "result",
                                     "closed", "confidence") if k in row}
        if warning := rating_warning(row):
            entry["rating_warning"] = warning
        elif mode == "rating_checks":
            continue
        rated.append(entry)
    rated.sort(key=lambda r: r.get("closed", ""), reverse=True)

    # An older counterexample can be more useful than another recent success.
    shown = rated[:20]
    recent = defaultdict(set)
    for row in shown:
        if key := decision_criterion(row):
            recent[key].add(row["result"])
    for row in rated[20:]:
        key = decision_criterion(row)
        if key in recent and row["result"] not in recent[key]:
            shown.append(row)
            recent[key].add(row["result"])
            if len(shown) == 23:
                break
    lines = [f'Visible decisions — {counts["passed"]} passed, {counts["failed"]} failed, '
             f'{counts["unrated"]} closed without a rating, {counts["open"]} open.']
    if mode != "rating_checks" and any(row.get("rating_warning") for row in rated):
        lines.append("Some reported ratings may conflict with measurements. Ask which decision outcomes need checking.")
    if len(shown) > 20:
        lines.append("The latest 20 rated matches are followed by earlier contrasting results.")
    groups = defaultdict(dict)
    for number, row in enumerate(shown, 1):
        label = "Worked" if row["result"] == "pass" else "Failed"
        name = row.get("topic", "")
        criterion = row.get("expected", "")
        lines.append(f'\n{number}. {label} · {row.get("closed", "date unknown")} · {row["text"]}')
        if name:
            lines.append("Topic — " + name)
        if criterion:
            lines.append("Expected — " + criterion)
        if row.get("constraints"):
            lines.append("Conditions — " + row["constraints"])
        lines.append("Reported — " + row["outcome"])
        if row.get("rating_warning"):
            lines.append(row["rating_warning"])
        if key := decision_criterion(row):
            groups[key].setdefault(row["result"], (number, row["id"]))
    contrasts = []
    for (_, criterion), group in groups.items():
        if len(group) == 2:
            (win, passed), (miss, failed) = group["pass"], group["fail"]
            contrasts.append(dict(passed=passed, failed=failed))
            converted = isinstance(criterion, tuple) and shown[win - 1]["expected"] != shown[miss - 1]["expected"]
            note = " These are equivalent limits. Check measurement precision." if converted else ""
            lines.append(f"\nCompare {win} and {miss}.{note} What differed in the conditions or approach? "
                         "What else could explain the difference?")
    omitted = len(rated) - len(shown)
    if omitted:
        lines.append(f"{omitted} additional rated results omitted.")
    if mode == "rating_checks":
        lines.append("Only explicit values with a matching measure and supported unit can be compared. "
                     "Your saved ratings are unchanged.")
        if not shown:
            lines.append("No numerical rating conflicts found. Other outcomes may still need review.")
    elif not shown:
        lines.append("No matching rated results are visible.")
    elif not contrasts:
        lines.append("Which assumption would you check before making that choice again?")
    lines.append("These are reported outcomes. They cannot establish what caused the result.")
    return dict(saved=False, decision_counts=counts, outcomes=shown, omitted=omitted, contrasts=contrasts,
                progress_text="\n".join(lines))


def pending_kind(row):
    if row["state"] != "active" and not (row["state"] == "completed" and row.get("closed")
                                         and row.get("result") not in ("pass", "fail")):
        return None
    if row["kind"] == "decision":
        return "decision"
    if row["kind"] == "experience" and row.get("tests_draft"):
        return "trial"
    return None


def pending_selection(row, number, audience):
    """Bind a displayed ordinal to the exact visible version, including reader grants."""
    payload = ["pending", number, sorted(audience), row]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def pending_outcomes(records, topic, today, scope, mode, page, audience):
    order = ("due", "unrated", "unscheduled", "upcoming")
    matches = []
    for row in records:
        kind = pending_kind(row)
        if not kind or scope not in ("all", kind):
            continue
        if topic and " ".join(row.get("topic", "").casefold().split()) != topic:
            continue
        due = row.get("due")
        status = ("unrated" if row["state"] == "completed" else "unscheduled" if not due
                  else "due" if due <= str(today) else "upcoming")
        if mode != "all" and mode != status and not (mode == "open" and status != "unrated"):
            continue
        matches.append((status, kind, row))
    matches.sort(key=lambda m: (order.index(m[0]), m[2].get("closed") or m[2].get("due") or m[2]["created"]))
    counts = Counter(status for status, _, _ in matches)
    lines = [f"Missing outcomes — {len(matches)} visible. " + ", ".join(f"{counts[s]} {s}" for s in order) + "."]
    shown = []
    start = (page - 1) * 5
    for number, (status, kind, row) in enumerate(matches[start:start + 5], start + 1):
        entry = {k: row[k] for k in ("id", "topic", "expected", "constraints", "confidence", "due",
                                      "created", "closed", "outcome") if k in row}
        entry.update(number=number, kind=kind, task=row["text"], status=status,
                     selection=pending_selection(row, number, audience))
        shown.append(entry)
        label = kind.capitalize() + (" for " + row["topic"] if row.get("topic") else "")
        when = "closed without a rating " + row["closed"] if status == "unrated" else (
            f'{status} {row["due"]}' if row.get("due") else "unscheduled")
        lines.append(f'{number}. {label} ({when}) — {row["text"]}')
        if "confidence" in row:
            lines.append(f'Forecast — {row["confidence"] * 100:g}%')
        lines.append("Success criterion — " + (row.get("expected") or "unspecified"))
        if row.get("constraints"):
            lines.append("Conditions — " + row["constraints"])
        if status == "unrated":
            lines.append("Earlier observation — " + row["outcome"])
    if not shown:
        lines.append("No matching items on this page.")
    else:
        lines.append("If you know the result, give the decision or trial number, whether it worked and one observation. "
                     "Leave unknown results as they are.")
        if start + len(shown) < len(matches):
            lines.append(f"Ask for page {page + 1} to see more.")
    return dict(saved=False, pending_outcomes=shown, total=len(matches), counts={s: counts[s] for s in order}, page=page,
                progress_text="\n".join(lines))


def open_forecasts(items, topic, today, due_only):
    rows = []
    for row in forecast_decisions(items, topic):
        if row["state"] != "active" or "confidence" not in row:
            continue
        due = row.get("due")
        status = "unscheduled" if not due else "upcoming" if due > str(today) else "due"
        if due_only and status != "due":
            continue
        rows.append(dict(id=row["id"], decision=row["text"], topic=row.get("topic", ""), constraints=row.get("constraints", ""),
                         expected=row.get("expected", ""), confidence=row["confidence"],
                         created=row["created"], due=due, status=status))
    rows.sort(key=lambda r: (r["due"] is None, r["due"], r["created"]))
    return dict(saved=False, open_forecasts=rows[:20], omitted=max(0, len(rows) - 20),
                prompt="What did you observe against the original success criterion? Leave unknown results open."
                if rows else "No matching forecasts are visible for review.")


def forecast_list_text(data):
    lines = []
    for row in data["open_forecasts"]:
        schedule = f"{row['status']} {row['due'] or ''}".strip()
        lines.append(f"{row['topic'] or 'Decision'} ({schedule}) — {row['decision']}")
        lines.append(f"{row['confidence'] * 100:g}% chance of {row['expected'] or 'success'}")
        if row.get("constraints"):
            lines.append("Conditions — " + row["constraints"])
    if data["omitted"]:
        lines.append(f"{data['omitted']} more forecasts. Ask about a specific topic.")
    return "\n".join([*lines, data["prompt"]])


def trend_direction(old, new):
    return "improved" if new < old else "worsened" if new > old else "unchanged"


def forecast_extremes(total, rated, missing, *, high):
    """For each count, the largest (smallest) errors give the largest (smallest) mean."""
    errors = [(max if high else min)(p ** 2, (p - 1) ** 2) for p in missing]
    for count, error in enumerate(sorted(errors, reverse=high), 1):
        total += Fraction(error)
        yield count, round(float(total / (rated + count)), 4)


def forecast_changes(old, new, bounds, trend):
    """Find a minimum number of additional ratings in the same two months, allowing partial reporting."""
    changes = []
    for direction in ("improved", "worsened"):
        if direction == trend:
            continue
        # To show improvement, raise the earlier error and lower the later one. Reverse for worsening.
        high, low = (old, new) if direction == "improved" else (new, old)
        highs = bounds[high["month"]]["high"]
        lows = bounds[low["month"]]["low"]
        # Both lists keep only strict improvements over shorter prefixes. As the high
        # score rises, the number of ratings needed on the low side can only fall.
        j = len(lows) - 1
        best = None
        for count, score in highs:
            if score <= lows[j][1]:
                continue
            while j and score > lows[j - 1][1]:
                j -= 1
            other, lower = lows[j]
            if best is None or count + other < best["minimum"]:
                added, scores = [count, other], [score, lower]
                if direction == "worsened":
                    added.reverse()
                    scores.reverse()
                best = dict(direction=direction, minimum=count + other, added=added, scores=scores,
                            with_all_missing=high["worst_case"] > low["best_case"])
        if best:
            changes.append(best)
    return changes


def forecast_sensitivity(report, months):
    """Rate one missing result at a time. Never change the stored forecast or assume its outcome."""
    scores = {p["month"]: p["brier_score"] for p in report["periods"] if p["scored"]}
    current = sorted(scores)[-2:]
    trend = report["trend"]
    explanations = {
        "reverse": "Could reverse the direction.",
        "tie": "Could bring the months level.",
        "break_tie": "Could break the tie.",
        "new_period": "Would change which months are compared.",
        "establish": "Would make a comparison possible.",
        "stable": "Would leave the direction unchanged.",
        "insufficient": "One result would still leave fewer than two rated months.",
        "outside": "Falls outside the two most recent rated months.",
    }
    impacts = []
    for period in report["periods"]:
        month = period["month"]
        if not period["pending"] and not period["unrated"]:
            continue
        rows = months[month]
        # Keep the unrounded sum so a displayed tie cannot change the sensitivity calculation.
        total = sum(Fraction((probability - outcome) ** 2) for _, _, probability, outcome, _, _ in rows
                    if outcome is not None)
        compared = sorted(set(current) | {month})[-2:]
        for _, _, probability, outcome, completed, row in rows:
            if outcome is not None:
                continue
            possible = set()
            estimates = []
            for observed in (0, 1):
                error = total + Fraction((probability - observed) ** 2)
                estimate = round(float(error / (period["scored"] + 1)), 4)
                estimates.append(estimate)
                if len(compared) == 2:
                    possible.add(trend_direction(*(estimate if m == month else scores[m] for m in compared)))
            if len(compared) < 2:
                effect = "insufficient"
            elif len(current) < 2:
                effect = "establish"
            elif compared != current:
                effect = "new_period"
            elif month not in compared:
                effect = "outside"
            elif trend == "unchanged" and possible - {trend}:
                effect = "break_tie"
            elif possible - {trend, "unchanged"}:
                effect = "reverse"
            elif "unchanged" in possible and trend != "unchanged":
                effect = "tie"
            else:
                effect = "stable"
            impacts.append(dict(id=row["id"], decision=row["text"], expected=row.get("expected", ""),
                                topic=row.get("topic", ""), constraints=row.get("constraints", ""),
                                created=row["created"], due=row.get("due"), confidence=probability,
                                status="unrated" if completed else "pending", effect=effect, months=compared,
                                possible_trends=sorted(possible), best_case=min(estimates), worst_case=max(estimates)))
    priority = {key: n for n, key in enumerate(explanations)}
    impacts.sort(key=lambda r: (priority[r["effect"]], r["due"] or "9999", r["created"], r["id"]))
    count = len(impacts)
    span = len(report["periods"])
    lines = [report["summary"], f"{count} unresolved forecast{'s' if count != 1 else ''} "
             f"in {span} visible month{'s' if span != 1 else ''}."]
    for change in report["change_scenarios"]:
        detail = [f"{month} with {n} added — {score:.4f}"
                  for month, n, score in zip(current, change["added"], change["scores"], strict=True)]
        lines.append(f"One possible {change['direction']} comparison (hypothetical squared error, lower is better). "
                     + ". ".join(detail) + ".")
    if impacts:
        lines.append("Each individual check below adds just one result. Ranges show that month's possible average squared error. "
                     "Lower is better. Several results together can change the picture differently.")
    for item in impacts[:5]:
        due = f', review date {item["due"]}' if item["due"] else ""
        subject = f'{item["topic"]} — ' if item["topic"] else ""
        lines.append(f'{item["created"]} ({item["status"]}{due}) — {subject}{item["decision"]}')
        if item["constraints"]:
            lines.append("Conditions — " + item["constraints"])
        lines.append(f'{item["confidence"] * 100:g}% chance of {item["expected"] or "success"}. '
                     f'Error range {item["best_case"]:.4f}–{item["worst_case"]:.4f}. {explanations[item["effect"]]}')
        if item["effect"] in ("new_period", "establish"):
            lines.append("Months after rating — " + " and ".join(item["months"]))
    if len(impacts) > 5:
        lines.append(f"{len(impacts) - 5} more. Ask about a specific topic.")
    if report["omitted_months"] or report["excluded_dates"]:
        lines.append(f'Omitted {report["omitted_months"]} older months and {report["excluded_dates"]} invalid dates.')
    if impacts:
        lines.append("Check all outcomes against the original criteria. Leave unknown results unresolved.")
        if any(item["status"] == "unrated" for item in impacts[:5]):
            lines.append("For an unrated decision, start with “We now know” and give the decision, "
                         "whether it worked or failed, and what you observed.")
    return dict(saved=False, trend=trend, compared_months=current, periods=report["periods"],
                unresolved=len(impacts), forecast_impacts=impacts[:5], omitted=max(0, len(impacts) - 5),
                could_reverse=report["could_reverse"], change_scenarios=report["change_scenarios"],
                progress_text="\n".join(lines))


def rating_caution(rows):
    flagged = sum(bool(rating_warning(row)) for row in rows)
    if not flagged:
        return ""
    return (f" Reported ratings with possible measurement conflicts — {flagged}. "
            "Scores use your ratings. Ask which decision outcomes need checking.")


def forecast_rating_check(periods, months):
    """Hold the comparison months fixed and leave questionable ratings unscored."""
    if len(periods) < 2:
        return None
    checked = []
    for period in periods[-2:]:
        month = period["month"]
        errors = [Fraction((chance - outcome) ** 2)
                  for _, _, chance, outcome, _, row in months[month]
                  if outcome is not None and not rating_warning(row)]
        score = round(float(mean(errors)), 4) if errors else None
        checked.append(dict(month=month, brier_score=score, scored=len(errors),
                            excluded=period["scored"] - len(errors)))
    if not any(p["excluded"] for p in checked):
        return None
    old, new = (p["brier_score"] for p in checked)
    trend = "unknown" if None in (old, new) else trend_direction(old, new)
    description = ("we cannot compare these months" if trend == "unknown" else
                   "accuracy was unchanged" if trend == "unchanged" else f"accuracy {trend}")
    lines = [f"Setting aside flagged ratings in the same two months, {description}."]
    for period in checked:
        value = period["brier_score"]
        score = "no score" if value is None else f"squared error {value:.4f}"
        lines.append(f'{period["month"]} — {period["scored"]} retained, {period["excluded"]} set aside, {score}.')
    lines.append("This check leaves reported scores and the historical comparison unchanged.")
    return dict(periods=checked, trend=trend, explanation=" ".join(lines))


def forecast_trend_text(report):
    lines = [report["summary"]]
    for period in report["periods"]:
        score = period["brier_score"]
        error = "no score" if score is None else f"squared error {score:.4f}"
        if period["pending"] or period["unrated"]:
            error += f", possible range {period['best_case']:.4f}–{period['worst_case']:.4f}"
        lines.append(f"{period['month']} — {period['scored']} rated, {period['pending']} pending, "
                     f"{period['unrated']} unrated, {error}")
    if report["omitted_months"] or report["excluded_dates"]:
        lines.append(f"Omitted {report['omitted_months']} older months and "
                     f"{report['excluded_dates']} forecasts with missing or inconsistent dates.")
    return "\n".join([*lines, report["comparison"], report["basis"], report["prompt"]])


def forecast_trend(decisions, *, focus_topic="", sensitivity=False):
    """Compare forecasts by creation month against history strictly before each forecast."""
    focus = f" for {focus_topic}" if focus_topic else ""
    history = []
    months = defaultdict(list)
    excluded = 0
    for row in decisions:
        day = row.get("created")
        completed = row["state"] == "completed"
        if not day or (completed and row.get("closed", "") < day):
            excluded += int("confidence" in row)
            continue
        topic = " ".join(row.get("topic", "").casefold().split())
        rated = completed and row.get("result") in ("pass", "fail")
        outcome = int(row["result"] == "pass") if rated else None
        if rated and topic:
            history.append((row["closed"], topic, outcome))
        if "confidence" in row:
            months[day[:7]].append((day, topic, row["confidence"], outcome, completed, row))

    history.sort(reverse=True)
    totals, wins = defaultdict(int), defaultdict(int)
    periods, matched, reference = [], [], []
    scored_records = []
    bounds = {}
    for month in sorted(months)[-12:]:
        errors, missing = [], []
        pending = 0
        for day, topic, probability, outcome, completed, record in sorted(months[month], key=lambda r: r[0]):
            if outcome is None:
                pending += int(not completed)
                missing.append(probability)
                continue
            scored_records.append(record)
            while history and history[-1][0] < day:
                _, subject, success = history.pop()
                totals[subject] += 1
                wins[subject] += success
            errors.append((probability - outcome) ** 2)
            if totals[topic]:
                matched.append(errors[-1])
                reference.append((wins[topic] / totals[topic] - outcome) ** 2)
        total = sum(map(Fraction, errors), Fraction())
        score = round(float(total / len(errors)), 4) if errors else None
        period = dict(month=month, scored=len(errors), pending=pending, unrated=len(missing) - pending,
                      brier_score=score)
        bounds[month] = {}
        for high, label, key in ((True, "high", "worst_case"), (False, "low", "best_case")):
            frontier = [(0, score)] if errors else []
            extreme = score
            for count, extreme in forecast_extremes(total, len(errors), missing, high=high):
                if not frontier or (extreme > frontier[-1][1] if high else extreme < frontier[-1][1]):
                    frontier.append((count, extreme))
            bounds[month][label] = frontier
            period[key] = extreme
        periods.append(period)

    rated_months = [p for p in periods if p["scored"]]
    trend = "unknown"
    could_reverse = None
    changes = []
    summary = "Need rated forecasts in two visible months to compare accuracy."
    if len(rated_months) >= 2:
        old, new = rated_months[-2:]
        delta = new["brier_score"] - old["brier_score"]
        trend = trend_direction(old["brier_score"], new["brier_score"])
        direction = "was unchanged" if trend == "unchanged" else trend
        summary = (f"Reported forecast accuracy {direction} from {old['month']} ({old['scored']} rated) "
                   f"to {new['month']} ({new['scored']} rated).")
        changes = forecast_changes(old, new, bounds, trend)
        could_reverse = bool(delta and changes)
        for scenario in changes:
            n = scenario["minimum"]
            effect = "reverse the direction" if delta else "break the tie"
            count = "One missing result" if n == 1 else f"As few as {n} missing results"
            summary += f" {count} could {effect}."
            if not delta:
                summary += " The newer month could look " + ("better." if scenario["direction"] == "improved" else "worse.")
            if not scenario["with_all_missing"]:
                summary += " This is possible only with partial reporting. Rating every missing result rules it out."
        if not any(p["pending"] or p["unrated"] for p in (old, new)):
            summary += " Neither compared month has missing results."
        elif not changes:
            summary += (" Missing results would not reverse this direction at four decimal places." if delta
                        else " Missing results cannot break the tie at four decimal places.")
        if periods[-2:] != [old, new]:
            summary += " Rating a more recent month could change which months are compared."
    baseline = dict(matched=len(matched), forecast_error=round(mean(matched), 4) if matched else None,
                    history_error=round(mean(reference), 4) if reference else None)
    baseline["lower_matched_error"] = "unknown"
    comparison = "No rated forecasts have earlier same-topic results for comparison."
    if matched:
        difference = baseline["forecast_error"] - baseline["history_error"]
        baseline["lower_matched_error"] = "history" if difference > 0 else "forecasts" if difference < 0 else "tie"
        conclusion = {"history": "The historical rate had lower error.", "forecasts": "The forecasts had lower error.",
                      "tie": "Both had the same error at this precision."}
        comparison = (f"Across {len(matched)} matched forecasts, average squared error was "
                      f"{baseline['forecast_error']:.4f} versus {baseline['history_error']:.4f} "
                      f"using only earlier same-topic decision success rates. {conclusion[baseline['lower_matched_error']]}")
    summary += rating_caution(scored_records)
    report = dict(saved=False, periods=periods, trend=trend, summary=summary, baseline=baseline,
                could_reverse=could_reverse, change_scenarios=changes,
                compared_months=[p["month"] for p in rated_months[-2:]],
                comparison=comparison, omitted_months=len(months) - len(periods), excluded_dates=excluded,
                basis="Grouped by month recorded. Lower squared error is better. The range assumes every missing "
                      "result is rated in the most or least favorable way. Only visible results closed "
                      "before the forecast day enter its historical rate. Task mix, pending outcomes and selective "
                      "reporting can change the comparison. This does not establish a lasting improvement.",
                prompt=f"Which unresolved forecasts could change this picture{focus}?"
                if any(p["pending"] or p["unrated"] for p in periods)
                else "What would you predict before seeing the next result?")
    check = forecast_rating_check(rated_months, months)
    if check:
        report["summary"] += " " + check["explanation"]
    if sensitivity:
        report = forecast_sensitivity(report, months)
    else:
        report["progress_text"] = forecast_trend_text(report)
    if check:
        report["rating_sensitivity"] = check
    return report


def revision_errors(records, closed):
    """Compare only complete, visible chains predicting the same event."""
    prior = {r["id"]: r for r in records if r["kind"] == "decision" and r["state"] == "superseded"}
    for final in closed:
        original = final
        seen = set()
        while "supersedes" in original:
            key = original["supersedes"]
            previous = prior.get(key)
            if (key in seen or not previous or "confidence" not in previous
                    or previous["created"] > original["created"]
                    or any(previous.get(field) != final.get(field)
                           for field in ("topic", "text", "expected", "due", "constraints"))):
                break
            seen.add(key)
            original = previous
        else:
            if seen and final.get("expected"):
                observed = int(final["result"] == "pass")
                yield (original["confidence"] - observed) ** 2, (final["confidence"] - observed) ** 2


def forecast_review(records, topic):
    """Only rated outcomes with a recorded probability contribute to calibration."""
    decisions = forecast_decisions(records, topic)
    forecasts = [r for r in decisions if "confidence" in r]
    closed = [r for r in forecasts if r["state"] == "completed" and r.get("result") in ("pass", "fail")]
    result = dict(scored=len(closed), pending=sum(r["state"] == "active" for r in forecasts),
                  without_forecast=len(decisions) - len(forecasts), unrated=sum(
                      r["state"] == "completed" and r.get("result") not in ("pass", "fail") for r in forecasts),
                  saved=False, review=[], bands=[], brier_score=None,
                  basis="Visible decisions with reported results. Positive gaps mean forecasts exceeded reported "
                        "success. A gap in this sample cannot establish a lasting bias.")
    if not closed:
        return dict(**result, summary="No visible forecasts have rated outcomes yet.",
                    prompt="Which decision can you check against its original success criterion?")
    predicted = mean(r["confidence"] for r in closed)
    observed = mean(r["result"] == "pass" for r in closed)
    errors = [dict(id=r["id"], decision=r["text"], confidence=r["confidence"], expected=r.get("expected", ""),
                   observed=r["outcome"], result=r["result"], closed=r.get("closed", ""),
                   error=(r["confidence"] - int(r["result"] == "pass")) ** 2) for r in closed]
    errors.sort(key=lambda r: (r["error"], r["closed"]), reverse=True)
    # A high and a low forecast can miss in opposite directions and cancel in the average.
    bands = defaultdict(list)
    for row in closed:
        bands[min(3, int(row["confidence"] * 4))].append(row)
    for index in sorted(bands):
        group = bands[index]
        forecast = mean(r["confidence"] for r in group)
        actual = mean(r["result"] == "pass" for r in group)
        result["bands"].append(dict(range=("0–<25%", "25–<50%", "50–<75%", "75–100%")[index],
                                    scored=len(group), mean_probability=round(forecast, 4),
                                    success_rate=round(actual, 4), gap=round(forecast - actual, 4)))
    count = len(closed)
    result.update(mean_probability=round(predicted, 4), success_rate=round(observed, 4),
                  gap=round(predicted - observed, 4), brier_score=round(mean(r["error"] for r in errors), 4),
                  review=[dict(r, error=round(r["error"], 4)) for r in errors[:5] if r["error"] > 0],
                  summary=f"For {count} rated decision{'s' if count != 1 else ''}, predicted success averaged {predicted:.1%}. "
                          f"Reported success was {observed:.1%}.",
                  prompt="Which assumption would you revisit before assigning a probability next time?")
    result["summary"] += rating_caution(closed)
    pairs = list(revision_errors(records, closed))
    if pairs:
        original, revised = (round(mean(values), 4) for values in zip(*pairs))
        result["revisions"] = dict(count=len(pairs), original_error=original, revised_error=revised)
        result["summary"] += (f" For {len(pairs)} with a visible revision history, mean squared error went "
                              f"from {original:g} originally to {revised:g} at last revision. Lower is better. "
                              "Only the last forecast counts toward overall accuracy.")
    return result


def reuse_issues(samples, visible, kind, mode, page, today):
    """A report of difficulty is neither a failed trial nor a retraction."""
    history = defaultdict(list)
    for day, key, reused, _ in samples:
        if day <= str(today) and visible[key]["kind"] == kind:
            history[key].append((day, reused))
    issues = []
    for key, events in history.items():
        latest, success = max(events)
        if success:
            continue
        prior = max((day for day, used in events if used), default=None)
        if mode == "changed" and not prior:
            continue
        item = visible[key]
        issues.append(dict(text=item["text"], topic=item.get("topic", ""), constraints=item.get("constraints", ""),
                           latest=latest, last_reused=prior, reports=len(events)))
    issues.sort(key=lambda row: row["latest"], reverse=True)
    start = (page - 1) * 5
    shown = issues[start:start + 5]
    lines = ["These are personal reports. They do not establish that the guidance is wrong."]
    if not issues:
        lines.append("No matching visible reports. Unreported results are unknown.")
    elif not shown:
        lines.append("No more results on this page.")
    for item in shown:
        lines.append(item["text"])
        if item["topic"]:
            lines.append("Topic — " + item["topic"])
        if item["constraints"]:
            lines.append("Conditions — " + item["constraints"])
        prior = (f"Last reused on {item['last_reused']}." if item["last_reused"] else
                 "No earlier reuse reported here.")
        lines.append(f"Could not reuse on {item['latest']}. {prior} Reporting days — {item['reports']}.")
    if shown:
        lines.append("What changed in the task or conditions? Check the original guidance before revising it.")
    if start + 5 < len(issues):
        lines.append(f"Repeat the question with “page {page + 1}” for more.")
    return dict(saved=False, reuse_issues=shown, page=page, total=len(issues), progress_text="\n".join(lines))


def condition_text(condition):
    parts = []
    if condition.get("constraints"):
        parts.append("Limit — " + condition["constraints"])
    if condition.get("expected"):
        parts.append("Success criterion — " + condition["expected"])
    if condition.get("rating_warning"):
        parts.append(condition["rating_warning"])
    return " · ".join(parts)


def record_line(row):
    trial = row["kind"] == "experience" and row.get("tests_draft") and row.get("state") == "active"
    label = "Open trial" if trial else row["kind"].title()
    if row.get("topic"):
        label += f" about {row['topic']}"
    lines = [row["text"] if row.get("draft_id") else f"{label}: {row['text']}"]
    if trial:
        lines.append("Outcome unknown. No result has been recorded.")
    if trial and row.get("trial_draft_unavailable"):
        lines.append("The original draft is unavailable. Review the supporting examples first.")
    if (trial or row["kind"] in ("lesson", "procedure", "correction", "claim", "decision", "assumption")) and row.get("constraints"):
        lines.append("Conditions — " + row["constraints"])
    if row["kind"] == "decision" and "confidence" in row:
        lines.append(f"Forecast — {row['confidence'] * 100:g}% chance of {row.get('expected') or 'success'}")
    elif (trial or row["kind"] == "decision") and row.get("expected"):
        lines.append(f"Success criterion — {row['expected']}")
    if row["kind"] == "intention" and row.get("due"):
        lines.append(f"Reminder during work from {row['due']} (UTC)")
    if row["kind"] == "decision" and row.get("due"):
        lines.append(f"Review during work from {row['due']} (UTC)")
    for condition in row.get("procedure_conditions", ()):
        lines.append(f"[{condition['source']}] {condition['task']} ({condition['result']}) · "
                     f"{condition_text(condition)} · Observed — {condition['observed']}")
    return "\n".join(lines)


def checkpoint_changes(state, project, items, records, page, compare_sources=None):
    """Use approval order for same-day changes, and current reader projections for content."""
    visible = {row["id"]: row for row in items}
    checkpoints = {key for key, row in visible.items() if row["kind"] == "checkpoint"}
    if not checkpoints:
        return dict(saved=False, progress_text="I found no visible checkpoint. Ask to resume for the current picture.")
    visible.update((r["id"], r) for r in records if r["state"] == "completed" and r["kind"] != "checkpoint")
    changed = {}
    for event in reversed(state.get("audit", [])):
        if event["project"] != project:
            continue
        ids = event.get("ids")
        if not isinstance(ids, list) or not all(isinstance(key, str) for key in ids):
            continue
        action = event.get("action")
        anchor = next((key for key in ids if key in checkpoints), None)
        if action in ("checkpoint", "wrap", "approve") and anchor is not None:
            break  # A session saved together belongs to the checkpoint itself.
        if action in ("approve", "wrap", "complete", "correct-outcome", "revise-citation", "defer"):
            for key in ids:
                if key in visible and key not in checkpoints:
                    changed.setdefault(key, visible[key])
    else:
        return dict(saved=False, progress_text="I couldn't place the checkpoint in the saved history. Ask to resume instead.")

    start = (page - 1) * 5
    shown = list(changed.values())[start:start + 5]
    lines = [f"Memory changes since the last visible checkpoint (created {visible[anchor]['created']}), newest first.",
             "Only currently visible records are shown. Access changes are excluded."]
    for row in shown:
        lines.append(record_line(row))
        if row["state"] == "completed":
            result = row.get("result") or "unrated"
            lines.append(f"Outcome ({result}) — {row.get('outcome') or 'Completed'}")
    if not shown:
        lines.append("No more changes on this page." if changed else "No visible memory changes found.")
    if start + len(shown) < len(changed):
        lines.append(f"Ask “What changed since my last checkpoint, page {page + 1}?”")
    report = dict(saved=False, total=len(changed), page=page)
    if compare_sources:
        comparison = compare_sources(anchor)
        report["decision_sources"] = comparison
        if comparison["changes"]:
            lines.append("Recheck these decisions before relying on them. An edit alone doesn't disprove a claim.")
            for change in comparison["changes"]:
                label = "Note" if change["path"].startswith("wiki/") else "Original"
                lines.append(f"{label} {change['change']} — {change['path']}")
                lines.extend("• " + decision for decision in change["decisions"])
        if lost := comparison.get("lost_support"):
            lines.append("Some previously tracked evidence is no longer reachable through visible links. "
                         "Check the citations and access before relying on these decisions.")
            lines.extend("• " + decision for decision in lost)
        if comparison["changes"] or comparison["matched"] or comparison["unchecked"] or lost:
            lines.append(f"Current decision sources only. Matching notes and originals — {comparison['matched']}. "
                         f"Unavailable comparisons — {comparison['unchecked']}. "
                         "A match does not establish that the evidence supports the decision.")
        else:
            lines.append("No linked decision sources to compare. Other files were outside this check.")
    elif any(row["kind"] == "decision" for row in items):
        lines.append("Ask your local assistant to compare original sources. This view covers memory only.")
    return dict(report, progress_text="\n".join(lines))


def wrap_quality_report(samples, items, recent, questions):
    """Report both judgments explicitly. An unrated dimension is always unknown."""
    total = sum(row["kind"] == "checkpoint" for row in items)
    distinct = len({row[1] for rows in samples.values() for row in rows})
    lines = [f"Distinct checkpoints rated — {distinct} of {total} visible."]
    counts = {}
    for metric, question, positive in (
        ("wrap_coverage", "Covered everything important", True),
        ("wrap_relevance", "Contained unnecessary details", False),
    ):
        rows = samples.get(metric, [])
        counts[metric] = len({row[1] for row in rows})
        if not rows:
            lines.append(f"{question} — unknown. No visible ratings.")
            continue
        yes = sum(row[2] == positive for row in rows)
        answer = "yes" if yes == len(rows) else "no" if not yes else "mixed"
        lines.append(f"{question} — {answer} ({yes} of {len(rows)} ratings said yes). "
                     f"Rated {counts[metric]} of {total} visible checkpoints.")
        if metric in recent:
            lines.append(recent[metric]["summary"].removesuffix(" " + PROGRESS_CAUTION))
    lines.extend(questions)
    lines.append("Each question uses the last visible rating per checkpoint per UTC day. "
                 "Repeated ratings across days count again. Unrated answers are unknown.")
    if recent:
        lines.append(PROGRESS_CAUTION)
    return dict(visible_checkpoints=total, distinct_rated=distinct, rated_checkpoints=counts,
                shown_metrics=sorted(samples), remaining_metrics=0, progress_text="\n".join(lines))


def comparison_reports(state, project, items, client, today, *, summary=False):
    """Keep independent comparisons separate even when they refer to the same day and checkpoint."""
    checkpoints = {r["id"]: r for r in items if r["kind"] == "checkpoint" and r.get("created", "") <= str(today)}
    events = [e for e in state.get("feedback", []) if e["project"] == project and e["id"] in checkpoints
              and e["rating"] in ("clients_matched", "clients_scoped", "clients_differed")
              and e["date"] <= str(today) and (not client or client in e["share"])]

    def counts(group):
        ratings = Counter(e["rating"] for e in group)
        return dict(matched=ratings["clients_matched"], permission_differences=ratings["clients_scoped"],
                    unexplained=ratings["clients_differed"], checkpoints=len({e["id"] for e in group}))

    totals = counts(events)
    if summary:
        return totals
    months = defaultdict(list)
    questions = {}
    for event in events:
        months[event["date"][:7]].append(event)
        if event["rating"] == "clients_differed":
            key = event["id"]
            questions[key] = max(questions.get(key, ""), event["date"])
    monthly = {month: counts(months[month]) for month in sorted(months)}

    def describe(row):
        return (f'{row["matched"]} matched, {row["permission_differences"]} differences attributed to permissions, '
                f'{row["unexplained"]} unexplained differences.')

    lines = [f'{len(events)} comparisons across {totals["checkpoints"]} visible checkpoints. ' + describe(totals)
             if events else "No comparisons reported for visible active checkpoints."]
    if len(monthly) > 1:
        lines.extend(f"{month} — {describe(row)}" for month, row in list(monthly.items())[-6:])
    if questions:
        lines.append("Checkpoints with unexplained differences, up to five most recent")
        for key in sorted(questions, key=questions.get, reverse=True)[:5]:
            text = checkpoints[key]["text"]
            lines.append(f'{questions[key]} — ' + (text if len(text) <= 160 else "Open the full checkpoint."))
    lines.extend(["These are voluntary reports. Matching answers can both be wrong. A difference alone cannot prove an access issue.",
                  "Compare the same request and check what each assistant could read. Keep private answers in their original client."])
    return dict(saved=False, comparisons=totals, months=monthly, progress_text="\n".join(lines))


def conflict_reports(state, project, items, client, today, *, summary=False, coverage=None):
    decisions = {r["id"]: r for r in items if r["kind"] == "decision" and r.get("created", "") <= str(today)}
    events = [e for e in state.get("feedback", []) if e["project"] == project and e["id"] in decisions
              and e["rating"] in ("conflict_helped", "conflict_false_alarm", "conflict_missed")
              and e["date"] <= str(today) and (not client or client in e["share"])]
    ratings = Counter(e["rating"] for e in events)
    totals = dict(helpful=ratings["conflict_helped"], false_alarms=ratings["conflict_false_alarm"],
                  missed=ratings["conflict_missed"], decisions=len({e["id"] for e in events}))
    if summary:
        return totals
    lines = [f'Voluntary reports — helpful warnings {totals["helpful"]}, false alarms {totals["false_alarms"]}, '
             f'missed conflicts {totals["missed"]}. Active decisions covered — {totals["decisions"]}.'
             if events else "No reports for visible active decisions."]
    problems = sorted((e for e in events if e["rating"] != "conflict_helped"), key=lambda e: e["date"], reverse=True)
    for event in problems[:5]:
        text = decisions[event["id"]]["text"]
        label = "False alarm" if event["rating"] == "conflict_false_alarm" else "Missed conflict"
        lines.append(f'{event["date"]} — {label} — ' + (text if len(text) <= 160 else "Review the full decision."))
    if len(problems) > 5:
        lines.append(f"Showing five of {len(problems)} reported problems.")
    lines.append("These voluntary reports cannot establish accuracy. Recheck the original statements and their conditions.")
    replay = None
    if coverage and not client:
        _, scores = coverage()
        replay = {k: scores[k] for k in ("known_conflicts", "missed", "non_conflicts", "false_alarms")}
        lines.append("Local pair checks, latest run per set. Sets may overlap.")
        lines.append(f'Known conflicts missed — {replay["missed"]} of {replay["known_conflicts"]}.'
                     if replay["known_conflicts"] else "No known conflicts tested.")
        lines.append(f'Non-conflicting pairs flagged — {replay["false_alarms"]} of {replay["non_conflicts"]}.'
                     if replay["non_conflicts"] else "No non-conflicting pairs tested.")
    else:
        lines.append("Private pair checks are available only in the local review.")
    return dict(saved=False, warning_reports=totals, pair_checks=replay, progress_text="\n".join(lines))


def field_review(state, project, items, records, client, today, coverage, approval_check, check_judgments):
    """Summarize available observations without scoring unobserved work or exporting private labels."""
    active = {r["id"]: r for r in items if r.get("created", "") <= str(today)}
    feedback = [e for e in state.get("feedback", []) if e["project"] == project and e["id"] in active
                and e["rating"] not in ("topic", "reset") and e["date"] <= str(today)
                and (not client or client in e["share"])]
    ratings = Counter(e["rating"] for e in feedback)
    days = defaultdict(set)
    for event in feedback:
        if event["rating"] in RESUME_RATINGS:
            days[event["id"]].add(event["date"])
    kinds = Counter(r["kind"] for r in active.values())
    trials = Counter(r.get("result") for r in records if r["kind"] == "experience" and r.get("tests_draft")
                     and r["state"] == "completed" and r.get("closed", "") <= str(today))
    evaluation = challenges = claims = None
    if coverage and not client:
        evaluation, challenges = coverage()
        reviews = [(active[key], v) for key, v in state.get("claim_reviews", {}).items()
                   if key in active and active[key]["kind"] == "claim" and v["date"] <= str(today)]
        reviews.sort(key=lambda pair: pair[1]["date"], reverse=True)
        checks = check_judgments(reviews) if check_judgments else Counter(unchecked=len(reviews))
        claims = dict(active=kinds["claim"], judgments=len(reviews), unreviewed=kinds["claim"] - len(reviews),
                      unchanged=checks["unchanged"], changed=checks["changed"], missing=checks["missing"],
                      unchecked=checks["unchecked"], supported=checks["supports"], opposed=checks["opposes"],
                      insufficient=checks["insufficient"])

    rows = {}
    lines = ["Improvement is unknown from these counts alone. They describe visible reports and records."]
    if evaluation is None:
        lines.append("Evaluation results and saved claim judgments are private. Review them locally.")
    elif evaluation.get("runs"):
        lines.append("Evaluation results are available locally for this project.")
    else:
        lines.append("No evaluation runs recorded for this project.")
    if not feedback:
        lines.append("No reports on currently visible active items.")

    def add(area, title, counts, check):
        rows[area] = dict(counts=counts, next_check=check)
        detail = "Local review only" if counts is None else ", ".join(
            f'{value} {name.replace("_", " ")}' for name, value in counts.items())
        lines.append(f"{title} — {detail}. {check}")

    add("context", "Context", dict(helpful_passages=ratings["passage_helped"], unhelpful_passages=ratings["passage_missed"],
                                   forgotten_corrections=ratings["forgotten"]),
        "After a break, compare the handoff with the facts you needed.")
    add("lifecycle", "Resuming work", dict(resumed_without_repeating=ratings["resumed"], repeated=ratings["repeated"],
                                          rated_checkpoints=len(days), checkpoints_on_multiple_days=sum(len(d) > 1 for d in days.values())),
        "Try resuming in another client and report any repeated explanation.")
    add("distillation", "Wrap-ups", dict(complete=ratings["wrap_complete"], omissions=ratings["wrap_missed"],
                                         extras=ratings["wrap_extra"], focused=ratings["wrap_focused"]),
        "Compare the proposed memories with your own shortlist.")
    add("proposals", "Approvals", dict(active_revisions=sum(bool(r.get("supersedes")) for r in active.values()),
                                       linked_checkpoints=sum(bool(r.get("summary_ids")) for r in active.values())),
        "Ask locally “Did my last approval save correctly?” and compare the review numbers.")
    if approval_check and not client:
        status = approval_check()["approval_status"]
        rows["proposals"]["approval_status"] = status
        lines.append("Latest local receipt — " + {
            "unavailable": "no checkable receipt.",
            "unchanged": "stored records match.",
            "project_changed": "reviewed records match, other project records changed.",
            "changed": "reviewed records or approval details differ. Check later edits.",
        }[status])
    comparisons = comparison_reports(state, project, items, client, today, summary=True)
    add("clients", "Client consistency", comparisons,
        "Repeat the same request in two clients and check each answer against its permissions.")
    add("claims", "Claim judgments", claims,
        "Only unchanged claims and originals contribute verdicts. Check support independently."
        if claims is not None else "Review saved judgments and original passages locally.")
    warnings = conflict_reports(state, project, items, client, today, summary=True)
    add("challenges", "Contradiction checks", challenges,
        "Human ratings and automatic pair checks use the latest run per set.")
    rows["challenges"]["warning_reports"] = warnings
    lines.append(f'Voluntary reports — {warnings["helpful"]} helpful warnings, {warnings["false_alarms"]} false alarms, '
                 f'{warnings["missed"]} missed conflicts. Ask “How reliable are my conflict warnings?”')
    add("resurfacing", "Reminders", {k: ratings[k] for k in ("early", "on_time", "late", "missed")},
        "Ask “How is my reminder timing?” and check for missed opportunities.")
    add("learning", "Learning", dict(reused=ratings["reused"], reuse_problems=ratings["not_reusable"],
                                     trials_passed=trials["pass"], trials_failed=trials["fail"]),
        "Test an approved procedure on a different task and compare outcomes.")
    review_set = evaluation.pop("review_set", None) if evaluation else None
    add("evaluation", "Evaluation", evaluation,
        "Repeat the same cases over time and compare scores with your actual results.")
    if evaluation and "paired_answer_ratings" in evaluation:
        lines.append("Answer ratings cover support and citation validity in the latest run of each set. "
                     "A single rating cannot establish both. Older sets may lack paired counts.")
    if claims and claims["unchecked"]:
        lines.append("Some originals could not be checked within the overview limits. "
                     "The local comparison checks up to 16 distinct files of up to 8 MiB each, newest reviews first.")
    if claims and (claims["changed"] or claims["missing"]):
        focus = "Some judgments need rechecking. Ask “Which quotes need review?” locally."
    elif claims and (claims["opposed"] or claims["insufficient"]):
        focus = "Some saved judgments question the evidence. Ask “Which quotes need review?” locally."
    elif claims and claims["unchecked"]:
        focus = "Some judgments are unchecked. Review their original sources locally before relying on them."
    elif challenges and (challenges.get("missed") or challenges.get("false_alarms")):
        focus = "Check the local replay for missed conflicts and false alarms."
    elif warnings["missed"] or warnings["false_alarms"]:
        focus = "You reported problems with warnings. Ask “How reliable are my conflict warnings?”"
    elif challenges and challenges["rated_cases"] > challenges["detected"]:
        focus = "Some labeled conflicts were missed. Review the affected case sets locally."
    elif review_set:
        reason = ("Fewer answers passed a support or citation check than in the previous run."
                  if evaluation["sets_with_rating_declines"] else "Some answers failed a support or citation check.")
        focus = f"{reason} Ask “Show my evaluation results for set {review_set}.”"
    elif comparisons["unexplained"]:
        focus = "You reported unexplained differences. Ask “How consistent are my assistants?”"
    elif ratings["wrap_missed"] or ratings["wrap_extra"]:
        focus = "Your reports include omissions or extra details. Ask “How good are my wrap-ups?”"
    elif ratings["late"] or ratings["early"] or ratings["missed"]:
        focus = "Your reports include timing problems. Ask “How is my reminder timing?”"
    elif trials["fail"]:
        focus = "Some trials failed. Ask “How did the trials go?”"
    elif any(len(d) > 1 for d in days.values()):
        focus = "You have repeated observations. Ask “How am I improving?” to compare results."
    else:
        focus = "At the next handoff, check what you had to repeat and what was missing."
    lines.insert(2, "Suggested next check — " + focus)
    lines.append("Repeated reports count separately. Visibility changes can change these totals.")
    return dict(saved=False, field_review=rows, suggested_check=focus, progress_text="\n".join(lines))


def progress_report(state, project, items, records, rating="", key="", client=None, *, today=None, compare_sources=None,
                    coverage=None, approval_check=None, check_judgments=None):
    # Clients may send the original question directly to the progress tool.
    if rating and "=" not in rating:
        request = progress_request(" ".join(rating.casefold().split()))
        if request:
            rating = request[1]
    if rating == "conflict_reports":
        return conflict_reports(state, project, items, client, today or datetime.now(UTC).date(), coverage=coverage)
    if rating == "clarify_comparison":
        message = ("Did permissions explain the difference for the same request? "
                   "You can say “The answers differed because of permissions” or "
                   "“My assistants disagreed unexpectedly.” No need to paste either answer. Nothing saved.")
        return dict(preview=True, saved=False, prompt=message, progress_text=message)
    if rating == "approval_check" or rating.startswith("check_choices="):
        if approval_check and not client:
            receipt = approval_check()
            if rating == "approval_check":
                return receipt
            selection = rating.partition("=")[2]
            return compare_choices(receipt, "" if selection and key else selection or key)
        return dict(saved=False, local_required=True,
                    progress_text="Ask the local assistant to check the last approval. Receipts are private.")
    if rating == "client_comparisons":
        return comparison_reports(state, project, items, client, today or datetime.now(UTC).date())
    if rating == "field_review":
        return field_review(state, project, items, records, client, today or datetime.now(UTC).date(), coverage,
                            approval_check, check_judgments)
    if changes := re.fullmatch(r"checkpoint_changes=([1-9][0-9]{0,5})", rating):
        return checkpoint_changes(state, project, items, records, int(changes[1]), compare_sources)
    if rating.startswith(("outcomes=", "wins=", "misses=", "rating_checks=")):
        mode, topic = rating.split("=", 1)
        return decision_retrospective(records, " ".join(topic.casefold().split()), mode)
    if pending := re.fullmatch(r"pending_(all|decision|trial)_(all|open|due|unrated)_([1-9][0-9]{0,5})=(.*)", rating):
        scope, mode, page, topic = pending.groups()
        return pending_outcomes(records, " ".join(topic.casefold().split()), today or datetime.now(UTC).date(),
                                scope, mode, int(page), [client] if client else [])
    if rating.startswith(("open_forecasts=", "due_forecasts=")):
        mode, topic = rating.split("=", 1)
        return open_forecasts(items, " ".join(topic.casefold().split()), today or datetime.now(UTC).date(),
                              mode == "due_forecasts")
    if rating.startswith(("trend=", "impact=")):
        mode, topic = rating.split("=", 1)
        topic = " ".join(topic.casefold().split())
        return forecast_trend(forecast_decisions(records, topic), focus_topic=topic, sensitivity=mode == "impact")
    if rating.startswith("forecasts="):
        return forecast_review(records, " ".join(rating[10:].casefold().split()))
    if rating.startswith("adoption="):
        return adoption_history(state.get("audit", []), project, items, records,
                                " ".join(rating[9:].casefold().split()), client)
    if rating.startswith("trials="):
        return trial_history(records, rating[7:].strip().casefold(), None if client else state.get("initial_outcomes"))
    duration = re.match(r"^(duration|setbacks)([3-9]|1[0-2])=", rating)
    sustained = duration or rating.startswith(("sustained=", "current_gains="))
    difficulty = re.fullmatch(r"reuse_(lesson|procedure)_(changed|all)_([1-9][0-9]{0,5})=(.*)", rating)
    research = rating.startswith("research=")
    resume_speed = rating.startswith("resume_speed=")
    wrap_quality = rating == "wrap_quality="
    overview = wrap_quality or rating.startswith(("full_progress=", "improvements=", "declines="))
    followups = rating.startswith("followups=")
    cards = {r["id"]: r for r in items if r["kind"] == "card"}
    if rating.startswith("topic=") and not rating[6:].strip():
        raise ValueError("Choose a progress topic")
    topic = " ".join(rating.partition("=")[2].casefold().split())
    if topic and (difficulty or overview or research or resume_speed or sustained or followups or rating.startswith("topic=")):
        records = [row for row in records if " ".join(row.get("topic", "").casefold().split()) == topic]
        allowed = {row["id"] for row in records}
        items = [row for row in items if row["id"] in allowed]
    elif rating and not (difficulty or sustained or followups or research or resume_speed or overview):
        return reflection_preview(items, rating, key)
    visible = {r["id"]: r for r in items}
    samples = defaultdict(list)
    if attempts := recall_samples(items):
        samples["recall"] = attempts
    for row in records:
        if row["state"] != "completed" or row.get("result") not in ("pass", "fail") or not row.get("closed"):
            continue
        if row["kind"] == "decision":
            samples["decisions"].append((row["closed"], row["id"], row["result"] == "pass", row.get("confidence")))
        elif row["kind"] == "experience" and row.get("tests_draft"):
            samples["linked_trials"].append((row["closed"], row["id"], row["result"] == "pass", None))

    # A changed answer on the same UTC day replaces the prior answer in the visible sample.
    latest = {}
    pair_ids = {}
    for event in state.get("feedback", []):
        row = visible.get(event["id"])
        if (event["project"] == project and row and reflection_target(row, event["rating"])
                and (not client or client in event["share"])):
            metric, success, _, _ = SELF_REPORTS[event["rating"]]
            if metric in (CLIENT_COMPARISON, CONFLICT_WARNING):
                # Comparisons and warning reports have no binary success value.
                continue
            if metric in TIME_METRICS:
                success = event["minutes"] * (-1 if event["rating"] == "research_cost" else 1)
            latest[metric, event["date"], event["id"]] = success
            if resume_speed and metric in ("resume_minutes", "resume_without_repetition"):
                pair_ids[metric, event["date"], event["id"]] = event.get("pair")
    for (metric, day, item), success in latest.items():
        samples[metric].append((day, item, success, None))

    if wrap_quality:
        samples = {k: v for k, v in samples.items() if k in ("wrap_coverage", "wrap_relevance")}
    if difficulty:
        return reuse_issues(samples["lesson_reuse"], visible, difficulty[1], difficulty[2], int(difficulty[3]),
                            today or datetime.now(UTC).date())
    if resume_speed:
        together = {(day, key) for (metric, day, key), pair in pair_ids.items()
                    if metric == "resume_minutes" and pair and pair == pair_ids.get(("resume_without_repetition", day, key))}
        return resume_speed_report(samples, today or datetime.now(UTC).date(), together)
    if research:
        return research_report(samples[RESEARCH_TIME])
    if followups:
        return gain_followups(samples, visible, cards, today or datetime.now(UTC).date())
    if duration or rating.startswith("current_gains="):
        today = today or datetime.now(UTC).date()
        options = dict(months=int(duration[2]), visible=visible, setbacks=duration[1] == "setbacks") if duration else {}
        return sustained_progress({k: [r for r in rows if r[0] <= str(today)] for k, rows in samples.items()}, today, **options)
    if sustained:
        return sustained_progress(samples)
    months = defaultdict(lambda: defaultdict(list))
    for metric, rows in samples.items():
        for sample in rows:
            months[sample[0][:7]][metric].append(sample)
    questions = []
    if any(not r[2] for r in samples.get("decisions", [])):
        questions.append("Which assumption in a failed decision should you test next?")
    if any(not r[2] for r in samples.get("recall", [])):
        questions.append("Which missed concept could you explain in your own words?")
    if any(not r[2] for r in samples.get("resume_without_repetition", [])):
        questions.append("What detail would have saved you from repeating yourself?")
    if wrap_quality:
        for metric, rows in samples.items():
            latest_month = max(row[0][:7] for row in rows)
            if any(not row[2] and row[0][:7] == latest_month for row in rows):
                questions.append(REVIEW_PROMPTS[metric])
    elif not questions:
        questions.append("Which lesson have you tried on a different task?")
    today = today or datetime.now(UTC).date()
    ready = {key for key, card in cards.items() if practice_ready(card, cards, today)}
    recent = {metric: change for metric, rows in samples.items()
              if (change := recent_comparison(metric, rows, ready)) is not None}
    review = [dict(metric=metric, declined=change["declined"], paired=change["paired"],
                   question=REVIEW_PROMPTS[metric]) for metric, change in recent.items()
              if change.get("declined") and metric in REVIEW_PROMPTS and change.get("ready_for_practice", True)]
    brief = (wrap_quality_report(samples, items, recent, questions) if wrap_quality
             else progress_brief(samples, recent, rating))
    if "decisions" in brief["shown_metrics"]:
        brief["progress_text"] += rating_caution(r for r in records if r["kind"] == "decision"
                                                 and r["state"] == "completed" and r.get("closed"))
    return dict(**summarize_progress(samples), **brief, matched_changes=paired_changes(samples),
                recent_changes=recent, review_next=review,
                months={month: summarize_progress(months[month]) for month in sorted(months)},
                questions=questions, basis="Visible dated records only. Missing observations are unknown. "
                "Recent comparisons use each measure's last two observed months. Matched scores give "
                "each repeated item equal weight. Overall scores include all observations. "
                "Participation and access can change. These results cannot establish what caused a change.")
