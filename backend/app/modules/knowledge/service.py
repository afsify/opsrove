import os
import re

from ...core.db import check

FILE = int(os.getenv("OPS_FILE", 65536))
COUNT = int(os.getenv("OPS_COUNT", 20))
TOTAL = int(os.getenv("OPS_TOTAL", 524288))


def upload(a, name, raw):
    a.require("docs", 2)
    check(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,70}\.(txt|md)", name, re.IGNORECASE),
        422,
        "Use a simple .txt or .md name",
    )
    check(0 < len(raw) <= FILE, 413, "File size outside limit")
    try:
        body = raw.decode("utf8")
    except UnicodeError:
        check(False, 422, "Expected UTF-8")
    check(
        body.strip() and all(ch.isprintable() or ch in "\r\n\t" for ch in body),
        422,
        "Empty or binary text",
    )
    c, o = a.c, a.o
    r = c.execute(
        "select count(*) n,coalesce(sum(octet_length(body)),0) size from documents where org=%s",
        (o,),
    ).fetchone()
    check(
        r["n"] < COUNT and r["size"] + len(raw) <= TOTAL,
        413,
        "Organization quota exceeded",
    )
    doc = c.execute(
        "insert into documents(org,name,body) values(%s,%s,%s) returning id",
        (o, name, body),
    ).fetchone()
    section = "Main"
    rows = []
    for n, line in enumerate(body.splitlines(), 1):
        if line.startswith("#"):
            section = line.strip("# ") or "Main"
            check(len(section) <= 180, 422, "Section heading too long")
        if line.strip():
            rows.append((o, doc["id"], section, n, n, line))
    with c.cursor() as cur:
        cur.executemany(
            "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
            rows,
        )
    return doc


source_columns = (
    "p.id as passage,p.doc,p.quote,p.first_line,p.last_line,p.section,d.version,d.name"
)
source_join = " from passages p join documents d on (d.org,d.id)=(p.org,p.doc) "
source = "select " + source_columns + source_join


def citation_evidence(c, org, citation_id, include_context):
    columns = source_columns + (",d.body" if include_context else "")
    row = one(
        c.execute(
            "select "
            + columns
            + source_join
            + "join citations x on (x.org,x.passage)=(p.org,p.id) where p.org=%s and x.id=%s",
            (org, citation_id),
        ).fetchone()
    )
    if include_context:
        lines = row.pop("body").splitlines()
        first, last = row["first_line"], row["last_line"]
        check(
            1 <= first <= last <= len(lines)
            and "\n".join(lines[first - 1 : last]) == row["quote"],
            404,
            "Unavailable",
        )
        row["context"] = [
            {"line": number, "text": lines[number - 1]}
            for number in range(max(1, first - 3), min(len(lines), last + 3) + 1)
        ]
    return row


def one(row):
    check(row, 404, "Unavailable")
    return row


# Full-question patterns keep qualifiers, negation and suggested values outside
# this fallback. The field still has to match one explicit, unambiguous source.
PARAPHRASE_FIELDS = (
    (r"when (?:can|may|do) guests check in\?", "check-in time"),
    (r"when (?:must guests|do guests need to) check out\?", "check-out time"),
    (r"how long (?:do|should) we keep lost property\?", "lost-property retention"),
    (
        r"how soon (?:do|should) we escalate maintenance issues?\?",
        "maintenance escalation",
    ),
    (
        r"how often (?:does|should) housekeeping inspect rooms\?",
        "housekeeping inspection interval",
    ),
)


