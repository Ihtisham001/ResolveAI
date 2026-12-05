"""Offline tests of the gold-set tools (P5-T3): synthetic ABCD-shaped fixtures, no dataset."""

import csv
import json
import re

import pytest

from resolveai_ml.gold import ingest, report
from resolveai_ml.gold.paths import (
    GUIDE_PATH,
    LABEL_COLUMNS,
    LABELLING_DIR,
    REPORT_DIR,
    SAMPLE_COLUMNS,
    SAMPLE_PATH,
    batch_id,
    labels_path,
    read_csv,
    write_csv,
)
from resolveai_ml.gold.sample import (
    PER_CATEGORY,
    SECOND_PASS_SIZE,
    batch_script,
    build,
    candidates,
    draw,
    keyed,
    sample_rows,
)
from resolveai_ml.labels import CATEGORIES

SUBFLOW = {
    "payment_issues": ("order_issue", "status_mystery_fee_1"),
    "delivery_issues": ("shipping_issue", "missing_2"),
    "refund_requests": ("product_defect", "refund_status_1"),
    "account_access": ("account_access", "recover_password_3"),
    "subscription_issues": ("subscription_inquiry", "status_due_date_1"),
    "general_enquiries": ("storewide_query", "policy_1"),
    "technical_problems": ("troubleshoot_site", "slow_speed_2"),
    "product_complaints": ("product_defect", "return_stain_1"),
    "open": ("order_issue", "manage_cancel_1"),
}


def conversation(convo_id: int, stratum: str, text: str) -> dict[str, object]:
    flow, subflow = SUBFLOW[stratum]
    return {
        "convo_id": convo_id,
        "scenario": {"flow": flow, "subflow": subflow, "personal": {}, "order": {}},
        "original": [["customer", text], ["action", "pull up account"], ["customer", "later"]],
    }


def fixture_data(per_stratum: int = 6) -> dict[str, list[dict[str, object]]]:
    data: dict[str, list[dict[str, object]]] = {"train": [], "dev": [], "test": []}
    convo_id = 1
    for stratum in SUBFLOW:
        for i in range(per_stratum):
            split = ("dev", "test")[i % 2]
            data[split].append(conversation(convo_id, stratum, f"{stratum} problem number {i}"))
            convo_id += 1
    data["train"].append(conversation(999, "payment_issues", "train is never sampled"))
    data["test"].append(conversation(1000, "payment_issues", "hello my name is"))  # no content
    # Same normalised text as payment ticket 0: only one of the two may be chosen.
    data["dev"].append(conversation(1001, "payment_issues", "PAYMENT_ISSUES  problem number 0"))
    return data


SMALL = {"per_category": 4, "second_pass_per_category": 1, "second_pass_size": 10}


def test_pool_excludes_train_open_and_empty_tickets() -> None:
    pool = candidates(fixture_data())
    ids = {c["convo_id"] for c in pool}
    assert 999 not in ids and 1000 not in ids
    assert {c["stratum"] for c in pool} == set(CATEGORIES)
    assert len(pool) == 8 * 6 + 1
    assert pool == sorted(pool, key=lambda c: (c["split"], c["convo_id"]))


def test_draw_is_deterministic_balanced_and_distinct() -> None:
    pool = candidates(fixture_data())
    chosen, second = draw(pool, **SMALL)
    again, second_again = draw(candidates(fixture_data()), **SMALL)
    assert chosen == again and second == second_again
    assert len(chosen) == 32
    assert all(sum(c["stratum"] == cat for c in chosen) == 4 for cat in CATEGORIES)
    tickets = [" ".join(c["ticket"].casefold().split()) for c in chosen]
    assert len(set(tickets)) == len(tickets)
    assert len(second) == 10 and len({c["convo_id"] for c in second}) == 10
    assert {c["convo_id"] for c in second} <= {c["convo_id"] for c in chosen}
    per = sorted(sum(c["stratum"] == cat for c in second) for cat in CATEGORIES)
    assert per == [1] * 6 + [2] * 2


def test_draw_fails_loudly_when_a_stratum_is_too_small() -> None:
    with pytest.raises(ValueError, match="distinct tickets"):
        draw(candidates(fixture_data(per_stratum=3)), **SMALL)


