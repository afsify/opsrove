"""Run Stage 15 time-format diagnostics on the existing disposable OpsRove fixture."""

import argparse
import hashlib
import json
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

from evaluate_knowledge import ACCOUNTS, Api, TestClient, auth, db, fixture, main

CONTROLS = db.root / "docs/stage_15_time_controls.json"


def observe(api, spec, case):
    org, filename = spec["organization"], spec["filename"]
    body = spec["template"].format(time=case["time"])
    line = spec["source_line"]
    quote = body.splitlines()[line - 1]
    assert api.post(org, "documents") == []
    doc = api.post(org, "upload", filename=filename, body=body.encode())["id"]
    response = api.post(org, "ask", {"question": spec["question"]})
    citation = None
    citation_id = response.get("citation")
    if citation_id is not None:
        request = api.client.post(
            f"/api/{org}/citation",
            headers=api.headers[org],
            json={"id": citation_id, "include_context": True},
        )
        citation = {"id": citation_id, "status": request.status_code, "exact": False}
        if request.status_code == 200:
            source = request.json()
            citation.update(
                name=source["name"],
                quote=source["quote"],
                first_line=source["first_line"],
                last_line=source["last_line"],
                exact=(
                    source["doc"] == doc
                    and source["name"] == filename
                    and source["first_line"] == line == source["last_line"]
                    and source["quote"] == quote
                    and response["answer"] == f"{quote} [{citation_id}]"
                ),
            )
    api.post(org, "remove", {"id": doc})
    return {**case, "expected_quote": quote, "response": response, "citation": citation}


def run():
    raw = CONTROLS.read_bytes()
    spec = json.loads(raw)
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as conn:
            verified = conn.execute(
                "select current_user as role, current_database() as database"
            ).fetchone()
            assert verified == {"role": db.RUNTIME, "database": db.TEST_DB}
        password = token_urlsafe(24)
        org = spec["organization"]
        auth.provision(admin, ACCOUNTS[org], password)
        admin.commit()
        with (
            patch.object(main, "connect", runtime),
            TestClient(
                main.app, base_url=auth.ORIGIN, headers={"origin": auth.ORIGIN}
            ) as client,
        ):
            api = Api(client)
            api.login(org, password)
            api.post(org, "activate", {"consent": True})
            results = [observe(api, spec, case) for case in spec["cases"]]
            assert api.post(org, "documents") == []
    assert CONTROLS.read_bytes() == raw
    return {"fixture_sha256": hashlib.sha256(raw).hexdigest(), "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as output:
        report = run()
        json.dump(report, output, indent=2)
        output.write("\n")
    for row in report["results"]:
        print(row["id"], repr(row["time"]), row["response"], row["citation"])