def question_field(question):
    question = question.strip()
    field_pattern = r"([a-z][a-z0-9 -]{1,60})"
    for pattern in (
        rf"what is (?:the )?{field_pattern}\?",
        rf"can you tell me what the {field_pattern} is\?",
    ):
        match = re.fullmatch(pattern, question, re.IGNORECASE | re.ASCII)
        if match:
            return match[1].lower()
    for pattern, field in PARAPHRASE_FIELDS:
        if re.fullmatch(pattern, question, re.IGNORECASE | re.ASCII):
            return field
    # A role-specific natural question with an exact literal subject can map
    # to the already qualified responsible-role relation. Do not interpret
    # "who" as a person, or infer a role from general instructions.
    role = re.fullmatch(
        r"which role is responsible for the ([a-z][a-z0-9]*(?:[ -][a-z0-9]+)*)\?",
        question, re.IGNORECASE | re.ASCII,
    )
    if role:
        subject = role[1].lower()
        if (len(subject) <= 44 and not subject.endswith(" responsible role")
                and not excluded_form_context(subject)):
            return f"{subject} responsible role"
    deadline = explicit_clock_due_field(question)
    if deadline is not None:
        return deadline
    capacity = explicit_capacity_question(question)
    if capacity:
        return capacity[0]
    return explicit_inspection_interval_field(question)


def explicit_inspection_interval_field(question):
    # Only a literal subject and explicitly asked inspection frequency.
    # Do not infer cadence from retention, start time or general instructions.
    result = re.fullmatch(
        r"how often should the ([a-z][a-z0-9]*(?:[ -][a-z0-9]+)*) be inspected\?",
        question.strip(), re.IGNORECASE | re.ASCII,
    )
    if result:
        subject = result[1].lower()
        if (len(subject) <= 41 and not subject.endswith(" inspection interval")
                and not excluded_form_context(subject)):
            return f"{subject} inspection interval"
    return None


def explicit_capacity_question(question):
    # The question explicitly names a physical count unit and exact subject.
    # Do not infer capacity from a separate limit or convert measurement units.
    result = re.fullmatch(
        r"how many (badges|items|packages|boxes) can the ([a-z][a-z0-9]*(?:[ -][a-z0-9]+)*) hold\?",
        question.strip(), re.IGNORECASE | re.ASCII,
    )
    if result:
        unit, subject = result[1].lower(), result[2].lower()
        if (len(subject) <= 51 and not subject.endswith((" capacity", " limit"))
                and not excluded_form_context(subject)):
            return f"{subject} capacity", unit
    return None


def explicit_clock_due_field(question):
    # Only an explicit clock-time due question maps to a literal deadline
    # field. Do not infer a task name, a date, or a relative time.
    deadline = re.fullmatch(
        r"by what time is the ([a-z][a-z0-9]*(?:[ -][a-z0-9]+)*) due\?",
        question.strip(), re.IGNORECASE | re.ASCII,
    )
    if deadline:
        subject = deadline[1].lower()
        if (len(subject) <= 51 and not subject.endswith(" deadline")
                and not excluded_form_context(subject)):
            return f"{subject} deadline"
    return None


SUGGESTION_PASSAGE_LIMIT = 4096
SUGGESTION_CANDIDATE_LIMIT = 32
SUGGESTION_LIMIT = 6
NARRATIVE_DURATION_VALUE = r"(1 (?:day|hour|minute)|(?:[2-9]|[1-9][0-9]+) (?:days|hours|minutes))"
NARRATIVE_DURATION = re.compile(
    r"The ((?i:[a-z][a-z0-9 -]{0,40} inspection interval"
    r"|[a-z][a-z0-9 -]{0,43} retention period))"
    rf" is {NARRATIVE_DURATION_VALUE}\.",
    re.ASCII,
)
DURATION_QUALIFIER = re.compile(
    r"\b(?:no|not|never|if|unless|except|exceptions?|conditional|temporary|previous"
    r"|superseded|deprecated|old|expired|draft|obsolete|example|proposed|archived)\b",
    re.IGNORECASE | re.ASCII,
)
NARRATIVE_COUNT = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* (?:limit|capacity)))"
    r" is (1 (?:badge|item|package|box|visitor)"
    r"|(?:[2-9]|[1-9][0-9]+) (?:badges|items|packages|boxes|visitors))\.",
    re.ASCII,
)
COUNT_EXCLUSION = re.compile(
    r"\b(?:and|or|approx(?:imate(?:ly)?)?|estimated?|backup|alternate|variable"
    r"|safety|safe|emergency|fire|evacuation|medical|clinical|patient|dos(?:e|age)"
    r"|medication|drug|toxic|hazard(?:ous)?|exposure)\b",
    re.IGNORECASE | re.ASCII,
)