def test_keys_are_opaque_positions_and_sample_rows_carry_no_text() -> None:
    chosen, second = draw(candidates(fixture_data()), **SMALL)
    pass1, pass2 = keyed(chosen, 1, "p1"), keyed(second, 2, "p2")
    assert [k for k, _ in pass1] == [f"p1-{i:03d}" for i in range(1, 33)]
    rows = sample_rows(pass1, pass2)
    assert set(rows[0]) == set(SAMPLE_COLUMNS)
    assert sum(bool(r["pass2_key"]) for r in rows) == 10


def test_batch_holds_only_keys_and_text_and_escapes_script_end(tmp_path) -> None:
    items = [("p1-001", {"convo_id": 7, "stratum": "refund_requests", "ticket": "a </script> b"})]
    script = batch_script(b"sample", 1, items, "guide")
    assert "</script>" not in script and 'refund_requests"' not in script.split('"items"')[1]
    path = tmp_path / "batch-pass1.js"
    path.write_text(script, encoding="utf-8")
    batch = ingest.read_batch(path)
    assert batch["items"] == [{"key": "p1-001", "text": "a </script> b"}]
    assert batch["batch_id"] == batch_id(b"sample", 1)


def test_build_refuses_to_overwrite_a_different_committed_sample(tmp_path) -> None:
    sample_path = tmp_path / "gold" / "sample.csv"
    guide = tmp_path / "GUIDE.md"
    guide.write_text("guide", encoding="utf-8")
    data = fixture_data(per_stratum=80)
    build(data, sample_path, tmp_path, guide, log=lambda _: None)
    first = sample_path.read_bytes()
    build(data, sample_path, tmp_path, guide, log=lambda _: None)  # same draw: fine
    assert sample_path.read_bytes() == first
    assert len(read_csv(sample_path)) == 600
    sample_path.write_bytes(first.replace(b"p1-001", b"p1-999"))
    with pytest.raises(RuntimeError, match="differs from a fresh draw"):
        build(data, sample_path, tmp_path, guide, log=lambda _: None)


# --- import -------------------------------------------------------------------------------

SAMPLE = [
    {"convo_id": "10", "split": "dev", "stratum": "payment_issues", "pass1_key": "p1-002",
     "pass2_key": "p2-001"},
    {"convo_id": "11", "split": "test", "stratum": "refund_requests", "pass1_key": "p1-001",
     "pass2_key": ""},
]  # fmt: skip
SAMPLE_BYTES = b"fixture sample"


def export(pass_no: int, items: list[dict[str, object]]) -> dict[str, object]:
    return {"batch_id": batch_id(SAMPLE_BYTES, pass_no), "pass": pass_no, "items": items}


def item(key: str, category: str = "payment_issues", **extra: object) -> dict[str, object]:
    return {"key": key, "category": category, "sentiment": "neutral",
            "labelled_at": "2026-12-05T10:00:00.000Z", **extra}  # fmt: skip


def test_valid_export_becomes_rows_by_conversation() -> None:
    rows = ingest.validate(
        export(1, [item("p1-001", "unclear", note=" no  request "), item("p1-002")]),
        1,
        SAMPLE,
        SAMPLE_BYTES,
    )
    assert rows == [
        {"convo_id": "10", "category": "payment_issues", "sentiment": "neutral", "note": "",
         "labelled_on": "2026-12-05"},
        {"convo_id": "11", "category": "unclear", "sentiment": "neutral", "note": "no request",
         "labelled_on": "2026-12-05"},
    ]  # fmt: skip
    assert set(rows[0]) == set(LABEL_COLUMNS)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({**export(1, [item("p1-001"), item("p1-002")]), "batch_id": "x-p1"}, "different sample"),
        (export(1, [item("p1-001")]), "1 tickets are not labelled: p1-002"),
        (export(1, [item("p1-001"), item("p1-001"), item("p1-002")]), "labelled twice"),
        (export(1, [item("p1-001"), item("p1-002"), item("p1-003")]), "not a ticket of pass 1"),
        (export(1, [item("p1-001", "billing"), item("p1-002")]), "category 'billing'"),
        (export(1, [item("p1-001", sentiment="angry"), item("p1-002")]), "sentiment 'angry'"),
        (export(1, [item("p1-001", note="x" * 201), item("p1-002")]), "at most 200"),
        (export(1, [item("p1-001", labelled_at="soon"), item("p1-002")]), "not a timestamp"),
        ({**export(1, [item("p1-001"), item("p1-002")]), "pass": 2}, "not pass 1"),
        ([], "not a JSON object"),
    ],
)
def test_invalid_exports_are_rejected(payload: object, message: str) -> None:
    with pytest.raises(ingest.LabelImportError, match=re.escape(message)):
        ingest.validate(payload, 1, SAMPLE, SAMPLE_BYTES)


