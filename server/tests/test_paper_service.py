"""P1/P2: journal, segments, lease, crash, shadow."""
import sqlite3

import pytest

from app.paper import journal, service, shadow
from paper_helpers import MIN, bar, csv_bytes, draft, ms, walk

NOW = ms("2027-01-01T00:00")


def rows():
    return walk(minutes=8 * 1440)


def new(tmp_path, name="a", sealed=None, **over):
    over.setdefault("rule", {"lookback_h1": 5})
    paper = service.Paper(tmp_path / name, sealed=sealed, clock=lambda: NOW)
    protocol = paper.freeze(draft(**over))
    return paper, paper.create_attempt(protocol["protocol_id"])["attempt_id"]


def feed(paper, attempt, *parts):
    return [paper.import_segment(attempt, csv_bytes(part)) for part in parts]


def final_digest(paper, attempt):
    return paper.view(attempt)["digest"]


def test_one_file_and_many_segments_give_the_same_state_and_keep_positions_past_eof(tmp_path):
    data = rows()
    one, a = new(tmp_path, "one")
    many, b = new(tmp_path, "many")
    feed(one, a, data)
    held = False
    for start in range(0, len(data), 700):
        feed(many, b, data[start:start + 700])
        held = held or any(p["position"] for p in many.view(b)["arms"].values())
    assert held
    assert final_digest(one, a) == final_digest(many, b)
    assert one.events(a, limit=10_000) == many.events(b, limit=10_000)
    assert one.view(a)["last_seq"] == len(data)


def test_duplicate_is_a_no_op_and_conflict_or_backfill_is_quarantined(tmp_path):
    data = rows()
    paper, a = new(tmp_path)
    first = feed(paper, a, data[:2000])[0]
    again = feed(paper, a, data[:2000])[0]
    assert (first["status"], again["status"], again["applied"]) == ("accepted", "duplicate", 0)
    digest = final_digest(paper, a)
    changed = data[1900:2100]
    changed[0] = bar(changed[0][0], 99_000)
    assert feed(paper, a, changed)[0]["status"] == "quarantined"
    early = [bar(data[0][0] - 10 * MIN, 110_000)]
    assert feed(paper, a, early)[0]["status"] == "quarantined"
    assert final_digest(paper, a) == digest
    overlap = feed(paper, a, data[1900:2100])[0]  # identical overlap: only the new tail is applied
    assert (overlap["status"], overlap["applied"]) == ("accepted", 100)
    chain = [s["chain"] for s in paper.view(a)["segments"]]
    assert len(set(chain)) == len(chain)


@pytest.mark.parametrize("text,message", [
    (b"time,bid_open\n", "Kolom"),
    (csv_bytes([bar(ms("2027-01-12T10:00"), 110_000, spread=-1)]), "bid"),
    (csv_bytes([bar(ms("2027-01-12T10:00"), 110_000)]).replace(b"1.10000", b"1.100001"), "presisi"),
    (csv_bytes([bar(ms("2027-01-12T10:00"), 110_000, 109_000)]), "OHLC"),
    (csv_bytes([bar(ms("2027-01-16T10:00"), 110_000)]), "tutup"),
    (csv_bytes([bar(ms("2027-01-12T10:00"), 110_000)] * 2), "urut"),
])
def test_bad_files_are_refused_whole(tmp_path, text, message):
    paper, a = new(tmp_path)
    with pytest.raises(service.Refused, match=message):
        paper.import_segment(a, text)
    assert paper.view(a)["last_seq"] == 0


def test_a_segment_that_touches_a_sealed_period_is_refused(tmp_path):
    paper, a = new(tmp_path, sealed=lambda symbol, start, end: True)
    with pytest.raises(service.Refused, match="segel"):
        paper.import_segment(a, csv_bytes(rows()[:10]))


def test_prospective_data_from_before_the_freeze_must_be_listed(tmp_path):
    import hashlib

    before = walk("2026-12-28T00:00", minutes=100)
    paper, a = new(tmp_path, "unlisted")
    with pytest.raises(service.Refused, match="warmup"):
        paper.import_segment(a, csv_bytes(before))
    paper, a = new(tmp_path, "listed", warmup_segments=[hashlib.sha256(csv_bytes(before)).hexdigest()])
    assert paper.import_segment(a, csv_bytes(before))["status"] == "accepted"


