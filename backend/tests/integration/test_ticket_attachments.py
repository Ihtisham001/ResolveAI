"""P3-T5 attachments over HTTP against the real database, Redis and a real storage directory.

Uploads on creation, customer replies, staff replies and internal notes; downloads and their
headers; every rejected upload creating nothing (no ticket, no message, no row, no file); cleanup
when storage or the commit fails; the feature switch. Who may download what (other customers,
other organisations, internal notes, foreign storage keys) is in
security/test_attachment_access.py; the role matrix and cross-organisation checks of the two
download routes are in the security registry.
"""

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.storage import LocalDiskStorage
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, scalar
from tests.integration.security.world import (
    API,
    Org,
    Principal,
    add_customer,
    build_org,
    create_ticket,
    expect,
)

pytestmark = pytest.mark.integration

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(64)
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(64)
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
TEXT = "Error 502 at checkout, 10:42 UTC. Café ☕\n".encode()
FORMATS = [
    ("screenshot.png", "image/png", PNG),
    ("photo.jpg", "image/jpeg", JPEG),
    ("invoice.pdf", "application/pdf", PDF),
    ("log.txt", "text/plain", TEXT),
]
NEW = {
    "subject": "Checkout keeps failing",
    "description": "Every payment attempt ends with an error page; screenshots attached.",
}
MIB = 1024 * 1024


@pytest.fixture(scope="module")
def storage_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("attachments")


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None, storage_root: Path) -> Settings:
    return auth_settings(
        database_url=urls.app_db,
        redis_url=urls.redis,
        auth_rate_limit_per_minute=100_000,
        public_app_url="https://app.test/",
        attachments_dir=storage_root,
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="https://testserver", raise_server_exceptions=False
    ) as test:
        yield test


@pytest.fixture(scope="module")
def tokens(settings: Settings) -> AccessTokenService:
    return AccessTokenService(settings)


@pytest.fixture(scope="module")
def org(client: TestClient, tokens: AccessTokenService) -> Org:
    return build_org(client, tokens, "att")


@pytest.fixture
def customer(client: TestClient, tokens: AccessTokenService, org: Org) -> Principal:
    """A fresh customer per test, so "nothing was created" is checked on an empty history."""
    return add_customer(client, tokens, org)


# ------------------------------------------------------------------------------ helpers

FileSpec = tuple[str, str, bytes]


def files_of(*specs: FileSpec) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, content, media_type)) for name, media_type, content in specs]


def create_with(
    client: TestClient, who: Principal, *specs: FileSpec, data: dict[str, str] | None = None
) -> Any:
    return client.post(
        f"{API}/portal/tickets", data=data or NEW, files=files_of(*specs), headers=who.headers
    )


def stored_files(root: Path) -> set[Path]:
    return {path for path in root.rglob("*") if path.is_file()}


def staging(root: Path) -> list[Path]:
    return sorted((root / ".staging").glob("*")) if (root / ".staging").exists() else []


def portal_thread(client: TestClient, who: Principal, ticket_id: str) -> list[dict[str, Any]]:
    body = expect(
        client.get(f"{API}/portal/tickets/{ticket_id}/messages", headers=who.headers), 200
    )
    return list(body["items"])


def staff_thread(client: TestClient, org: Org, ticket_id: str) -> list[dict[str, Any]]:
    body = expect(client.get(f"{API}/tickets/{ticket_id}/messages", headers=org.agent.headers), 200)
    return list(body["items"])


def download(client: TestClient, who: Principal, attachment_id: str, *, portal: bool) -> Any:
    prefix = "/portal" if portal else ""
    return client.get(f"{API}{prefix}/attachments/{attachment_id}/download", headers=who.headers)


def own_tickets(client: TestClient, who: Principal) -> list[dict[str, Any]]:
    body = expect(
        client.get(f"{API}/portal/tickets", params={"limit": "100"}, headers=who.headers), 200
    )
    return list(body["items"])


def attachment_rows(urls: StackUrls, org: Org) -> int:
    with as_app(urls, org.id) as conn:
        value = scalar(conn, "SELECT count(*) FROM attachments")
    assert isinstance(value, int)
    return value


