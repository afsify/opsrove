"""Run from OpsRove root with the dedicated PostgreSQL cluster started."""

import argparse
import hashlib
import json
import statistics
import time
from collections import Counter
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

from fastapi.testclient import TestClient
from opsrove_fixture import fixture

from backend.app import main
from backend.app.core import auth, db

CORPORA = {
    "stage7": (
        db.root / "data/evaluation/knowledge",
        {"direct": 8, "paraphrase": 10, "unsupported": 10, "conflict": 4},
    ),
    "challenge": (
        db.root / "data/evaluation/knowledge_challenge",
        {"direct": 10, "paraphrase": 14, "unsupported": 10, "conflict": 6},
    ),
}
ACCOUNTS = {"Cedar": "Mira", "Delta": "Nila"}


def load_corpus(corpus, expected_counts):
    manifest = corpus / "SHA256SUMS"
    paths = sorted(p for p in corpus.rglob("*") if p.suffix in {".md", ".json"})
    if manifest.exists():
        entries = dict(
            line.split("  ", 1)[::-1]
            for line in manifest.read_text(encoding="utf-8").splitlines()
        )
        actual = {
            path.relative_to(corpus).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in paths
        }
        if actual != entries:
            raise ValueError("Frozen corpus files differ from SHA256SUMS")
    digest = hashlib.sha256()
    for path in paths:
        digest.update(
            path.relative_to(corpus).as_posix().encode() + b"\0" + path.read_bytes()
        )
    labels = json.loads((corpus / "questions.json").read_text(encoding="utf-8"))
    for label in labels:
        supported = label["category"] in ("direct", "paraphrase")
        if (
            label["tenant"] not in ACCOUNTS
            or label["split"] not in ("development", "held-out")
            or supported != (label["expected_answer"] is not None)
            or (supported and len(label["expected_sources"]) != 1)
            or (
                "expected_status" in label
                and label["expected_status"] != ("answer" if supported else "abstain")
            )
        ):
            raise ValueError(f"Invalid label {label['id']}")
        for source in label["expected_sources"]:
            if not source["document"].startswith(label["tenant"].lower() + "/"):
                raise ValueError(f"Tenant/source mismatch for {label['id']}")
            lines = (
                (corpus / source["document"]).read_text(encoding="utf-8").splitlines()
            )
            if (
                "\n".join(lines[source["first_line"] - 1 : source["last_line"]])
                != source["quote"]
            ):
                raise ValueError(f"Bad quotation label for {label['id']}")
    counts = Counter(q["category"] for q in labels)
    if counts != expected_counts or len({q["id"] for q in labels}) != sum(
        expected_counts.values()
    ):
        raise ValueError("Unexpected corpus composition")
    return labels, digest.hexdigest()


class Api:
    def __init__(self, client):
        self.client = client
        self.headers = {}

    def login(self, org, password):
        result = self.client.post(
            "/api/login", json={"username": ACCOUNTS[org], "password": password}
        )
        result.raise_for_status()
        profile = self.client.get("/api/session")
        profile.raise_for_status()
        if org not in profile.json()["orgs"]:
            raise RuntimeError(f"Expected membership in {org}")
        self.headers[org] = {
            "cookie": auth.COOKIE + "=" + result.cookies[auth.COOKIE],
            "x-csrf-token": profile.json()["csrf"],
        }

    def post(
        self, org, op, data=None, *, status=200, actor=None, filename=None, body=None
    ):
        args = {"json": data or {}}
        headers = self.headers[actor or org].copy()
        if filename is not None:
            headers["content-type"] = "application/octet-stream"
            args = {"params": {"name": filename}, "content": body}
        response = self.client.post(f"/api/{org}/{op}", headers=headers, **args)
        if response.status_code != status:
            raise RuntimeError(
                f"{org}/{op}: expected HTTP {status}, got {response.status_code}"
            )
        return response.json()


def score(api, label, sources):
    org = label["tenant"]
    start = time.perf_counter()
    answer = api.post(org, "ask", {"question": label["question"]})
    ms = round(1000 * (time.perf_counter() - start), 3)
    text = answer.get("answer")
    expected = label["expected_answer"]
    row = {
        "id": label["id"],
        "split": label["split"],
        "category": label["category"],
        "answered": text is not None,
        "ms": ms,
    }
    citation_id = answer.get("citation")
    if expected is None:
        row["correct"] = text is None and citation_id is None
    else:
        [source] = label["expected_sources"]
        row["correct"] = (
            text == f"{source['quote']} [{citation_id}]" and type(citation_id) is int
        )
        row["relevant"] = False
    if text is not None:
        row["citation_resolved"] = False
        row["citation_exact"] = False
        if type(citation_id) is int:
            citation = api.post(org, "citation", {"id": citation_id})
            row["citation_resolved"] = True
            row["citation_exact"] = (
                sources.get((org, citation["doc"])) is not None
                and text == f"{citation['quote']} [{citation_id}]"
                and bool(label["expected_sources"])
                and any(
                    sources.get((org, citation["doc"])) == s["document"]
                    and all(
                        citation[k] == s[k]
                        for k in ("quote", "first_line", "last_line")
                    )
                    for s in label["expected_sources"]
                )
            )
            if expected is not None:
                row["relevant"] = (
                    sources.get((org, citation["doc"])) == source["document"]
                )
    return row


