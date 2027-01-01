"""Fixed, novel synthetic mixed-SOP qualification through real reviewer HTTPS.

This evaluates documented deterministic grammar and expected abstentions. It is
not a natural-language answer benchmark and deliberately reports paraphrases
with explicit known facts separately as unsupported forms.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

CORPUS = Path(__file__).resolve().parent / "fixtures/stage49_mixed_sop_holdout.json"
FROZEN_SHA = "676bd612adce66afb4f66b1547b8b8d85b497cc3ddf617eee794871294e575e5"
EXPECTED = {
    "canonical": 11, "exact_label_rephrase": 11, "natural_paraphrase": 6,
    "negation": 4, "conflict": 4, "ambiguous_conditional": 4,
    "general_narrative": 3, "unanswerable_foreign_only": 1,
}
FAMILIES = (
    "clock", "deadline", "start_time", "duration", "count", "responsible_role",
    "required_form", "escalation_role", "escalation_window", "prerequisite",
    "acknowledgement", "general",
)


def read_corpus():
    raw = CORPUS.read_bytes()
    assert sha256(raw).hexdigest() == FROZEN_SHA, "Held-out labels changed"
    data = json.loads(raw)
    assert data["schema"] == 1 and len(data["documents"]) == 4
    docs = {d["name"]: d["body"] for d in data["documents"]}
    assert len(docs) == 4 and data["foreign_document"]["name"] not in docs
    questions = data["questions"]
    assert len(questions) == 44 and len({q["id"] for q in questions}) == 44
    assert len({q["question"] for q in questions}) == 44
    assert Counter(q["category"] for q in questions) == EXPECTED
    answers = Counter(q["family"] for q in questions if q["expected_status"] == "answer")
    assert answers == {family: 2 for family in FAMILIES if family != "general"}
    for q in questions:
        assert re.fullmatch(r"[SA][0-9]{2}", q["id"]) and q["family"] in FAMILIES
        expected = q["category"] in ("canonical", "exact_label_rephrase")
        assert q["expected_status"] == ("answer" if expected else "abstain")
        if expected:
            source = q["source"]
            assert set(source) == {"document", "first_line", "last_line", "quote"}
            lines = docs[source["document"]].splitlines()
            first, last = source["first_line"], source["last_line"]
            assert 1 <= first == last <= len(lines)
            assert "\n".join(lines[first - 1:last]) == source["quote"]
        else:
            assert q["source"] is None
    return data


def check_mixed_sop_holdout(send, post, authorized, main):
    data = read_corpus()
    uploaded = {}
    foreign_doc = foreign_citation = None
    calls = Counter()
    by_family = defaultdict(Counter)
    by_category = defaultdict(Counter)
    tally = Counter()
    failures = []

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation"]
            usage = {row["operation"]: row["total"] for row in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations),
            ).fetchall()}
            audit = {row["operation"]: row["n"] for row in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations),
            ).fetchall()}
            return counts, usage, audit

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        if status == 200:
            calls[op] += 1
            return json.loads(body)
        return None

    before = snapshot()
    try:
        for d in data["documents"]:
            status, _, body = send(
                "POST", f"/api/Cedar/upload?name={d['name'].replace(' ', '%20')}",
                authorized | {"Content-Type": "application/octet-stream"},
                d["body"].encode(),
            )
            assert status == 200, "Synthetic held-out upload failed"
            uploaded[d["name"]] = json.loads(body)["id"]
        foreign = data["foreign_document"]
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
            foreign_doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", foreign["name"], foreign["body"]),
            ).fetchone()["id"]
            for number, quote in enumerate(foreign["body"].splitlines()[1:], 2):
                passage = runtime.execute(
                    "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s) returning id",
                    ("Delta", foreign_doc, "Current", number, number, quote),
                ).fetchone()["id"]
                if number == 2:
                    foreign_citation = runtime.execute(
                        "insert into citations(org,passage) values(%s,%s) returning id",
                        ("Delta", passage),
                    ).fetchone()["id"]
        assert post("/api/Cedar/document", {"id": foreign_doc}, authorized)[0] == 404
        assert post("/api/Cedar/citation", {"id": foreign_citation}, authorized)[0] == 404
        assert post("/api/Delta/ask", {"question": data["questions"][0]["question"]}, authorized)[0] == 403

        for q in data["questions"]:
            expected = q["expected_status"] == "answer"
            for counter in (by_family[q["family"]], by_category[q["category"]], tally):
                counter["supported" if expected else "abstain_expected"] += 1
            result = invoke("ask", {"question": q["question"]})
            answer = result.get("answer") if isinstance(result, dict) else None
            cid = result.get("citation") if isinstance(result, dict) else None
            evidence = invoke("citation", {"id": cid, "include_context": True}) if type(cid) is int and cid > 0 else None
            if expected:
                source = q["source"]
                exact = (
                    isinstance(evidence, dict)
                    and (evidence.get("doc"), evidence.get("name"), evidence.get("version"),
                         evidence.get("first_line"), evidence.get("last_line"), evidence.get("quote"))
                    == (uploaded[source["document"]], source["document"], 1,
                        source["first_line"], source["last_line"], source["quote"])
                    and {"line": source["first_line"], "text": source["quote"]} in evidence.get("context", [])
                )
                passed = exact and result == {"answer": f"{source['quote']} [{cid}]", "citation": cid}
                for counter in (by_family[q["family"]], by_category[q["category"]], tally):
                    counter["exact_supported"] += int(passed)
                    counter["exact_citation"] += int(exact)
            else:
                passed = result == {"answer": None, "reason": "No single explicit fact supports this question."}
                for counter in (by_family[q["family"]], by_category[q["category"]], tally):
                    counter["correct_abstain"] += int(passed)
                    counter["unexpected_answer"] += int(answer is not None or cid is not None)
            if not passed:
                failures.append(q["id"])
        # Only frozen labels and aggregate counts are emitted; never source
        # material, response bodies, IDs of server records or credentials.
        for family in FAMILIES:
            c = by_family[family]
            print(f"Stage 49 family {family}: exact={c['exact_supported']}/{c['supported']} "
                  f"abstained={c['correct_abstain']}/{c['abstain_expected']}", flush=True)
        for category in EXPECTED:
            c = by_category[category]
            print(f"Stage 49 category {category}: exact={c['exact_supported']}/{c['supported']} "
                  f"abstained={c['correct_abstain']}/{c['abstain_expected']}", flush=True)
        print(f"Stage 49 summary: exact supported={tally['exact_supported']}/22 "
              f"expected abstentions={tally['correct_abstain']}/22 "
              f"exact citations={tally['exact_citation']}/22 "
              f"unexpected answers={tally['unexpected_answer']} "
              f"natural paraphrases answered={by_category['natural_paraphrase']['unexpected_answer']}/6", flush=True)
        if failures:
            print("Stage 49 frozen mismatch labels: " + ",".join(failures), flush=True)
        assert not failures, "Frozen held-out expectation mismatch"
        current = snapshot()
        assert current[0] == (before[0][0] + 22, before[0][1]), "Unexpected citation/action rows"
        assert calls == {"ask": 44, "citation": 22}
        for op in calls:
            assert current[1].get(op, 0) == before[1].get(op, 0) + calls[op]
            assert current[2].get(op, 0) == before[2].get(op, 0) + calls[op]
    finally:
        for doc in reversed(list(uploaded.values())):
            assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        if foreign_doc is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign_doc)).rowcount == 1
    assert snapshot()[0] == before[0], "Held-out cleanup left citation/action rows"
    assert read_corpus() == data
    print("Stage 49 CI: frozen mixed-family held-out exact citations, abstentions, tenant isolation, audit/metering and cleanup passed", flush=True)