# --------------------------------------------------------------------- accepted uploads


@pytest.mark.parametrize(("name", "media_type", "content"), FORMATS, ids=[f[1] for f in FORMATS])
def test_every_accepted_format_is_stored_listed_and_downloaded_unchanged(
    client: TestClient,
    org: Org,
    customer: Principal,
    urls: StackUrls,
    name: str,
    media_type: str,
    content: bytes,
) -> None:
    created = expect(create_with(client, customer, (name, media_type, content)), 201)
    first = portal_thread(client, customer, created["id"])[0]
    assert first["body"] == NEW["description"]
    [listed] = first["attachments"]
    assert set(listed) == {"id", "filename", "content_type", "size_bytes", "created_at"}
    assert (listed["filename"], listed["content_type"], listed["size_bytes"]) == (
        name, media_type, len(content),
    )  # fmt: skip
    assert staff_thread(client, org, created["id"])[0]["attachments"] == [listed]

    for who, portal in ((customer, True), (org.agent, False), (org.admin, False)):
        response = download(client, who, listed["id"], portal=portal)
        assert response.status_code == 200, response.text
        assert response.content == content

    with as_app(urls, org.id) as conn:
        row = conn.execute(
            "SELECT sha256, size_bytes, uploaded_by, message_id FROM attachments WHERE id = %s",
            (listed["id"],),
        ).fetchone()
    assert row is not None
    assert (bytes(row[0]), row[1], row[2], str(row[3])) == (
        hashlib.sha256(content).digest(), len(content), customer.user_id, first["id"],
    )  # fmt: skip


def test_five_files_of_mixed_types_on_one_ticket_keep_their_order(
    client: TestClient, customer: Principal
) -> None:
    specs = [*FORMATS, ("second.txt", "text/plain", b"another log line\n")]
    created = expect(create_with(client, customer, *specs), 201)
    listed = portal_thread(client, customer, created["id"])[0]["attachments"]
    assert [item["filename"] for item in listed] == [spec[0] for spec in specs]


def test_files_up_to_the_limits_are_accepted(client: TestClient, customer: Principal) -> None:
    """Exactly 5 MiB in one file, and 9 MiB in two: the largest legal request."""
    big = ("big.txt", "text/plain", b"a" * (5 * MIB))
    rest = ("rest.txt", "text/plain", b"b" * (4 * MIB))
    created = expect(create_with(client, customer, big, rest), 201)
    sizes = [
        a["size_bytes"] for a in portal_thread(client, customer, created["id"])[0]["attachments"]
    ]
    assert sizes == [5 * MIB, 4 * MIB]


def test_replies_and_internal_notes_carry_files_with_their_visibility(
    client: TestClient, org: Org, customer: Principal
) -> None:
    ticket_id = str(create_ticket(client, org, customer))
    customer_reply = expect(
        client.post(f"{API}/portal/tickets/{ticket_id}/messages", data={"body": "Here is a log."},
                    files=files_of(FORMATS[3]), headers=customer.headers),
        201,
    )  # fmt: skip
    agent_reply = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages",
                    data={"body": "Try these steps.", "visibility": "public"},
                    files=files_of(FORMATS[2]), headers=org.agent.headers),
        201,
    )  # fmt: skip
    note = expect(
        client.post(f"{API}/tickets/{ticket_id}/messages",
                    data={"body": "Fraud check screenshot.", "visibility": "internal"},
                    files=files_of(FORMATS[0]), headers=org.agent.headers),
        201,
    )  # fmt: skip
    assert [a["filename"] for a in customer_reply["attachments"]] == ["log.txt"]
    assert [a["filename"] for a in agent_reply["attachments"]] == ["invoice.pdf"]
    assert (note["visibility"], [a["filename"] for a in note["attachments"]]) == (
        "internal", ["screenshot.png"],
    )  # fmt: skip

    staff = {
        m["id"]: [a["id"] for a in m["attachments"]] for m in staff_thread(client, org, ticket_id)
    }
    portal = {m["id"]: [a["id"] for a in m["attachments"]]
              for m in portal_thread(client, customer, ticket_id)}  # fmt: skip
    note_files = staff.pop(note["id"])
    assert portal == staff  # the customer sees everything except the note and its file
    assert note_files and all(file not in str(portal) for file in note_files)
    assert download(client, org.agent, note_files[0], portal=False).status_code == 200