NARRATIVE_ROLE = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* responsible role))"
    r" is the (shift manager|operations coordinator|inventory clerk|front desk supervisor"
    r"|housekeeping supervisor|team lead)\.",
    re.ASCII,
)
ROLE_EXCLUSION = re.compile(r"\b(?:acting|secondary|relief|substitute|alternatives?)\b", re.I | re.ASCII)


def excluded_role_context(text):
    return (
        DURATION_QUALIFIER.search(text)
        or COUNT_EXCLUSION.search(text)
        or ROLE_EXCLUSION.search(text)
    )


REQUIRED_FORM = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* required form))"
    r" is (FORM-[0-9]{3,6})\.",
    re.ASCII,
)
FORM_EXCLUSION = re.compile(
    r"\b(?:access|security|credential[s]?|password[s]?|passcode[s]?|pin|legal|law|court"
    r"|compliance|consent|identity|personal|confidential|privacy|license|authentication)\b",
    re.IGNORECASE | re.ASCII,
)


def excluded_form_context(text):
    return excluded_role_context(text) or FORM_EXCLUSION.search(text)


ESCALATION_ROLE = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* escalation role))"
    r" is ((?i:duty manager|shift manager|operations coordinator|front desk supervisor"
    r"|housekeeping supervisor|team lead))\.",
    re.ASCII,
)


ESCALATION_WINDOW = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* escalation window))"
    rf" is {NARRATIVE_DURATION_VALUE}\.",
    re.ASCII,
)


# A prerequisite is an explicitly named completed routine check/review/count,
# not a conditional instruction, authorization decision or inferred dependency.
NARRATIVE_PREREQUISITE = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* prerequisite))"
    r" is completion of the ((?i:(?=[a-z0-9 -]{1,48}\.)[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* (?:check|review|count)))\.",
    re.ASCII,
)
PREREQUISITE_EXCLUSION = re.compile(
    r"\b(?:approval|approved|authori[sz](?:e|ed|ation)|permit|clearance|verification|"
    r"inspection|certif(?:y|ied|ication)|permission|payment|financial|finance|"
    r"emergency|incident|mandatory|optional|alternative|before|after|until|when|"
    r"without|must|should|may|can|pending|partial|failed|incomplete|waived|exempt|"
    r"skip|skipped|override|either|both|all|any|none|only)\b",
    re.IGNORECASE | re.ASCII,
)


def excluded_prerequisite_context(text):
    return excluded_form_context(text) or PREREQUISITE_EXCLUSION.search(text)


# A required acknowledgement names an explicit routine record entry. It is
# neither an approval role nor proof that acknowledgement has taken place.
REQUIRED_ACKNOWLEDGEMENT = re.compile(
    r"The ((?i:(?=[a-z0-9 -]{1,61} is )[a-z][a-z0-9]*(?:[ -][a-z0-9]+)* required acknowledgement))"
    r" is ((?i:a handover log entry|a shift log entry|an inventory checklist entry"
    r"|a delivery checklist entry))\.",
    re.ASCII,
)
ACKNOWLEDGEMENT_EXCLUSION = re.compile(
    r"\b(?:sign(?:ature|ed|ing)?|signature[s]?|signoff|signed-off|"
    r"attest(?:ation|ed)?|receipt|acceptance|approval|acknowledged|employee|customer|"
    r"contract|invoice|tax|insurance|bank|audit|regulatory|consent|identity)\b",
    re.IGNORECASE | re.ASCII,
)


def excluded_acknowledgement_context(text):
    return excluded_prerequisite_context(text) or ACKNOWLEDGEMENT_EXCLUSION.search(text)