def test_notes_quoting_the_ticket_are_rejected() -> None:
    texts = {"p1-001": "Hi, I was charged twice for my order last week and want it fixed"}
    quoted = item("p1-001", note="charged twice for my order last week")
    with pytest.raises(ingest.LabelImportError, match="quotes the ticket"):
        ingest.validate(export(1, [quoted, item("p1-002")]), 1, SAMPLE, SAMPLE_BYTES, texts)
    fine = item("p1-001", note="rule 2: payment, not technical")
    ingest.validate(export(1, [fine, item("p1-002")]), 1, SAMPLE, SAMPLE_BYTES, texts)


def test_second_pass_needs_the_first_and_a_three_day_gap() -> None:
    first = [{"convo_id": "10", "labelled_on": "2026-12-05"}]
    early = export(2, [item("p2-001", labelled_at="2026-12-07T09:00:00Z")])
    with pytest.raises(ingest.LabelImportError, match="import pass 1 before pass 2"):
        ingest.validate(early, 2, SAMPLE, SAMPLE_BYTES)
    with pytest.raises(ingest.LabelImportError, match="2 days after its first label"):
        ingest.validate(early, 2, SAMPLE, SAMPLE_BYTES, first_pass=first)
    late = export(2, [item("p2-001", labelled_at="2026-12-08T09:00:00Z")])
    assert ingest.validate(late, 2, SAMPLE, SAMPLE_BYTES, first_pass=first)[0]["convo_id"] == "10"


def test_import_writes_csv_and_will_not_overwrite_without_replace(tmp_path) -> None:
    sample_path = tmp_path / "sample.csv"
    write_csv(sample_path, SAMPLE_COLUMNS, SAMPLE)  # type: ignore[arg-type]
    payload = export(1, [item("p1-001"), item("p1-002")])
    payload["batch_id"] = batch_id(sample_path.read_bytes(), 1)
    exported = tmp_path / "export.json"
    exported.write_text(json.dumps(payload), encoding="utf-8")
    kwargs = {"sample_path": sample_path, "gold_dir": tmp_path, "labelling_dir": tmp_path}
    out = ingest.import_export(exported, 1, **kwargs)
    assert [r["convo_id"] for r in read_csv(out)] == ["10", "11"]
    with pytest.raises(ingest.LabelImportError, match="--replace"):
        ingest.import_export(exported, 1, **kwargs)
    ingest.import_export(exported, 1, replace=True, **kwargs)


# --- report -------------------------------------------------------------------------------


def labels(*rows: tuple[str, str, str, str]) -> list[dict[str, str]]:
    return [
        {"convo_id": c, "category": cat, "sentiment": s, "note": "", "labelled_on": day}
        for c, cat, s, day in rows
    ]


REPORT_SAMPLE = [
    {"convo_id": str(i), "split": "dev", "stratum": stratum, "pass1_key": f"p1-{i:03d}",
     "pass2_key": f"p2-{i:03d}" if i <= 4 else ""}
    for i, stratum in enumerate(
        ["payment_issues"] * 2 + ["delivery_issues"] * 2 + ["refund_requests"],
        start=1,
    )
]  # fmt: skip
PASS1 = labels(
    ("1", "payment_issues", "neutral", "2026-12-05"),
    ("2", "technical_problems", "negative", "2026-12-05"),
    ("3", "delivery_issues", "neutral", "2026-12-06"),
    ("4", "unclear", "neutral", "2026-12-06"),
    ("5", "product_complaints", "positive", "2026-12-06"),
)


def test_report_agreement_with_the_provisional_mapping() -> None:
    result = report.compute(REPORT_SAMPLE, PASS1)
    prov = result["provisional"]
    assert (prov["agree"], prov["compared"], prov["share"]) == (2, 4, 0.5)
    assert prov["per_stratum"]["delivery_issues"] == {
        "tickets": 2, "unclear": 1, "agree": 1, "share": 1.0
    }  # fmt: skip
    assert prov["per_stratum"]["account_access"]["share"] is None
    assert prov["disagreements"] == {
        "payment_issues → technical_problems": [2],
        "refund_requests → product_complaints": [5],
    }
    assert prov["confusion"]["delivery_issues"]["unclear"] == 1
    assert result["pass1"]["category"]["unclear"] == 1
    assert result["pass1"]["first_day"] == "2026-12-05" and result["pass2"] is None
    assert "Pending" in report.render(result)


