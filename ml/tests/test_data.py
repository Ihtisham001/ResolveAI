"""Offline tests of dataset acquisition and verification (P5-T1). No test touches the network."""

import gzip
import hashlib
import io
import json
import subprocess
from pathlib import Path

import pytest

from resolveai_ml.data import acquire as acq
from resolveai_ml.data.sources import MANIFEST_PATH, ML_ROOT, SOURCES, Source, SourceFile
from resolveai_ml.data.verify import VerificationError, abcd_stats, csv_stats, verify_all

COLUMNS = ("flags", "instruction", "category", "intent", "response")
CSV = (
    b"flags,instruction,category,intent,response\n"
    b'B,"I want a refund",REFUND,get_refund,"Sure."\n'
    b'B,"i want a  REFUND",REFUND,get_refund,"Sure."\n'
    b'BL,"where is my order {{Order Number}}",ORDER,track_order,"Here."\n'
    b'B,,ACCOUNT,recover_password,""\n'
)


def source(url: str = "https://example.test/d.csv", max_bytes: int = 10_000) -> Source:
    return Source(
        id="DX",
        title="Test",
        homepage="https://example.test",
        revision="abc123",
        licence="CC0-1.0",
        licence_url="https://example.test/licence",
        files=(SourceFile(name="d.csv", url=url, max_bytes=max_bytes),),
        expected_columns=COLUMNS,
    )


def opener_for(body: bytes, calls: list[str] | None = None) -> acq.Opener:
    def opener(url: str) -> io.BytesIO:
        if calls is not None:
            calls.append(url)
        return io.BytesIO(body)

    return opener


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    return {"raw_dir": tmp_path / "raw", "manifest_path": tmp_path / "manifest.json"}


def test_csv_stats_measures_the_file(tmp_path: Path) -> None:
    path = tmp_path / "d.csv"
    path.write_bytes(CSV)
    stats = csv_stats(path, COLUMNS)
    assert stats["rows"] == 4
    assert stats["empty_cells"] == {
        "flags": 0,
        "instruction": 1,
        "category": 0,
        "intent": 0,
        "response": 1,
    }
    assert stats["label_counts"]["category"] == {"ACCOUNT": 1, "ORDER": 1, "REFUND": 2}
    assert stats["intents_by_category"]["REFUND"] == ["get_refund"]
    assert stats["duplicate_texts"] == {"rows": 1, "distinct_texts": 3}


def test_csv_stats_refuses_unexpected_columns_and_bad_encoding(tmp_path: Path) -> None:
    path = tmp_path / "d.csv"
    path.write_bytes(b"text,label\nhello,x\n")
    with pytest.raises(VerificationError, match="columns"):
        csv_stats(path, COLUMNS)
    path.write_bytes(CSV.replace(b"Sure.", b"\xff\xfe", 1))
    with pytest.raises(VerificationError, match="UTF-8"):
        csv_stats(path, COLUMNS)


def test_an_unpinned_download_is_refused_without_pin(paths: dict[str, Path]) -> None:
    calls: list[str] = []
    with pytest.raises(acq.AcquisitionError, match="--pin"):
        acq.acquire(source(), opener=opener_for(CSV, calls), **paths)
    assert calls == []


def test_pin_records_checksum_size_and_stats(paths: dict[str, Path]) -> None:
    entry = acq.acquire(source(), pin=True, opener=opener_for(CSV), today="2026-12-05", **paths)
    file = entry["files"][0]
    assert file["sha256"] == hashlib.sha256(CSV).hexdigest()
    assert file["bytes"] == len(CSV)
    assert entry["revision"] == "abc123"
    assert entry["retrieved_at"] == "2026-12-05"
    assert entry["stats"]["d.csv"]["rows"] == 4
    saved = json.loads(paths["manifest_path"].read_text())
    assert saved["datasets"]["DX"] == entry
    assert (paths["raw_dir"] / "DX" / "d.csv").read_bytes() == CSV


def test_a_verified_file_is_not_downloaded_again(paths: dict[str, Path]) -> None:
    acq.acquire(source(), pin=True, opener=opener_for(CSV), today="2026-12-05", **paths)
    calls: list[str] = []
    entry = acq.acquire(source(), opener=opener_for(CSV, calls), today="2027-01-01", **paths)
    assert calls == []
    assert entry["retrieved_at"] == "2026-12-05"  # unchanged files keep their retrieval date


def test_a_checksum_mismatch_is_refused_and_leaves_nothing(paths: dict[str, Path]) -> None:
    acq.acquire(source(), pin=True, opener=opener_for(CSV), **paths)
    target = paths["raw_dir"] / "DX" / "d.csv"
    target.unlink()
    with pytest.raises(acq.AcquisitionError, match="does not match"):
        acq.acquire(source(), opener=opener_for(CSV + b"tampered\n"), **paths)
    assert list((paths["raw_dir"] / "DX").iterdir()) == []