def test_crash_between_ingest_and_commit_replays_to_the_same_state(tmp_path, monkeypatch):
    data = rows()
    ref, r = new(tmp_path, "ref")
    feed(ref, r, data)
    paper, a = new(tmp_path, "crash")
    calls = {"n": 0}
    real = journal.Journal.commit_step

    def dying(self, *args, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise KeyboardInterrupt
        return real(self, *args, **kw)

    monkeypatch.setattr(journal.Journal, "commit_step", dying)
    with pytest.raises(KeyboardInterrupt):
        feed(paper, a, data)
    monkeypatch.setattr(journal.Journal, "commit_step", real)
    assert 0 < paper.view(a)["processed_seq"] < paper.view(a)["last_seq"]
    restarted = service.Paper(tmp_path / "crash", clock=lambda: NOW + 3_600_000)
    restarted.resume_processing(a)
    assert final_digest(restarted, a) == final_digest(ref, r)
    assert restarted.events(a, limit=10_000) == ref.events(r, limit=10_000)


def test_only_one_writer_and_a_stale_token_cannot_commit(tmp_path):
    paper, a = new(tmp_path)
    other = service.Paper(tmp_path / "a", clock=lambda: NOW)
    token = paper.journal.acquire(a, "first", NOW)
    with pytest.raises(journal.Busy):
        other.journal.acquire(a, "second", NOW + 1)
    newer = other.journal.acquire(a, "second", NOW + journal.LEASE_MS + 1)  # expired: taken over
    assert newer > token
    with pytest.raises(journal.Busy):
        paper.journal.commit_step(a, token, [], None)


def test_a_damaged_checkpoint_or_input_chain_fails_closed(tmp_path):
    data = rows()
    for table, sql in (("checkpoint", "UPDATE checkpoint SET state = replace(state, '\"count\":', '\"count\":1')"),
                       ("input", "UPDATE input SET payload = replace(payload, ',', ',1') WHERE seq = 50")):
        paper, a = new(tmp_path, table)
        feed(paper, a, data[:600])
        with sqlite3.connect(tmp_path / table / "paper.db") as db:
            db.execute(sql)
        if table == "checkpoint":
            with pytest.raises(journal.Corrupt):
                feed(paper, a, data[600:700])
            assert paper.view(a)["status"] == "FAILED"
        else:
            assert paper.reconcile(a)["consistent"] is False


def test_commands_are_journaled_checked_by_seq_and_idempotent(tmp_path):
    data = rows()
    paper, a = new(tmp_path)
    feed(paper, a, data[:100])
    with pytest.raises(service.Conflict):
        paper.command(a, "pause", "jeda", expected_seq=5)
    first = paper.command(a, "pause", "jeda", expected_seq=100, key="k1")
    assert paper.command(a, "pause", "jeda", expected_seq=100, key="k1") == first
    with pytest.raises(service.Conflict):
        paper.command(a, "stop", "lain", expected_seq=100, key="k1")
    assert first["status"] == "PAUSED" and paper.view(a)["last_seq"] == 101
    assert paper.command(a, "stop", "selesai", expected_seq=101)["status"] == "SEALED"
    assert feed(paper, a, data[100:200])[0]["status"] == "quarantined"


def test_shadow_agrees_and_points_at_the_first_different_event(tmp_path):
    paper, a = new(tmp_path)
    feed(paper, a, rows())
    report = paper.reconcile(a)
    assert report["consistent"] and report["invariants_ok"] and report["inputs"] == report["matched"]

    def one_tick(seq, item):
        if seq == fill_seq:
            item = item[:2] + [item[2] + 1] + item[3:6] + [item[6] + 1] + item[7:]  # both opens one tick higher
        return item

    fill = next(e for e in paper.events(a, limit=10_000)["events"] if e["kind"] == "fill")
    fill_seq = fill["seq"]
    report = shadow.compare(paper.journal.path, a, mutate=one_tick)
    first = report["first_difference"]
    assert (first["seq"], first["kind"], first["class"]) == (fill_seq, "fill", "fill")
    assert first["expected"]["price"] == first["actual"]["price"] - 1 and report["matched"] == fill_seq - 1


def test_shadow_catches_one_edited_stored_event(tmp_path):
    paper, a = new(tmp_path)
    feed(paper, a, rows())
    with sqlite3.connect(tmp_path / "a" / "paper.db") as db:
        seq, ordinal = db.execute("SELECT seq, ordinal FROM event WHERE kind='setup' ORDER BY seq LIMIT 1").fetchone()
        db.execute("UPDATE event SET payload = replace(payload, '\"direction\":', '\"direction\":0,\"x\":') "
                   "WHERE seq=? AND ordinal=?", (seq, ordinal))
    report = paper.reconcile(a)
    assert not report["consistent"] and (report["first_difference"]["seq"],
                                         report["first_difference"]["ordinal"]) == (seq, ordinal)


def test_daily_missing_session_is_not_zero(tmp_path):
    data = rows()
    paper, a = new(tmp_path)
    days = sorted({__import__("app.paper.calendar").paper.calendar.session_date(r[0]) for r in data})
    skip = days[4]
    from app.paper import calendar
    feed(paper, a, [r for r in data if calendar.session_date(r[0]) != skip])
    table = paper.daily(a)
    missing = [d for d in table["days"] if d["date"] == skip]
    assert missing == [{"date": skip, "quality": "missing", "d_bp": None, "control": None, "bos": None}]
    assert table["summary"]["valid_days"] == len([d for d in table["days"] if d["d_bp"] is not None])
    assert table["summary"]["promotion"] is False
