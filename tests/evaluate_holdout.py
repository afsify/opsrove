"""Score the frozen Stage 14 corpus through the existing authenticated evaluator API."""

import hashlib
import json
import re
import statistics
from collections import Counter
from pathlib import Path
from secrets import token_urlsafe
from time import perf_counter
from unittest.mock import patch

from evaluate_knowledge import ACCOUNTS, Api, TestClient, auth, db, fixture, main

CORPUS = db.root / "data/evaluation/knowledge_holdout"
COUNTS = {"direct": 8, "paraphrase": 12, "layout": 6, "unsupported": 6, "conflict": 4}


def hashes(root):
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def load_labels():
    actual = hashes(CORPUS)
    del actual["SHA256SUMS"]
    manifest = {
        name: digest.lower()
        for digest, name in (
            line.split("  ", 1)
            for line in (CORPUS / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        )
    }
    if actual != manifest:
        raise ValueError("Frozen inputs changed")
    labels = json.loads((CORPUS / "questions.json").read_text(encoding="utf-8"))
    assert Counter(row["category"] for row in labels) == COUNTS
    assert len({row["id"] for row in labels}) == 36
    for label in labels:
        assert label["split"] == "holdout"
        assert label["org"] in ACCOUNTS
        assert bool(label["facts"]) == (label["expectedStatus"] == "answer")
        for source in label["sources"]:
            lines = (
                (CORPUS / label["org"] / source["doc"])
                .read_text(encoding="utf-8")
                .splitlines()
            )
            assert (
                "\n".join(lines[source["start"] - 1 : source["end"]]) == source["quote"]
            )
    return labels, actual


def score(api, label, uploaded):
    org = label["org"]
    start = perf_counter()
    response = api.post(org, "ask", {"question": label["question"]})
    ms = round((perf_counter() - start) * 1000, 3)
    answer = response["answer"]
    ids = list(dict.fromkeys(response.get("citations") or []))
    if response.get("citation") is not None and response["citation"] not in ids:
        ids.insert(0, response["citation"])

    text = re.sub(r"\s*\[\d+\]", "", answer or "").casefold()
    missing = [
        fact
        for fact in label["facts"]
        if not re.search(r"(?<!\w)" + re.escape(fact.casefold()) + r"(?!\w)", text)
    ]
    expect_answer = label["expectedStatus"] == "answer"
    expected = {
        (source["doc"], line)
        for source in label["sources"]
        for line in range(source["start"], source["end"] + 1)
    }
    retrieved = set()
    citations = []
    for citation_id in ids:
        # Capture response status without discarding later rows on a citation failure.
        raw = api.client.post(
            f"/api/{org}/citation",
            headers=api.headers[org],
            json={"id": citation_id},
        )
        row = {"id": citation_id, "status": raw.status_code, "exact": False}
        if raw.status_code == 200:
            data = raw.json()
            path = uploaded.get((org, data["doc"]))
            first, last = data["first_line"], data["last_line"]
            row.update(doc=data["name"], first=first, last=last, quote=data["quote"])
            lines = path.read_text(encoding="utf-8").splitlines() if path else []
            row["exact"] = (
                path is not None
                and path.name == data["name"]
                and 1 <= first <= last <= len(lines)
                and "\n".join(lines[first - 1 : last]) == data["quote"]
            )
            if row["exact"]:
                retrieved.update((path.name, line) for line in range(first, last + 1))
        citations.append(row)
    return {
        "id": label["id"],
        "category": label["category"],
        "org": org,
        "answer": answer,
        "correct": (answer is not None and not missing)
        if expect_answer
        else answer is None and not ids,
        "missing_facts": missing,
        "any_labelled_evidence": expect_answer and bool(expected & retrieved),
        "all_labelled_evidence": expect_answer
        and bool(expected)
        and expected <= retrieved,
        "citation_results": citations,
        "ask_ms": ms,
    }


def isolation(api):
    # An independent positive control exercises isolation even if every labelled
    # question abstains. This document is uploaded after scoring the frozen corpus.
    field = {"question": "What is the dispatch deadline?"}
    checks = {}
    for org, other, time in (("Cedar", "Delta", "02:15"), ("Delta", "Cedar", "23:35")):
        quote = f"Dispatch deadline: {time} IST."
        doc = api.post(
            org, "upload", filename="Isolation Probe.txt", body=quote.encode()
        )["id"]
        own = api.post(org, "ask", field)
        citation_id = own.get("citation")
        if citation_id is None or not own["answer"] or quote not in own["answer"]:
            raise RuntimeError(f"{org} isolation positive control failed")
        assert api.post(org, "citation", {"id": citation_id})["doc"] == doc
        api.post(other, "document", {"id": doc}, status=404)
        api.post(other, "citation", {"id": citation_id}, status=404)
        api.post(org, "ask", field, actor=other, status=403)
        other_result = api.post(other, "ask", field)
        checks[org] = {
            "foreign_document_404": True,
            "foreign_citation_404": True,
            "foreign_workspace_403": True,
            "foreign_fact_absent": time not in (other_result["answer"] or ""),
        }
    return checks


def summarize(rows):
    supported = [r for r in rows if r["category"] in {"direct", "paraphrase", "layout"}]
    citations = [c for r in rows for c in r["citation_results"]]
    times = sorted(r["ask_ms"] for r in rows)

    def rate(group, predicate):
        return [sum(predicate(r) for r in group), len(group)]

    return {
        **{
            cat: rate([r for r in rows if r["category"] == cat], lambda r: r["correct"])
            for cat in COUNTS
        },
        "supported": rate(supported, lambda r: r["correct"]),
        "any_labelled_evidence": rate(supported, lambda r: r["any_labelled_evidence"]),
        "all_labelled_evidence": rate(supported, lambda r: r["all_labelled_evidence"]),
        "citation_resolution": rate(citations, lambda c: c["status"] == 200),
        "exact_quote_and_lines": rate(citations, lambda c: c["exact"]),
        "answers_without_citations": sum(
            r["answer"] is not None and not r["citation_results"] for r in rows
        ),
        "latency_ms": {
            "count": len(times),
            "median": statistics.median(times),
            "p95": times[34],
            "min": times[0],
            "max": times[-1],
        },
    }


def evaluate():
    labels, frozen = load_labels()
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as check:
            assert check.execute(
                "select current_user as role, current_database() as database"
            ).fetchone() == {"role": db.RUNTIME, "database": db.TEST_DB}
        password = token_urlsafe(24)
        for account in ACCOUNTS.values():
            auth.provision(admin, account, password)
        admin.commit()
        with (
            patch.object(main, "connect", runtime),
            TestClient(
                main.app, base_url=auth.ORIGIN, headers={"origin": auth.ORIGIN}
            ) as client,
        ):
            api = Api(client)
            uploaded = {}
            for org in ACCOUNTS:
                api.login(org, password)
                api.post(org, "activate", {"consent": True})
                for path in sorted((CORPUS / org).glob("*.md")):
                    doc = api.post(
                        org, "upload", filename=path.name, body=path.read_bytes()
                    )
                    uploaded[org, doc["id"]] = path
            rows = [score(api, label, uploaded) for label in labels]
            checks = isolation(api)
    assert load_labels()[1] == frozen
    return {
        "frozen_inputs": frozen,
        "summary": summarize(rows),
        "isolation": checks,
        "questions": rows,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    with output.open("x", encoding="utf-8") as file:
        report = evaluate()
        json.dump(report, file, indent=2)
        file.write("\n")
    print(json.dumps({k: v for k, v in report.items() if k != "questions"}, indent=2))
    if not all(all(group.values()) for group in report["isolation"].values()):
        raise SystemExit("Isolation probe failed")