def test_json_bodies_work_exactly_as_before_and_list_no_files(
    client: TestClient, org: Org, customer: Principal
) -> None:
    created = expect(client.post(f"{API}/portal/tickets", json=NEW, headers=customer.headers), 201)
    reply = expect(
        client.post(f"{API}/tickets/{created['id']}/messages", json={"body": "On it."},
                    headers=org.agent.headers),
        201,
    )  # fmt: skip
    assert reply["attachments"] == []
    assert [m["attachments"] for m in portal_thread(client, customer, created["id"])] == [[], []]


def test_a_multipart_body_without_files_is_a_normal_request(
    client: TestClient, customer: Principal
) -> None:
    # Field values are validated exactly like JSON: stripped, and the same minimum lengths.
    response = client.post(
        f"{API}/portal/tickets",
        files={"subject": (None, "  Spaced subject  "), "description": (None, NEW["description"])},
        headers=customer.headers,
    )
    assert expect(response, 201)["subject"] == "Spaced subject"


@pytest.mark.parametrize(
    ("data", "loc"),
    [
        ({"subject": "Hi", "description": NEW["description"]}, ["body", "subject"]),
        ({"subject": NEW["subject"]}, ["body", "description"]),
        ({**NEW, "category_id": "not-a-uuid"}, ["body", "category_id"]),
    ],
    ids=["subject-too-short", "description-missing", "category-not-uuid"],
)
def test_multipart_fields_get_the_same_validation_errors_as_json(
    client: TestClient,
    customer: Principal,
    storage_root: Path,
    data: dict[str, str],
    loc: list[str],
) -> None:
    before = stored_files(storage_root)
    response = create_with(client, customer, FORMATS[3], data=data)
    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["loc"] == loc
    json_twin = client.post(f"{API}/portal/tickets", json=data, headers=customer.headers)
    assert json_twin.json()["errors"][0]["loc"] == loc
    assert own_tickets(client, customer) == []
    assert stored_files(storage_root) == before


# ---------------------------------------------------------------------- download headers


@pytest.mark.parametrize(
    ("name", "media_type", "content", "served_type", "disposition"),
    [
        ("screenshot.png", "image/png", PNG, "image/png",
         "attachment; filename=\"screenshot.png\"; filename*=UTF-8''screenshot.png"),
        ("Café ☕ notes.txt", "text/plain", TEXT, "text/plain; charset=utf-8",
         "attachment; filename=\"Caf_ _ notes.txt\"; "
         "filename*=UTF-8''Caf%C3%A9%20%E2%98%95%20notes.txt"),
        ("invoice.pdf", "application/pdf", PDF, "application/pdf",
         "attachment; filename=\"invoice.pdf\"; filename*=UTF-8''invoice.pdf"),
    ],
    ids=["png", "unicode-text", "pdf"],
)  # fmt: skip
@pytest.mark.parametrize("portal", [True, False], ids=["portal", "staff"])
def test_downloads_are_forced_never_rendered_sniffed_framed_or_cached(
    client: TestClient,
    org: Org,
    customer: Principal,
    name: str,
    media_type: str,
    content: bytes,
    served_type: str,
    disposition: str,
    portal: bool,
) -> None:
    created = expect(create_with(client, customer, (name, media_type, content)), 201)
    attachment_id = portal_thread(client, customer, created["id"])[0]["attachments"][0]["id"]
    response = download(client, customer if portal else org.agent, attachment_id, portal=portal)
    assert response.status_code == 200, response.text
    headers = response.headers
    assert headers["content-type"] == served_type
    assert headers["content-disposition"] == disposition
    assert headers["content-length"] == str(len(content))
    assert headers["x-content-type-options"] == "nosniff"
    assert (
        headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'; sandbox"
    )
    assert headers["x-frame-options"] == "DENY"
    assert headers["cache-control"] == "private, no-store"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert headers["referrer-policy"] == "no-referrer"
    assert "etag" not in headers and "last-modified" not in headers