def evidence_parts(quote):
    # A complete deadline or start-time sentence, with its literal field label.
    # Clock range and evidence uniqueness remain the resolver's responsibility.
    sentence = re.fullmatch(
        r"The ((?i:[a-z][a-z0-9 -]{0,51} deadline|[a-z][a-z0-9 -]{0,49} start time))"
        r" is ([0-9]{2}:[0-9]{2})\.",
        quote,
        flags=re.ASCII,
    )
    if sentence:
        return sentence[1].lower(), sentence[2]

    duration = NARRATIVE_DURATION.fullmatch(quote)
    if duration and not DURATION_QUALIFIER.search(duration[1]):
        return duration[1].lower(), duration[2]

    count = NARRATIVE_COUNT.fullmatch(quote)
    if count and not (DURATION_QUALIFIER.search(count[1]) or COUNT_EXCLUSION.search(count[1])):
        return count[1].lower(), count[2]

    role = NARRATIVE_ROLE.fullmatch(quote)
    if role and not excluded_role_context(role[1]):
        return role[1].lower(), role[2]

    form = REQUIRED_FORM.fullmatch(quote)
    if form and not excluded_form_context(form[1]):
        return form[1].lower(), form[2]

    escalation = ESCALATION_ROLE.fullmatch(quote)
    if escalation and not excluded_form_context(escalation[1]):
        return escalation[1].lower(), escalation[2]

    window = ESCALATION_WINDOW.fullmatch(quote)
    if window and not excluded_form_context(window[1]):
        return window[1].lower(), window[2]

    prerequisite = NARRATIVE_PREREQUISITE.fullmatch(quote)
    if prerequisite and not (excluded_prerequisite_context(prerequisite[1])
                             or excluded_prerequisite_context(prerequisite[2])):
        return prerequisite[1].lower(), prerequisite[2]

    acknowledgement = REQUIRED_ACKNOWLEDGEMENT.fullmatch(quote)
    if acknowledgement and not excluded_acknowledgement_context(acknowledgement[1]):
        return acknowledgement[1].lower(), acknowledgement[2]

    # Allow one list marker with ordinary spacing before a complete bold label.
    # Only the parsing copy changes. Citations use the original quote.
    list_prefix = r"(?: {0,3}(?:[-+*]|[0-9]{1,9}[.)]) {1,4})?"
    line = re.sub(
        rf"^{list_prefix}\*\*([a-z][a-z0-9 -]{{1,60}}):\*\*(?=[ \t])",
        r"\1:",
        quote,
        flags=re.IGNORECASE | re.ASCII,
    )
    line = re.sub(
        rf"^{list_prefix}\*\*([a-z][a-z0-9 -]{{1,60}})\*\*:(?=[ \t])",
        r"\1:",
        line,
        flags=re.IGNORECASE | re.ASCII,
    )
    key, _, value = line.partition(":")
    key = re.sub(r"^ {0,3}(?:[-+*]|[0-9]{1,9}[.)])[ \t]+", "", key)
    return key.strip().lower(), value.strip()