def test_report_kappa_on_the_second_pass() -> None:
    pass2 = labels(
        ("1", "payment_issues", "neutral", "2026-12-09"),
        ("2", "payment_issues", "negative", "2026-12-09"),
        ("3", "delivery_issues", "neutral", "2026-12-10"),
        ("4", "unclear", "negative", "2026-12-10"),
    )
    p2 = report.compute(REPORT_SAMPLE, PASS1, pass2)["pass2"]
    # category: 3 of 4 agree; p_o = .75, p_e = (1·2 + 1·0 + 1·1 + 1·1)/16 = .25 → κ = 2/3
    assert p2["category"]["kappa"] == 0.667 and p2["category"]["agree"] == 3
    assert p2["category"]["disagreements"] == [[2, "technical_problems", "payment_issues"]]
    # sentiment: 3 of 4; p_e = (3·2 + 1·2)/16 = .5 → κ = .5
    assert p2["sentiment"]["kappa"] == 0.5
    assert p2["min_gap_days"] == 4
    text = report.render(report.compute(REPORT_SAMPLE, PASS1, pass2))
    assert "0.667" in text and "2: technical_problems → payment_issues" in text


def test_report_rejects_labels_that_do_not_cover_the_sample() -> None:
    with pytest.raises(ValueError, match="cover exactly"):
        report.compute(REPORT_SAMPLE, PASS1[:4])


# --- committed files ----------------------------------------------------------------------


def test_committed_sample_matches_the_specification() -> None:
    with SAMPLE_PATH.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == SAMPLE_COLUMNS  # ids only: no text column
        rows = list(reader)
    assert len(rows) == PER_CATEGORY * len(CATEGORIES)
    assert all(sum(r["stratum"] == c for r in rows) == PER_CATEGORY for c in CATEGORIES)
    assert {r["split"] for r in rows} <= {"dev", "test"}
    assert len({r["convo_id"] for r in rows}) == len(rows)
    assert sorted(r["pass1_key"] for r in rows) == [f"p1-{i:03d}" for i in range(1, 601)]
    second = sorted(r["pass2_key"] for r in rows if r["pass2_key"])
    assert second == [f"p2-{i:03d}" for i in range(1, SECOND_PASS_SIZE + 1)]


def test_committed_report_matches_committed_labels() -> None:
    if not labels_path(1).exists():
        pytest.skip("no human labels: labelling deferred (GOLD_SET.md)")
    second = labels_path(2)
    result = report.compute(
        read_csv(SAMPLE_PATH),
        read_csv(labels_path(1)),
        read_csv(second) if second.exists() else None,
    )
    assert json.loads((REPORT_DIR / "stats.json").read_text(encoding="utf-8")) == json.loads(
        json.dumps(result)
    )
    assert (REPORT_DIR / "GOLD_REPORT.md").read_text(encoding="utf-8") == report.render(result)


