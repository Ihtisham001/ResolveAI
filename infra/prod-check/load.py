"""Exercise every model path of the production API (inline jobs) and check the results.

Standard library only. Creates an organization, portal tickets (analysis + embedding run in the
API process), published KB articles (indexing), KB searches (query embedder), similar-ticket
lookups and every cron job. Exits non-zero if a ticket is left unanalysed, KB search finds
nothing by meaning, or a similar-ticket lookup is not ready.
"""

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8090"
API = BASE + "/api/v1"
TEXTS = [
    "I was charged twice for my order, please refund",
    "The app crashes when I log in on Android",
    "Where is my parcel? Tracking has not moved for a week",
    "How do I change my billing address?",
    "Your support is terrible, nobody answers my emails",
    "Great service, thanks for the quick help",
]


def call(method, path, token=None, body=None, headers=None, base=API):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)  # noqa: S310
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    # Headers stay an HTTPMessage: its lookups ignore case (the API sends them lower-case).
    try:
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - localhost
            raw = response.read()
            return response.status, response.headers, json.loads(raw) if raw else None, path
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read().decode(errors="replace")[:500], path


def ok(result, *expected):
    status, _, body, path = result
    if status not in expected:
        sys.exit(f"unexpected HTTP {status} from {path}: {body}")
    return result[:3]


def main(tickets: int) -> None:
    tag = secrets.token_hex(4)
    password = "Corr3ct-Horse-" + tag
    _, _, org = ok(
        call(
            "POST",
            "/auth/organizations",
            body={
                "organization_name": f"Prod check {tag}",
                "organization_slug": f"prod-{tag}",
                "full_name": "Admin",
                "email": f"admin-{tag}@example.test",
                "password": password,
            },
        ),
        201,
    )
    admin = org["access_token"]
    _, _, reg = ok(
        call(
            "POST",
            "/auth/register",
            body={
                "org_slug": f"prod-{tag}",
                "full_name": "Customer",
                "email": f"c-{tag}@example.test",
                "password": password,
            },
        ),
        201,
    )
    customer = reg["access_token"]
    ids = []
    for i in range(tickets):
        text = TEXTS[i % len(TEXTS)]
        _, _, ticket = ok(
            call(
                "POST",
                "/portal/tickets",
                customer,
                {"subject": f"{text[:60]} #{i}", "description": f"{text}. Ticket {i}."},
            ),
            201,
        )
        ids.append(ticket["id"])
    for i in range(5):
        _, headers, article = ok(
            call(
                "POST",
                "/kb/articles",
                admin,
                {
                    "title": f"Refunds and billing {i}",
                    "body_markdown": "## Refunds\n\n" + "Refunds are paid within 5 days. " * 40,
                },
            ),
            201,
        )
        ok(
            call(
                "POST",
                f"/kb/articles/{article['id']}/publish",
                admin,
                None,
                {"If-Match": headers.get("ETag", "")},
            ),
            200,
        )
    cron = {"X-Cron-Secret": os.environ["RESOLVEAI_PROD_CHECK_CRON_SECRET"]}
    jobs = ["sweep_unanalysed", "sweep_unembedded", "sweep_unindexed", "sweep_sla", "run_insights"]
    for job in jobs:
        _, _, started = ok(call("POST", f"/internal/cron/{job}", headers=cron, base=BASE), 202)
        print(f"cron {job}: 202 started={started['started']}")
    deadline = time.monotonic() + 180
    pending = set(ids)
    while pending and time.monotonic() < deadline:
        for ticket_id in list(pending):
            status, _, analysis, _ = call("GET", f"/tickets/{ticket_id}/ai-analysis", admin)
            latest = (analysis if status == 200 else {}).get("latest") or {}
            if status == 200 and latest.get("status") == "success":
                pending.discard(ticket_id)
        time.sleep(1)
    print(f"tickets={len(ids)} analysed={len(ids) - len(pending)}")
    if pending:
        sys.exit(f"{len(pending)} tickets not analysed")
    # The articles are indexed by inline jobs: a match "by meaning" shows both the article
    # chunks and the query were embedded.
    deadline = time.monotonic() + 120
    while True:
        _, _, found = ok(call("GET", "/kb/search?q=refund%20charged%20twice", admin), 200)
        meaning = [h for h in found["results"] if "meaning" in h["matched_by"]]
        if (found["mode"] == "hybrid" and meaning) or time.monotonic() > deadline:
            break
        time.sleep(2)
    print(
        f"kb search: mode={found['mode']} results={len(found['results'])} by_meaning={len(meaning)}"
    )
    if found["mode"] != "hybrid" or not meaning:
        sys.exit("KB search found no article by meaning (indexing or query embedding failed)")
    states, matches = [], 0
    for ticket_id in ids[:10]:
        _, _, similar = ok(call("GET", f"/tickets/{ticket_id}/similar", admin), 200)
        states.append(similar["state"])
        matches += len(similar["items"])
    print(f"similar: states={sorted(set(states))} matches={matches} over {len(states)} tickets")
    if set(states) != {"ready"} or not matches:
        sys.exit("similar-ticket lookup is not ready (tickets not embedded)")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 150)