def supported_passage(field, rows, *, clock_due=False, capacity_unit=None, inspection_interval=False):
    """Resolve exact evidence without writing a citation or recording an ask."""
    matches = [r for r in rows if field in " ".join(r["quote"].lower().split())]
    if len(matches) != 1:
        return None
    row = matches[0]
    key, value = evidence_parts(row["quote"])
    if key != field or re.search(
        r"\b(old|expired|draft|obsolete|example|proposed|archived)\b",
        row["section"],
        re.IGNORECASE,
    ):
        return None
    if ":" not in row["quote"] and DURATION_QUALIFIER.search(row["section"]):
        return None
    # A natural inspection-frequency question needs a specifically typed
    # positive duration in days/hours/minutes, not a clock, generic number or
    # retention field. Preserve the canonical structured duration contract.
    if inspection_interval:
        return row if (field.endswith(" inspection interval")
                       and re.fullmatch(rf"{NARRATIVE_DURATION_VALUE}\.?", value, re.ASCII)
                       and not excluded_form_context(field)
                       and not excluded_form_context(row["section"])) else None
    # A natural physical-capacity question demands both an explicit capacity
    # sentence and its requested unit. No structured clock/duration fallback,
    # count conversion, visitor occupancy inference or partial unit match.
    if capacity_unit is not None:
        units = {"badges": ("badge", "badges"), "items": ("item", "items"),
                 "packages": ("package", "packages"), "boxes": ("box", "boxes")}
        count = NARRATIVE_COUNT.fullmatch(row["quote"])
        return row if (count and field.endswith(" capacity")
                       and capacity_unit in units
                       and count[2].rsplit(" ", 1)[-1] in units[capacity_unit]
                       and not excluded_form_context(field)
                       and not excluded_form_context(row["section"])) else None
    # Counts are admitted only through the complete sentence grammar.
    # The structured value allowlist below remains specific to clocks and durations.
    if NARRATIVE_COUNT.fullmatch(row["quote"]):
        return None if COUNT_EXCLUSION.search(row["section"]) else row
    if NARRATIVE_ROLE.fullmatch(row["quote"]):
        return None if excluded_role_context(row["section"]) else row
    if REQUIRED_FORM.fullmatch(row["quote"]):
        return None if excluded_form_context(row["section"]) else row
    if ESCALATION_ROLE.fullmatch(row["quote"]):
        return None if excluded_form_context(row["section"]) else row
    if ESCALATION_WINDOW.fullmatch(row["quote"]):
        return None if excluded_form_context(row["section"]) else row
    if NARRATIVE_PREREQUISITE.fullmatch(row["quote"]):
        return None if excluded_prerequisite_context(row["section"]) else row
    if REQUIRED_ACKNOWLEDGEMENT.fullmatch(row["quote"]):
        return None if excluded_acknowledgement_context(row["section"]) else row
    # A responsible-role question must never inherit the generic structured
    # clock/duration allowlist (e.g. a time mislabelled as a role).
    if field.endswith((" responsible role", " prerequisite", " required acknowledgement")):
        return None
    clock = re.fullmatch(
        r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?: IST)?\.?"
        r"|(?:0?[1-9]|1[0-2]):[0-5][0-9] (?i:am|pm)\.?",
        value,
    )
    # Explicit clock-time due questions must not inherit the generic duration
    # fallback or accept qualified/exceptional time values. Preserve existing
    # canonical structured deadline lookups, which can specify a duration.
    if clock_due:
        return row if clock and field.endswith(" deadline") and not (
            excluded_form_context(field) or excluded_form_context(row["section"])
        ) else None
    if not (clock or re.fullmatch(r"\d+ (?:days?|hours?|minutes?)\.?", value)):
        return None
    return row


def suggestions(a, doc_id=None):
    a.require("qa", 2)
    a.require("docs", 1)
    if doc_id is not None:
        document = one(
            a.c.execute(
                "select body from documents where org=%s and id=%s", (a.o, doc_id)
            ).fetchone()
        )
        lines = document["body"].splitlines()
    rows = a.c.execute(
        source + "where p.org=%s order by p.doc, p.first_line, p.id limit %s",
        (a.o, SUGGESTION_PASSAGE_LIMIT + 1),
    ).fetchall()
    # Never validate against an incomplete corpus that could hide a conflict.
    if len(rows) > SUGGESTION_PASSAGE_LIMIT:
        return []
    seen = set()
    questions = []
    for row in rows:
        if doc_id is not None and row["doc"] != doc_id:
            continue
        field, value = evidence_parts(row["quote"])
        if ":" not in row["quote"] and not value:
            continue
        question = f"What is the {field}?"
        if field in seen or question_field(question) != field:
            continue
        seen.add(field)
        evidence = supported_passage(field, rows)
        if evidence is not None and (
            doc_id is None
            or (
                evidence["doc"] == doc_id
                and 1 <= evidence["first_line"] <= evidence["last_line"] <= len(lines)
                and "\n".join(lines[evidence["first_line"] - 1 : evidence["last_line"]])
                == evidence["quote"]
            )
        ):
            questions.append(question)
        if (
            len(questions) == SUGGESTION_LIMIT
            or len(seen) == SUGGESTION_CANDIDATE_LIMIT
        ):
            break
    return questions


PASSAGE_SEARCH_LIMIT = 20
PASSAGE_SEARCH_QUERY_LIMIT = 120
TOKEN_PASSAGE_QUERY_LIMIT = 96
TOKEN_PASSAGE_SCOPE_LIMIT = 4096
TOKEN_PASSAGE_OPERATORS = {"and", "or", "not", "no", "never", "without", "except", "but", "exclude", "excluding"}


