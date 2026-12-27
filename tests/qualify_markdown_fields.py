"""Measure exact Markdown field evidence in a disposable OpsRove schema."""

import sys

from qualify_sop_rewording import abstained, ask, exact
from test_api import Integration


CONTROLS = (
    ("room inspection deadline", "17:00"),
    ("linen pickup time", "08:15 IST"),
    ("pool gate closing time", "9:30 pm"),
    ("towel cabinet airing duration", "25 minutes"),
    ("key envelope retention", "4 days"),
)


def measure(api, candidate):
    api.live()
    counts = {"plain": 0, "bold": 0, "bold_reworded": 0}
    for field, value in CONTROLS:
        direct = f"What is the {field}?"
        for bold in (False, True):
            label = f"{field.capitalize()}:"
            quote = f"**{label}** {value}" if bold else f"{label} {value}"
            title = "Juniper Quay SOP.md"
            doc = api.call("upload", name=title, raw=f"# Procedure\n{quote}\n".encode())
            control = {"title": title, "quote": quote, "line": 2}
            result = ask(api, "Cedar", direct)
            if bold and not candidate:
                assert abstained(result), field
            else:
                assert exact(result, control, doc["id"]), field
                counts["bold" if bold else "plain"] += 1
            if bold and candidate:
                reworded = ask(api, "Cedar", f"Can you tell me what the {field} is?")
                assert exact(reworded, control, doc["id"]), field
                counts["bold_reworded"] += 1
            api.call("remove", id=doc["id"])
    print(counts, flush=True)
    if not candidate:
        return

    question = "What is the key envelope retention?"
    assert abstained(ask(api, "Cedar", question))
    for line in (
        "**Key envelope retention: 4 days**",
        "**Key envelope retention**: 4 days",
        "**Key envelope retention:** 4 days or 5 days",
    ):
        doc = api.call("upload", raw=line.encode())
        assert abstained(ask(api, "Cedar", question)), line
        api.call("remove", id=doc["id"])
    doc = api.call("upload", raw=b"**Key envelope retention:** 4 days")
    answer = ask(api, "Cedar", question)
    citation = answer["response"]["citation"]
    assert citation is not None
    assert abstained(ask(api, "Delta", question))
    api.call("document", "Nila", "Delta", code=404, id=doc["id"])
    api.call("citation", "Nila", "Delta", code=404, id=citation)
    api.call("document", "Tara", "Delta", code=404, id=doc["id"])
    api.call("ask", "Tara", "Delta", code=403, question=question)
    for line in ("Key envelope retention: 4 days", "Key envelope retention: 5 days"):
        extra = api.call("upload", name="Second SOP.md", raw=line.encode())
        assert abstained(ask(api, "Cedar", question)), line
        api.call("remove", id=extra["id"])
    print("Missing, malformed, ambiguous, duplicate, conflict, role and tenant checks passed.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("baseline", "candidate"))
    phase = parser.parse_args().phase
    test = Integration()
    # Adapt the existing integration helper to the citation checks' API shape.
    test.post = lambda org, op, data: test.call(
        op, "Mira" if org == "Cedar" else "Nila", org, **data
    )
    try:
        test.setUp()
        measure(test, phase == "candidate")
    finally:
        if not test.doCleanups():
            sys.exit("Disposable test cleanup failed")