def test_guide_and_page_agree_on_keys_and_never_show_the_stratum() -> None:
    guide = GUIDE_PATH.read_text(encoding="utf-8")
    names = re.findall(r"^\| ([1-8]) \| ([A-Z][a-z]+ [A-Z][a-z]+) \|", guide, flags=re.M)
    assert [int(k) for k, _ in names] == list(range(1, 9))
    assert [n.lower().replace(" ", "_") for _, n in names] == list(CATEGORIES)
    for rule in range(1, 8):
        assert f"\n{rule}. **" in guide
    app = (LABELLING_DIR / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in app
    assert not re.search(r"\.(convo_id|stratum|flow|subflow)\b", app)
    page = (LABELLING_DIR / "index.html").read_text(encoding="utf-8")
    assert "default-src 'none'" in page


# --- local labelling server ----------------------------------------------------------------


@pytest.fixture
def server(tmp_path):
    import threading

    from resolveai_ml.gold import serve

    for name in ("index.html", "app.js", "style.css"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    items = [(f"p1-00{i}", {"convo_id": i, "stratum": "x", "ticket": f"text {i}"}) for i in (1, 2)]
    (tmp_path / "batch-pass1.js").write_text(
        batch_script(b"sample", 1, items, "guide"), encoding="utf-8"
    )
    httpd = serve.make_server(0, tmp_path)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd, tmp_path
    httpd.shutdown()
    httpd.server_close()


def call(httpd, method: str, path: str, body: object = None, **headers: str):
    import http.client

    port = httpd.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    data = json.dumps(body).encode() if body is not None else None
    sent = {"Content-Type": "application/json", **headers} if data else headers
    conn.request(method, path, body=data, headers=sent)
    response = conn.getresponse()
    status, text = response.status, response.read()
    conn.close()
    return status, text


def progress(*entries: tuple[str, str, str]) -> dict[str, object]:
    return {"batch_id": batch_id(b"sample", 1), "pass": 1, "items": [
        {"key": k, "category": c, "sentiment": "neutral", "labelled_at": t} for k, c, t in entries
    ]}  # fmt: skip


def test_server_serves_only_the_page_files(server) -> None:
    httpd, _ = server
    assert call(httpd, "GET", "/")[0] == 200
    assert call(httpd, "GET", "/batch-pass1.js")[0] == 200
    for path in ("/../gold/sample.csv", "/GUIDE.md", "/progress-pass1.json", "/batch-pass2.js"):
        assert call(httpd, "GET", path)[0] == 404
    assert call(httpd, "GET", "/", Host="evil.example:80")[0] == 403


def test_server_saves_merges_and_never_loses_labels(server) -> None:
    httpd, folder = server
    early, late = "2026-12-06T10:00:00Z", "2026-12-06T11:00:00Z"
    status, _ = call(
        httpd,
        "POST",
        "/progress?pass=1",
        progress(("p1-001", "payment_issues", early), ("p1-002", "unclear", late)),
    )
    assert status == 200
    # A stale tab sends one older label and nothing else: the saved labels survive.
    status, text = call(httpd, "POST", "/progress?pass=1",
                        progress(("p1-002", "refund_requests", early)))  # fmt: skip
    assert status == 200 and json.loads(text)["saved"] == 2
    saved = json.loads((folder / "progress-pass1.json").read_text(encoding="utf-8"))
    assert saved["batch_id"] == batch_id(b"sample", 1)
    assert {i["key"]: i["category"] for i in saved["items"]} == {
        "p1-001": "payment_issues", "p1-002": "unclear"}  # fmt: skip
    assert (folder / "progress-pass1.bak").exists()
    status, text = call(httpd, "GET", "/progress?pass=1")
    assert status == 200 and len(json.loads(text)["items"]) == 2


def test_server_rejects_foreign_or_malformed_saves(server) -> None:
    httpd, folder = server
    good = progress(("p1-001", "payment_issues", "2026-12-06T10:00:00Z"))
    assert call(httpd, "POST", "/progress?pass=1", {**good, "batch_id": "other-p1"})[0] == 400
    assert call(httpd, "POST", "/progress?pass=1", progress(("p9-999", "x", "t")))[0] == 400
    assert call(httpd, "POST", "/progress?pass=2", good)[0] == 400  # no pass-2 batch here
    assert call(httpd, "POST", "/progress?pass=1", good, Origin="https://evil.example")[0] == 403
    assert call(httpd, "POST", "/progress?pass=1", good, **{"Content-Type": "text/plain"})[0] == 415
    assert not (folder / "progress-pass1.json").exists()


def test_saved_progress_is_what_import_reads(tmp_path) -> None:
    from resolveai_ml.gold import __main__ as cli
    from resolveai_ml.gold import serve
    from resolveai_ml.gold.paths import progress_path

    sample_path = tmp_path / "sample.csv"
    write_csv(sample_path, SAMPLE_COLUMNS, SAMPLE)  # type: ignore[arg-type]
    payload = export(1, [item("p1-001"), item("p1-002")])
    payload["batch_id"] = batch_id(sample_path.read_bytes(), 1)
    saved = progress_path(1, tmp_path)
    serve.write_progress(saved, serve.merge(None, payload))
    kwargs = {"sample_path": sample_path, "gold_dir": tmp_path, "labelling_dir": tmp_path}
    out = ingest.import_export(saved, 1, **kwargs)
    assert [r["convo_id"] for r in read_csv(out)] == ["10", "11"]
    assert cli.main(["import", str(tmp_path / "missing.json"), "--pass", "1"]) == 1