def passage_search(a, target, doc_id=None, target_also=None, match_any=False):
    a.require("docs", 1)
    query = target.strip()
    check(
        bool(query) and len(target) <= PASSAGE_SEARCH_QUERY_LIMIT and target.isprintable(),
        422,
        "Use 1 to 120 printable characters for passage search",
    )
    check(not match_any or target_also is not None, 422, "Provide two phrases to match either")
    where = "where p.org=%s and strpos(lower(p.quote), lower(%s::text)) > 0 "
    params = (a.o, query)
    if target_also is not None:
        also = target_also.strip()
        check(
            bool(also) and len(target_also) <= PASSAGE_SEARCH_QUERY_LIMIT and target_also.isprintable(),
            422,
            "Use 1 to 120 printable characters for additional passage text",
        )
        # The user explicitly chooses intersection (default) or alternatives.
        # Both predicates remain parameterized and inside the tenant predicate.
        # This discovers literal source text, never inferred meaning.
        if match_any:
            where = ("where p.org=%s and (strpos(lower(p.quote), lower(%s::text)) > 0 "
                     "or strpos(lower(p.quote), lower(%s::text)) > 0) ")
        else:
            where += "and strpos(lower(p.quote), lower(%s::text)) > 0 "
        params += (also,)
    if doc_id is not None:
        check(type(doc_id) is int and 0 < doc_id < 2**53, 422, "Invalid passage search document")
        # The same tenant-bound transaction and document permission apply to the
        # explicit scope. Foreign, deleted and unknown IDs are indistinguishable.
        one(a.c.execute("select id from documents where org=%s and id=%s", (a.o, doc_id)).fetchone())
        where += "and p.doc=%s "
        params += (doc_id,)
    rows = a.c.execute(
        source + where + "order by p.doc, p.first_line, p.id limit %s",
        params + (PASSAGE_SEARCH_LIMIT + 1,),
    ).fetchall()
    return {"matches": rows[:PASSAGE_SEARCH_LIMIT], "truncated": len(rows) > PASSAGE_SEARCH_LIMIT}


def passage_token_search(a, target, doc_id=None, *, literal_options=False):
    a.require("docs", 1)
    check(not literal_options, 422, "Token search does not accept literal phrase options")
    tokens = target.lower().split(" ")
    tokens = [token for token in tokens if token]
    check(
        len(target) <= TOKEN_PASSAGE_QUERY_LIMIT
        and 1 <= len(tokens) <= 6
        and target.isascii()
        and all(re.fullmatch(r"[a-z0-9]{2,24}", token) and token not in TOKEN_PASSAGE_OPERATORS
                for token in tokens),
        422,
        "Provide one to six ASCII words or numbers without operators",
    )
    where = "where p.org=%s "
    params = (a.o,)
    if doc_id is not None:
        check(type(doc_id) is int and 0 < doc_id < 2**53, 422, "Invalid passage search document")
        one(a.c.execute("select id from documents where org=%s and id=%s", (a.o, doc_id)).fetchone())
        where += "and p.doc=%s "
        params += (doc_id,)

    # Bound the authorized scope before tokenizing. Never rank a partial scope.
    rows = a.c.execute(
        "with scoped as materialized (" + source + where + "limit %s), "
        "scope_count as (select count(*) as scope_size from scoped) "
        "select c.scope_size, ranked.* from scope_count c left join lateral ("
        "select scoped.*, hits.coverage from scoped cross join lateral ("
        "select count(*) as coverage from unnest(%s::text[]) as wanted(term) "
        "where wanted.term = any(regexp_split_to_array(lower(scoped.quote collate \"C\"), '[^a-z0-9]+'))"
        ") hits where c.scope_size <= %s and hits.coverage > 0 "
        "order by hits.coverage desc, doc, first_line, passage limit %s"
        ") ranked on true order by ranked.coverage desc, ranked.doc, ranked.first_line, ranked.passage",
        params + (TOKEN_PASSAGE_SCOPE_LIMIT + 1, list(dict.fromkeys(tokens)),
                  TOKEN_PASSAGE_SCOPE_LIMIT, PASSAGE_SEARCH_LIMIT + 1),
    ).fetchall()
    check(rows[0]["scope_size"] <= TOKEN_PASSAGE_SCOPE_LIMIT, 422, "Choose a smaller document scope")
    matches = [
        {key: value for key, value in row.items() if key not in ("scope_size", "coverage")}
        for row in rows if row["passage"] is not None
    ]
    return {"matches": matches[:PASSAGE_SEARCH_LIMIT], "truncated": len(matches) > PASSAGE_SEARCH_LIMIT}