def test_oversized_and_non_https_downloads_are_refused(paths: dict[str, Path]) -> None:
    with pytest.raises(acq.AcquisitionError, match="larger than"):
        acq.acquire(source(max_bytes=10), pin=True, opener=opener_for(CSV), **paths)
    assert list((paths["raw_dir"] / "DX").iterdir()) == []
    with pytest.raises(acq.AcquisitionError, match="non-HTTPS"):
        acq.acquire(source(url="http://example.test/d.csv"), pin=True, **paths)


def test_the_committed_manifest_pins_every_approved_file() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert set(manifest["datasets"]) == set(SOURCES)
    for dataset_id, entry in manifest["datasets"].items():
        source_ = SOURCES[dataset_id]
        assert entry["revision"] == source_.revision
        assert entry["licence"] == source_.licence
        assert [f["name"] for f in entry["files"]] == [f.name for f in source_.files]
        for file in entry["files"]:
            assert len(file["sha256"]) == 64
            assert file["bytes"] > 0
            stats = entry["stats"][file["name"]]
            assert stats.get("rows", stats.get("conversations", len(stats.get("emotions", []))))


def test_verify_reports_missing_and_changed_files(tmp_path: Path) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    problems = verify_all(path, tmp_path / "raw")
    assert problems and all("not acquired" in p for p in problems)

    name = manifest["datasets"]["D1"]["files"][0]["name"]
    (tmp_path / "raw" / "D1").mkdir(parents=True)
    (tmp_path / "raw" / "D1" / name).write_bytes(b"not the dataset")
    assert f"D1/{name}: sha256 mismatch" in verify_all(path, tmp_path / "raw")


def test_raw_data_is_git_ignored_and_the_records_are_not() -> None:
    repo = ML_ROOT.parent

    def ignored(relative: str) -> bool:
        result = subprocess.run(  # noqa: S603
            ["git", "check-ignore", "-q", relative],  # noqa: S607
            cwd=repo,
            check=False,
        )
        return result.returncode == 0

    assert ignored("ml/data/raw/D1/data.csv")
    assert ignored("ml/data/raw/anything.parquet")
    records = (
        "README.md",
        "manifest.json",
        "LICENSES.md",
        "LABEL_MAPPING.md",
        "GOLD_SET.md",
        "cards/D1.md",
        "cards/D6_banking77.md",
        "cards/D8_goemotions.md",
    )
    for record in records:
        assert not ignored(f"ml/data/{record}"), record


def test_abcd_stats_measures_splits_and_refuses_other_shapes(tmp_path: Path) -> None:
    def convo(convo_id: int, flow: str, subflow: str) -> dict[str, object]:
        turns = [["customer", "hi"], ["agent", "hello"], ["customer", "my cart is broken"]]
        return {
            "convo_id": convo_id,
            "scenario": {"flow": flow, "subflow": subflow},
            "original": turns,
        }

    data = {
        "train": [
            convo(1, "troubleshoot_site", "shopping_cart"),
            convo(2, "shipping_issue", "cost"),
        ],
        "dev": [convo(3, "shipping_issue", "cost")],
        "test": [convo(3, "account_access", "reset_2fa")],
    }
    path = tmp_path / "abcd.json.gz"
    path.write_bytes(gzip.compress(json.dumps(data).encode()))
    stats = abcd_stats(path)
    assert stats["conversations"] == 4
    assert stats["duplicate_convo_ids"] == 1
    assert stats["splits"]["train"]["customer_turns"] == 4
    assert stats["splits"]["train"]["flows"] == {"shipping_issue": 1, "troubleshoot_site": 1}
    assert stats["splits"]["test"]["subflows"] == {"account_access/reset_2fa": 1}

    path.write_bytes(gzip.compress(json.dumps({"train": []}).encode()))
    with pytest.raises(VerificationError, match="splits"):
        abcd_stats(path)
    path.write_bytes(b"not gzip")
    with pytest.raises(VerificationError, match="gzipped"):
        abcd_stats(path)


def test_goemotions_stats_reads_the_tsv_and_emotion_list(tmp_path: Path) -> None:
    from resolveai_ml.data.verify import goemotions_stats

    tsv = tmp_path / "test.tsv"
    tsv.write_text('so happy\t17\tc1\nugh "fine"\t3,27\tc2\nso happy\t17\tc3\n', encoding="utf-8")
    stats = goemotions_stats(tsv)
    assert stats["rows"] == 3 and stats["multi_label_rows"] == 1
    assert stats["label_id_counts"] == {"3": 1, "17": 2, "27": 1}
    assert stats["duplicate_texts"] == {"rows": 1, "distinct_texts": 2}
    (tmp_path / "emotions.txt").write_text("joy\nneutral\n", encoding="utf-8")
    assert goemotions_stats(tmp_path / "emotions.txt") == {"emotions": ["joy", "neutral"]}
    tsv.write_text("only two\tfields\n", encoding="utf-8")
    with pytest.raises(VerificationError, match="3 fields"):
        goemotions_stats(tsv)