def test_a_file_missing_from_storage_is_404_not_a_broken_download(
    client: TestClient, org: Org, customer: Principal, storage_root: Path
) -> None:
    created = expect(create_with(client, customer, FORMATS[3]), 201)
    attachment_id = portal_thread(client, customer, created["id"])[0]["attachments"][0]["id"]
    before = stored_files(storage_root)
    expect(create_with(client, customer, FORMATS[2]), 201)
    newest = stored_files(storage_root) - before
    assert len(newest) == 1
    # Remove the first ticket's file behind the API's back.
    for path in before:
        if path.read_bytes() == TEXT:
            path.unlink()
    response = download(client, org.agent, attachment_id, portal=False)
    assert response.status_code == 404, response.text
    missing = download(client, org.agent, str(uuid.uuid4()), portal=False)
    assert response.json()["detail"] == missing.json()["detail"]


# ------------------------------------------------------------------- rejected uploads


REJECTED = [
    # (id, files, status, loc of the first error)
    ("spoofed-type-png-as-jpeg", [("photo.jpg", "image/jpeg", PNG)], 422, ["body", "files", 0]),
    ("text-claiming-png", [("photo.png", "image/png", TEXT)], 422, ["body", "files", 0]),
    ("pdf-claiming-text", [("notes.txt", "text/plain", PDF)], 422, ["body", "files", 0]),
    ("invalid-signature", [("doc.pdf", "application/pdf", b"%PDX-1.4 broken")], 422,
     ["body", "files", 0]),
    ("executable-declared", [("setup.exe", "application/x-msdownload", b"MZ\x90\x00" * 8)], 422,
     ["body", "files", 0]),
    ("executable-as-png", [("photo.png", "image/png", b"MZ\x90\x00" * 8)], 422,
     ["body", "files", 0]),
    ("executable-name", [("photo.png.exe", "image/png", PNG)], 422, ["body", "files", 0]),
    ("unsupported-gif", [("anim.gif", "image/gif", b"GIF89a" + bytes(16))], 422,
     ["body", "files", 0]),
    ("unsupported-svg", [("icon.svg", "image/svg+xml", b"<svg onload=alert(1)>")], 422,
     ["body", "files", 0]),
    ("html-as-text", [("page.html", "text/plain", b"<script>alert(1)</script>")], 422,
     ["body", "files", 0]),
    ("invalid-utf8", [("notes.txt", "text/plain", b"caf\xe9")], 422, ["body", "files", 0]),
    ("nul-byte", [("notes.txt", "text/plain", b"a\x00b")], 422, ["body", "files", 0]),
    ("empty-file", [("empty.txt", "text/plain", b"")], 422, ["body", "files", 0]),
    ("path-traversal", [("../../etc/passwd.txt", "text/plain", TEXT)], 422,
     ["body", "files", 0]),
    ("control-character", [("log\r\nX-Injected: 1.txt", "text/plain", TEXT)], 422,
     ["body", "files", 0]),
    ("bidi-override", [("invoice\u202efdp.txt", "text/plain", TEXT)], 422,
     ["body", "files", 0]),
    ("second-file-bad", [FORMATS[3], ("x.png", "image/png", TEXT)], 422, ["body", "files", 1]),
    ("six-files", [FORMATS[3]] * 6, 422, ["body", "files"]),
    ("file-over-5-mib", [("big.txt", "text/plain", b"a" * (5 * MIB + 1))], 413,
     ["body", "files", 0]),
    ("files-over-9-mib", [("a.txt", "text/plain", b"a" * (5 * MIB)),
                          ("b.txt", "text/plain", b"b" * (4 * MIB + 1))], 413, ["body", "files"]),
    ("request-over-9-5-mib", [("a.txt", "text/plain", b"a" * (5 * MIB))] * 2, 413, None),
]  # fmt: skip