def knowledge(a, op, b):
    c, o = a.c, a.o
    if op == "passage-search":
        return passage_search(
            a, b.target, b.id if "id" in b.model_fields_set else None,
            b.target_also if "target_also" in b.model_fields_set else None,
            b.match_any,
        )
    if op == "passage-token-search":
        return passage_token_search(
            a, b.target, b.id if "id" in b.model_fields_set else None,
            literal_options=bool({"target_also", "match_any"} & b.model_fields_set),
        )
    if op in ("documents", "document", "remove"):
        a.require("docs", 3 if op == "remove" else 1)
        if op == "documents":
            return c.execute(
                "select id,name,version,octet_length(body) bytes from documents where org=%s order by id desc",
                (o,),
            ).fetchall()
        if op == "remove":
            return one(
                c.execute(
                    "delete from documents where org=%s and id=%s returning id",
                    (o, b.id),
                ).fetchone()
            )
        return one(
            c.execute(
                "select * from documents where org=%s and id=%s", (o, b.id)
            ).fetchone()
        )
    if op in ("ask", "citation"):
        a.require("qa", 2 if op == "ask" else 1)
        a.require("docs", 1)
        if op == "citation":
            return citation_evidence(c, o, b.id, b.include_context)
        field = question_field(b.question)
        no = {
            "answer": None,
            "reason": "No single explicit fact supports this question.",
        }
        if field is None:
            return no
        capacity = explicit_capacity_question(b.question)
        r = supported_passage(
            field, c.execute(source + "where p.org=%s", (o,)),
            clock_due=explicit_clock_due_field(b.question) == field,
            capacity_unit=capacity[1] if capacity and capacity[0] == field else None,
            inspection_interval=explicit_inspection_interval_field(b.question) == field,
        )
        if r is None:
            return no
        x = c.execute(
            "insert into citations(org,passage) values(%s,%s) on conflict(org,passage) do update set passage=excluded.passage returning id",
            (o, r["passage"]),
        ).fetchone()["id"]
        return dict(answer=f"{r['quote']} [{x}]", citation=x)
    check(op in ("actions", "action", "save", "drop", "people"), 404)
    a.require("actions", {"save": 2, "drop": 3}.get(op, 1))
    eligible = "select person from staff s join users on person=id where org=%s and s.active and users.active and (select count(*) from permissions p where p.org=s.org and p.person=s.person and module='knowledge' and area in ('module','actions') and level>=1)=2"
    if op == "people":
        return c.execute(eligible, (o,)).fetchall()
    if op == "actions":
        return c.execute(
            "select * from actions where org=%s order by id desc", (o,)
        ).fetchall()
    if op == "action":
        return one(
            c.execute(
                "select * from actions where org=%s and id=%s", (o, b.id)
            ).fetchone()
        )
    if op == "drop":
        return one(
            c.execute(
                "delete from actions where org=%s and id=%s returning id", (o, b.id)
            ).fetchone()
        )
    check(
        b.title.strip() and b.description.strip(), 422, "Title and description required"
    )
    if b.assignee is not None:
        check(c.execute(eligible + " and person=%s", (o, b.assignee)).fetchone())
    if b.citation is not None:
        a.require("qa", 1)
        a.require("docs", 1)
        check(
            c.execute(
                "select 1 from citations where org=%s and id=%s", (o, b.citation)
            ).fetchone()
        )
    args = (b.title, b.description, b.status, b.assignee, b.citation, o)
    if b.id:
        return one(
            c.execute(
                "update actions set title=%s,description=%s,status=%s,assignee=%s,citation=%s where org=%s and id=%s returning id",
                args + (b.id,),
            ).fetchone()
        )
    return c.execute(
        "insert into actions(title,description,status,assignee,citation,org) values(%s,%s,%s,%s,%s,%s) returning id",
        args,
    ).fetchone()
