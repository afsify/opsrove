"""Measure and assert the Stage 23 question-family controls on a disposable database."""

import argparse
import hashlib
import json
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

from evaluate_knowledge import ACCOUNTS, Api, TestClient, auth, db, fixture, main

CONTROLS = db.root / "docs/stage_23_controls.json"


def ask(api, org, question):
    result = api.post(org, "ask", {"question": question})
    citation_id = result.get("citation")
    citation = None
    if citation_id is not None:
        citation = api.post(
            org, "citation", {"id": citation_id, "include_context": True}
        )
    return {"question": question, "response": result, "citation": citation}


def exact(result, control, document_id):
    reference = result["citation"]
    return (
        reference is not None
        and reference["doc"] == document_id
        and reference["name"] == control["title"]
        and reference["quote"] == control["quote"]
        and reference["first_line"] == reference["last_line"] == control["line"]
        and {"line": control["line"], "text": control["quote"]} in reference["context"]
        and result["response"]["answer"]
        == f"{control['quote']} [{result['response']['citation']}]"
    )


def abstained(result):
    return result["response"]["answer"] is None and result["citation"] is None


def measure(api, spec):
    docs = {}
    for doc in spec["documents"]:
        key = (doc["org"], doc["name"])
        posted = api.post(
            doc["org"],
            "upload",
            filename=doc["name"],
            body=("\n".join(doc["lines"]) + "\n").encode(),
        )
        docs[key] = posted["id"]
    pairs = []
    for pair in spec["pairs"]:
        direct = ask(api, pair["org"], pair["direct"])
        reworded = ask(api, pair["org"], pair["reworded"])
        document_id = docs[pair["org"], pair["title"]]
        pairs.append(
            {
                "control": pair,
                "direct": direct,
                "reworded": reworded,
                "direct_exact": exact(direct, pair, document_id),
                "reworded_exact": exact(reworded, pair, document_id),
                "same_evidence": direct["citation"] is not None
                and direct["citation"] == reworded["citation"]
                and direct["response"]["citation"]
                == reworded["response"].get("citation"),
            }
        )
    negatives = []
    for label in spec["abstentions"]:
        field = label["field"]
        for question in (
            f"What is the {field}?",
            f"Can you tell me what the {field} is?",
        ):
            negatives.append(
                {"kind": label["kind"], **ask(api, label["org"], question)}
            )
    negatives.extend(
        {"kind": "outside family", **ask(api, "Cedar", question)}
        for question in spec["outside_family"]
    )
    isolation = []
    for case in spec["isolation"]:
        org, other = case["owner"], case["other"]
        pair = pairs[case["pair_index"]]
        control = pair["control"]
        assert control["org"] == org and pair["direct_exact"]
        doc = {"id": docs[org, control["title"]]}
        cite = {"id": pair["direct"]["response"]["citation"]}
        data = {"question": control["reworded"]}
        checks = (
            (org, "ask", data, 403),
            (org, "document", doc, 403),
            (org, "citation", cite, 403),
            (other, "document", doc, 404),
            (other, "citation", cite, 404),
        )
        for target, operation, payload, status in checks:
            result = api.post(target, operation, payload, status=status, actor=other)
            isolation.append(
                {
                    "actor": other,
                    "target": target,
                    "operation": operation,
                    "status": status,
                    "safe": set(result) == {"detail"},
                }
            )
        other_ask = ask(api, other, control["reworded"])
        isolation.append(
            {
                "actor": other,
                "target": other,
                "operation": "ask",
                "status": 200,
                "safe": abstained(other_ask),
                "result": other_ask,
            }
        )
    return {"pairs": pairs, "abstentions": negatives, "isolation": isolation}


def run():
    raw = CONTROLS.read_bytes()
    spec = json.loads(raw)
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as connection:
            identity = connection.execute(
                "select current_user as role, current_database() as database"
            ).fetchone()
            assert identity == {"role": db.RUNTIME, "database": db.TEST_DB}
        password = token_urlsafe(24)
        for org in ACCOUNTS:
            auth.provision(admin, ACCOUNTS[org], password)
        admin.commit()
        with (
            patch.object(main, "connect", runtime),
            TestClient(
                main.app, base_url=auth.ORIGIN, headers={"origin": auth.ORIGIN}
            ) as client,
        ):
            api = Api(client)
            for org in ACCOUNTS:
                api.login(org, password)
                api.post(org, "activate", {"consent": True})
            report = measure(api, spec)
    assert CONTROLS.read_bytes() == raw
    return {"fixture_sha256": hashlib.sha256(raw).hexdigest(), **report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("baseline", "candidate"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    pairs, negatives, isolation = (
        report[key] for key in ("pairs", "abstentions", "isolation")
    )
    print(
        json.dumps(
            {
                "pairs": len(pairs),
                "direct_exact": sum(row["direct_exact"] for row in pairs),
                "reworded_exact": sum(row["reworded_exact"] for row in pairs),
                "reworded_abstentions": sum(
                    abstained(row["reworded"]) for row in pairs
                ),
                "same_evidence": sum(row["same_evidence"] for row in pairs),
                "negative_controls_abstained": [
                    sum(abstained(row) for row in negatives),
                    len(negatives),
                ],
                "tenant_checks_passed": [
                    sum(row["safe"] for row in isolation),
                    len(isolation),
                ],
            },
            indent=2,
        )
    )
    assert len(pairs) == 5 and all(row["direct_exact"] for row in pairs)
    assert all(abstained(row) for row in negatives)
    assert len(isolation) == 12 and all(row["safe"] for row in isolation)
    if args.phase == "baseline":
        assert all(abstained(row["reworded"]) for row in pairs)
    else:
        assert all(row["reworded_exact"] and row["same_evidence"] for row in pairs)