@pytest.mark.parametrize(
    ("specs", "status", "loc"), [case[1:] for case in REJECTED], ids=[c[0] for c in REJECTED]
)
@pytest.mark.parametrize("route", ["create", "customer-reply", "staff-reply"])
def test_a_rejected_upload_creates_nothing_and_leaves_no_file(
    client: TestClient,
    org: Org,
    customer: Principal,
    storage_root: Path,
    urls: StackUrls,
    specs: list[FileSpec],
    status: int,
    loc: list[str | int] | None,
    route: str,
) -> None:
    ticket_id = create_ticket(client, org, customer) if route != "create" else None
    before = (stored_files(storage_root), attachment_rows(urls, org), own_tickets(client, customer))
    if route == "create":
        response = create_with(client, customer, *specs)
    elif route == "customer-reply":
        response = client.post(f"{API}/portal/tickets/{ticket_id}/messages",
                               data={"body": "See attached."}, files=files_of(*specs),
                               headers=customer.headers)  # fmt: skip
    else:
        response = client.post(f"{API}/tickets/{ticket_id}/messages",
                               data={"body": "See attached.", "visibility": "internal"},
                               files=files_of(*specs), headers=org.agent.headers)  # fmt: skip
    assert response.status_code == status, response.text
    problem = response.json()
    assert problem["type"].endswith("content-too-large" if status == 413 else "validation-error")
    if loc is not None:
        assert problem["errors"][0]["loc"] == loc
    assert "\\x" not in problem["detail"] and "MZ" not in response.text  # no content echoed
    after = (stored_files(storage_root), attachment_rows(urls, org), own_tickets(client, customer))
    assert after == before, "a rejected upload created something"
    assert staging(storage_root) == []
    if ticket_id is not None:  # the reply itself was not recorded either
        assert len(staff_thread(client, org, str(ticket_id))) == 1


def test_a_body_cut_short_by_a_proxy_is_refused(
    client: TestClient, customer: Principal, storage_root: Path
) -> None:
    """What the Next.js proxy does to bodies over 10 MiB: the end, with the closing boundary,
    is missing."""
    boundary = "cut-boundary"
    raw = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="subject"\r\n\r\n'
        f"{NEW['subject']}\r\n--{boundary}\r\nContent-Disposition: form-data; "
        f'name="description"\r\n\r\n{NEW["description"]}\r\n--{boundary}\r\n'
        'Content-Disposition: form-data; name="files"; filename="log.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode() + TEXT
    before = stored_files(storage_root)
    response = client.post(
        f"{API}/portal/tickets",
        content=raw,
        headers={**customer.headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 400, response.text
    assert "incomplete" in response.json()["detail"]
    assert own_tickets(client, customer) == []
    assert stored_files(storage_root) == before
    assert staging(storage_root) == []


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "application/xml"]
)
def test_other_body_types_are_415(
    client: TestClient, customer: Principal, content_type: str
) -> None:
    response = client.post(
        f"{API}/portal/tickets",
        content=b"subject=x",
        headers={**customer.headers, "Content-Type": content_type},
    )
    assert response.status_code == 415, response.text
    assert own_tickets(client, customer) == []


# ---------------------------------------------------- failures after the files were staged


def test_a_refusal_by_the_service_leaves_no_file(
    client: TestClient,
    org: Org,
    customer: Principal,
    tokens: AccessTokenService,
    storage_root: Path,
    urls: StackUrls,
) -> None:
    ticket_id = create_ticket(client, org, customer)
    before = (stored_files(storage_root), attachment_rows(urls, org))
    intruder = add_customer(client, tokens, org)
    foreign = client.post(f"{API}/portal/tickets/{ticket_id}/messages", data={"body": "Mine?"},
                          files=files_of(FORMATS[3]), headers=intruder.headers)  # fmt: skip
    assert foreign.status_code == 404, foreign.text
    missing = client.post(f"{API}/tickets/{uuid.uuid4()}/messages", data={"body": "Hello"},
                          files=files_of(FORMATS[3]), headers=org.agent.headers)  # fmt: skip
    assert missing.status_code == 404, missing.text
    for target in ("in_progress", "resolved", "closed"):
        current = expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)
        headers = {**org.admin.headers, "If-Match": f'"{current["version"]}"'}
        expect(
            client.post(
                f"{API}/tickets/{ticket_id}/status", json={"status": target}, headers=headers
            ),
            200,
        )
    closed = client.post(f"{API}/portal/tickets/{ticket_id}/messages", data={"body": "Again"},
                         files=files_of(FORMATS[3]), headers=customer.headers)  # fmt: skip
    assert closed.status_code == 409, closed.text
    assert (stored_files(storage_root), attachment_rows(urls, org)) == before
    assert staging(storage_root) == []


