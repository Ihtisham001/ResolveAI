"""Attachment controls the generic registry cannot express (P3-T5).

The registry already runs both download routes through the role matrix, the alternative
spellings and the cross-organisation checks (another organisation's file is a 404 identical to
a missing one, for every role; downloads never contain another organisation's identifiers).
Inside one organisation, and below the database, attachments add their own controls, each with
a mutant in mutants/:

* a customer downloads only files of their own tickets: another customer's file is
  indistinguishable from a missing one;
* a customer never gets an internal note's file, although the note is on their own ticket;
* storage serves a key only to the organisation the key belongs to, so even a wrong database
  row (another organisation's key) cannot hand out another organisation's file.
"""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from app.modules.auth.tokens import AccessTokenService
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, scalar
from tests.integration.security.assertions import assert_hidden_like_missing
from tests.integration.security.world import (
    API,
    Org,
    Principal,
    World,
    add_customer,
    create_ticket,
    expect,
)

NEW = {
    "subject": "Broken charger",
    "description": "The charger stopped working after two days; photo and receipt attached.",
}


def upload_ticket(client: TestClient, who: Principal, content: bytes) -> tuple[str, str]:
    """A ticket of ``who`` with one text file: (ticket id, attachment id)."""
    created = expect(
        client.post(f"{API}/portal/tickets", data=NEW,
                    files=[("files", ("receipt.txt", content, "text/plain"))],
                    headers=who.headers),
        201,
    )  # fmt: skip
    thread = expect(
        client.get(f"{API}/portal/tickets/{created['id']}/messages", headers=who.headers), 200
    )
    return created["id"], thread["items"][0]["attachments"][0]["id"]


def staff_message_with_file(
    client: TestClient, org: Org, ticket_id: str, visibility: str, content: bytes
) -> dict[str, Any]:
    return expect(
        client.post(f"{API}/tickets/{ticket_id}/messages",
                    data={"body": f"A {visibility} message.", "visibility": visibility},
                    files=[("files", ("details.txt", content, "text/plain"))],
                    headers=org.agent.headers),
        201,
    )  # fmt: skip


def portal_download(client: TestClient, who: Principal, attachment_id: str) -> Any:
    return client.get(f"{API}/portal/attachments/{attachment_id}/download", headers=who.headers)


def staff_download(client: TestClient, who: Principal, attachment_id: str) -> Any:
    return client.get(f"{API}/attachments/{attachment_id}/download", headers=who.headers)


def test_another_customers_file_is_indistinguishable_from_a_missing_one(
    client: TestClient, tokens: AccessTokenService, world: World
) -> None:
    org = world.a
    secret = f"receipt-{uuid.uuid4().hex}".encode()
    _, attachment_id = upload_ticket(client, org.customer, secret)
    intruder = add_customer(client, tokens, org)  # same organisation, different customer

    foreign = portal_download(client, intruder, attachment_id)
    missing = portal_download(client, intruder, str(uuid.uuid4()))
    assert_hidden_like_missing(foreign, missing)
    assert secret not in foreign.content
    # The staff route is not a way around it: customers have no tickets.read.all.
    assert staff_download(client, intruder, attachment_id).status_code == 403

    own = portal_download(client, org.customer, attachment_id)  # positive control
    assert (own.status_code, own.content) == (200, secret)


def test_internal_note_files_never_reach_a_customer(client: TestClient, world: World) -> None:
    org = world.a
    ticket_id = str(create_ticket(client, org))
    note_secret = f"internal-{uuid.uuid4().hex}".encode()
    note = staff_message_with_file(client, org, ticket_id, "internal", note_secret)
    reply = staff_message_with_file(client, org, ticket_id, "public", b"Public instructions.\n")
    note_file, reply_file = note["attachments"][0]["id"], reply["attachments"][0]["id"]

    foreign = portal_download(client, org.customer, note_file)
    missing = portal_download(client, org.customer, str(uuid.uuid4()))
    assert_hidden_like_missing(foreign, missing)
    assert note_secret not in foreign.content
    assert staff_download(client, org.customer, note_file).status_code == 403
    thread = client.get(f"{API}/portal/tickets/{ticket_id}/messages", headers=org.customer.headers)
    assert thread.status_code == 200
    assert note_file not in thread.text and note["id"] not in thread.text

    # Positive controls: the customer gets the public reply's file; staff get the note's file.
    public = portal_download(client, org.customer, reply_file)
    assert (public.status_code, public.content) == (200, b"Public instructions.\n")
    assert reply_file in thread.text
    internal = staff_download(client, org.agent, note_file)
    assert (internal.status_code, internal.content) == (200, note_secret)


def test_a_row_never_makes_storage_serve_another_organisations_file(
    client: TestClient, world: World, urls: StackUrls
) -> None:
    """Defence below the database: even if B's row named A's storage key (a bug, a bad import,
    a tampered row), storage refuses to serve A's file to B."""
    a, b = world.a, world.b
    a_secret = f"A-only-{uuid.uuid4().hex}\n".encode()
    b_content = b"B" * len(a_secret)  # the same size, so only the key check can refuse
    _, a_file = upload_ticket(client, a.customer, a_secret)
    _, b_file = upload_ticket(client, b.customer, b_content)
    assert portal_download(client, b.customer, b_file).content == b_content  # works before

    with as_app(urls, a.id) as conn:
        a_key = scalar(conn, "SELECT storage_key FROM attachments WHERE id = %s", (a_file,))
        # Free A's key in the database (the unique constraint spans organisations); A's file
        # stays on disk.
        conn.execute("DELETE FROM attachments WHERE id = %s", (a_file,))
    assert isinstance(a_key, str) and a_key.startswith(f"{a.id}/")
    with as_app(urls, b.id) as conn:
        changed = conn.execute(
            "UPDATE attachments SET storage_key = %s WHERE id = %s", (a_key, b_file)
        ).rowcount
    assert changed == 1

    for response in (
        portal_download(client, b.customer, b_file),
        staff_download(client, b.admin, b_file),
        staff_download(client, b.agent, b_file),
    ):
        assert response.status_code == 404, response.text
        assert a_secret not in response.content