def scenarios(api, corpus):
    config = json.loads((corpus / "scenarios.json").read_text(encoding="utf-8"))
    case = config["lifecycle"]
    org, other = case["tenant"], config["isolation"]["other"]
    question = {"question": f"What is the {case['field']}?"}

    def upload(key):
        return api.post(
            org, "upload", filename=case["filename"], body=case[key].encode()
        )["id"]

    first = upload("original")
    old_answer = api.post(org, "ask", question)
    old_id = old_answer["citation"]
    old_cite = api.post(org, "citation", {"id": old_id})
    action = api.post(
        org,
        "save",
        {
            "title": "Review luggage SOP",
            "description": "Synthetic lifecycle check",
            "citation": old_id,
        },
    )["id"]
    api.post(org, "ask", question, actor=other, status=403)
    api.post(other, "document", {"id": first}, status=404)
    api.post(other, "citation", {"id": old_id}, status=404)
    api.post(org, "citation", {"id": 0}, status=404)
    api.post(org, "remove", {"id": first})
    api.post(org, "citation", {"id": old_id}, status=404)
    after_delete = api.post(org, "ask", question)
    attached = api.post(org, "action", {"id": action})
    replacement = upload("replacement")
    new_answer = api.post(org, "ask", question)
    new_id = new_answer["citation"]
    new_cite = api.post(org, "citation", {"id": new_id})
    api.post(org, "citation", {"id": old_id}, status=404)
    api.post(other, "citation", {"id": new_id}, status=404)
    return {
        "other_tenant_abstains": api.post(other, "ask", question)["answer"] is None,
        "unauthorized_workspace_denied": True,
        "foreign_document_hidden": True,
        "foreign_citations_hidden": True,
        "invalid_citation_hidden": True,
        "original_citation_exact": old_cite["doc"] == first
        and old_cite["name"] == case["filename"]
        and old_cite["first_line"] == old_cite["last_line"] == case["old_line"]
        and old_cite["quote"] == case["original"].splitlines()[case["old_line"] - 1],
        "deleted_answer_abstains": after_delete["answer"] is None,
        "deleted_citation_hidden_after_delete_and_reupload": True,
        "action_link_detached": attached["citation"] is None,
        "replacement_citation_exact": new_id != old_id
        and new_cite["doc"] == replacement != first
        and new_cite["name"] == case["filename"]
        and new_cite["first_line"] == new_cite["last_line"] == case["new_line"]
        and new_cite["quote"] == case["replacement"].splitlines()[case["new_line"] - 1]
        and new_answer["answer"] == f"{new_cite['quote']} [{new_id}]",
    }


def summary(rows):
    offered = [r for r in rows if r["answered"]]
    supported = [r for r in rows if r["category"] in ("direct", "paraphrase")]

    def count(group, key):
        n, d = sum(bool(r.get(key)) for r in group), len(group)
        return {"n": n, "d": d, "percent": round(100 * n / d, 2) if d else None}

    return {
        **{
            c: count([r for r in rows if r["category"] == c], "correct")
            for c in ("direct", "paraphrase", "unsupported", "conflict")
        },
        "supported": count(supported, "correct"),
        "relevant_document": count(supported, "relevant"),
        "citation_resolution": count(offered, "citation_resolved"),
        "exact_citation": count(offered, "citation_exact"),
        "median_ask_ms": round(statistics.median(r["ms"] for r in rows), 3),
    }


def evaluate(split, corpus_name="stage7"):
    corpus, expected_counts = CORPORA[corpus_name]
    labels, corpus_digest = load_corpus(corpus, expected_counts)
    labels = [q for q in labels if split == "all" or q["split"] == split]
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as check:
            ident = check.execute(
                "select current_user as role, current_database() as database"
            ).fetchone()
            if ident != {"role": db.RUNTIME, "database": db.TEST_DB}:
                raise RuntimeError(
                    "Evaluation requires the disposable database and runtime role"
                )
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
            sources = {}
            for org in ACCOUNTS:
                api.login(org, password)
                api.post(org, "activate", {"consent": True})
                for path in sorted((corpus / org.lower()).glob("*.md")):
                    result = api.post(
                        org, "upload", filename=path.name, body=path.read_bytes()
                    )
                    sources[org, result["id"]] = path.relative_to(corpus).as_posix()
            rows = [score(api, label, sources) for label in labels]
            checks = scenarios(api, corpus)
    return {
        "corpus_sha256": corpus_digest,
        "service_sha256": hashlib.sha256(
            (db.root / "backend/app/modules/knowledge/service.py").read_bytes()
        ).hexdigest(),
        "summary": {
            name: summary(group)
            for name in ("all", "development", "held-out")
            if (group := [r for r in rows if name == "all" or r["split"] == name])
        },
        "scenarios": checks,
        "questions": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split", choices=("all", "development", "held-out"), default="all"
    )
    parser.add_argument("--corpus", choices=CORPORA, default="stage7")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate(args.split, args.corpus)
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "questions"}, indent=2))
    print(
        "Incorrect labels:",
        ", ".join(r["id"] for r in report["questions"] if not r["correct"]),
    )
    if not all(report["scenarios"].values()):
        raise SystemExit("Lifecycle or isolation checks failed")