def test_a_storage_failure_on_the_second_file_removes_the_first_and_creates_nothing(
    client: TestClient,
    org: Org,
    customer: Principal,
    storage_root: Path,
    urls: StackUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = LocalDiskStorage.promote
    calls: list[str] = []

    async def failing_promote(self: LocalDiskStorage, staged: Any, key: str, org_id: Any) -> None:
        calls.append(key)
        if len(calls) == 2:
            raise OSError("disk full")
        await original(self, staged, key, org_id)

    monkeypatch.setattr(LocalDiskStorage, "promote", failing_promote)
    before = (stored_files(storage_root), attachment_rows(urls, org))
    response = create_with(client, customer, FORMATS[3], FORMATS[2])
    assert response.status_code == 500, response.text
    assert len(calls) == 2  # the first file had been stored when the second failed
    assert (stored_files(storage_root), attachment_rows(urls, org)) == before
    assert own_tickets(client, customer) == []
    assert staging(storage_root) == []


def test_a_failed_commit_removes_every_stored_file(
    client: TestClient,
    org: Org,
    customer: Principal,
    storage_root: Path,
    urls: StackUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = AsyncSession.commit
    seen_files: list[set[Path]] = []
    before = (stored_files(storage_root), attachment_rows(urls, org))

    async def failing_commit(self: AsyncSession) -> None:
        # Fail the commit that comes after the files were moved into place (and only that).
        current = stored_files(storage_root)
        if current - before[0] and not seen_files:
            seen_files.append(current)
            raise RuntimeError("the database went away")
        await original(self)

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    response = create_with(client, customer, FORMATS[3], FORMATS[0])
    monkeypatch.setattr(AsyncSession, "commit", original)
    assert response.status_code == 500, response.text
    assert len(seen_files[0] - before[0]) == 2  # both files were in place at commit time
    assert (stored_files(storage_root), attachment_rows(urls, org)) == before
    assert own_tickets(client, customer) == []
    assert staging(storage_root) == []


# --------------------------------------------------------------------- the feature switch


def test_disabled_attachments_refuse_files_but_nothing_else(
    settings: Settings, org: Org, customer: Principal, storage_root: Path, client: TestClient
) -> None:
    existing = expect(create_with(client, customer, FORMATS[3]), 201)
    existing_file = portal_thread(client, customer, existing["id"])[0]["attachments"][0]["id"]
    disabled = settings.model_copy(update={"attachments_enabled": False})
    with TestClient(
        create_app(disabled), base_url="https://testserver", raise_server_exceptions=False
    ) as off:
        before = stored_files(storage_root)
        refused = [
            create_with(off, customer, FORMATS[0]),
            off.post(f"{API}/portal/tickets/{existing['id']}/messages", data={"body": "Log."},
                     files=files_of(FORMATS[3]), headers=customer.headers),
            off.post(f"{API}/tickets/{existing['id']}/messages", data={"body": "Note."},
                     files=files_of(FORMATS[3]), headers=org.agent.headers),
        ]  # fmt: skip
        for response in refused:
            assert response.status_code == 403, response.text
            problem = response.json()
            assert problem["type"].endswith("#attachments-disabled")
            assert problem["title"] == "Attachments disabled"
            assert "turned off" in problem["detail"]
        assert stored_files(storage_root) == before
        assert staging(storage_root) == []
        assert len(own_tickets(off, customer)) == 1  # only the ticket made before

        # Without files everything works, and stored files stay downloadable.
        expect(off.post(f"{API}/portal/tickets", json=NEW, headers=customer.headers), 201)
        expect(
            off.post(f"{API}/portal/tickets", files={"subject": (None, NEW["subject"]),
                     "description": (None, NEW["description"])}, headers=customer.headers),
            201,
        )  # fmt: skip
        kept = download(off, customer, existing_file, portal=True)
        assert (kept.status_code, kept.content) == (200, TEXT)
