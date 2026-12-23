"""P1/P2: journal, segments, lease, crash, shadow."""
import sqlite3

import pytest

from app.paper import journal, service, shadow
from paper_helpers import MIN, bar, csv_bytes, draft, ms, walk

NOW = ms("2027-01-01T00:00")


def rows():
    return walk(minutes=8 * 1440)


LATER = ms("2027-06-01T00:00")  # when the files arrive: after the data they hold


def new(tmp_path, name="a", sealed=None, **over):
    over.setdefault("rule", {"lookback_h1": 5})
    clock = [NOW]
    paper = service.Paper(tmp_path / name, sealed=sealed, clock=lambda: clock[0])
    protocol = paper.freeze(draft(**over))
    attempt = paper.create_attempt(protocol["protocol_id"])["attempt_id"]
    clock[0] = LATER
    return paper, attempt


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
    restarted = service.Paper(tmp_path / "crash", clock=lambda: LATER + 3_600_000)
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
    # prospective: no price after the moment of the stop has arrived yet
    assert paper.command(a, "stop", "selesai", expected_seq=101)["status"] == "STOP_PENDING"
    assert paper.command(a, "seal", "data habis", expected_seq=102)["status"] == "SEALED"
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


# --- findings of the fresh review ---

def position_at(paper, attempt, data):
    for start in range(0, len(data), 30):
        feed(paper, attempt, data[start:start + 30])
        if paper.view(attempt)["arms"]["control"]["position"]:
            return start + 30
    raise AssertionError("no position")


def test_a_session_cut_by_a_gap_is_not_a_valid_day(tmp_path):
    from app.paper import calendar

    data = walk(minutes=10 * 1440)
    cut = [r for r in data if not ms("2027-01-20T10:00") <= r[0] < ms("2027-01-21T10:00")]
    paper, a = new(tmp_path)
    feed(paper, a, cut)
    quality = {d["date"]: (d["quality"], d["d_bp"]) for d in paper.daily(a)["days"]}
    assert quality["2027-01-20"] == ("gap", None) and quality["2027-01-21"] == ("gap", None)


def test_stop_on_historical_data_exits_at_the_next_eligible_bar(tmp_path):
    data = rows()
    clock = [ms("2027-03-01T00:00")]  # the window had already begun at the freeze: exploration
    paper = service.Paper(tmp_path / "x", clock=lambda: clock[0])
    a = paper.create_attempt(paper.freeze(draft(rule={"lookback_h1": 5}))["protocol_id"])["attempt_id"]
    fed = position_at(paper, a, data)
    paper.command(a, "stop", "selesai", expected_seq=paper.view(a)["last_seq"])
    feed(paper, a, data[fed:fed + 2])  # decided at the close of the last bar; 100 ms later the next open has passed
    exits = [e for e in paper.events(a, limit=10_000)["events"] if e["kind"] == "exit" and e["arm"] == "control"]
    assert exits[-1]["time"] == data[fed + 1][0] and exits[-1]["reason"] in ("stop", "sl", "tp")
    assert paper.view(a)["status"] == "SEALED"


@pytest.mark.parametrize("sql", [
    "UPDATE checkpoint SET state = replace(state, '\"fills\":0', '\"fills\":9')",
    "INSERT INTO event (attempt_id, seq, ordinal, kind, payload) SELECT attempt_id, 999999, 0, kind, payload "
    "FROM event LIMIT 1",
    "DELETE FROM step WHERE seq > 3000",
    "INSERT INTO posting SELECT attempt_id, 'control', 'fake', 0 FROM attempt",
])
def test_shadow_does_not_call_an_edited_ledger_consistent(tmp_path, sql):
    paper, a = new(tmp_path)
    feed(paper, a, rows()[:4000])
    with sqlite3.connect(tmp_path / "a" / "paper.db") as db:
        assert db.execute(sql).rowcount >= 1
        state = db.execute("SELECT state FROM checkpoint").fetchone()[0]
        db.execute("UPDATE checkpoint SET sha256=?", (journal.sha(state),))
    assert paper.reconcile(a)["consistent"] is False


def test_a_damaged_input_that_was_not_processed_yet_fails_closed(tmp_path, monkeypatch):
    paper, a = new(tmp_path)

    def dying(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(journal.Journal, "commit_step", dying)
        with pytest.raises(KeyboardInterrupt):
            feed(paper, a, rows()[:300])
    with sqlite3.connect(tmp_path / "a" / "paper.db") as db:
        db.execute("UPDATE input SET hash='bad' WHERE seq=50")
    with pytest.raises(journal.Corrupt):
        paper.resume_processing(a)
    assert paper.view(a)["status"] == "FAILED" and paper.view(a)["processed_seq"] == 0


def test_an_order_decided_just_before_the_weekend_fills_at_the_reopen(tmp_path):
    paper, a = new(tmp_path)
    feed(paper, a, walk(seed=9, minutes=10 * 1440))
    events = paper.events(a, limit=10_000)["events"]
    orders = [e for e in events if e["kind"] == "order"]
    assert orders and all(e["expires_at"] is None for e in orders)  # they age in M15 bars, not on the wall clock


def test_paging_never_drops_events(tmp_path):
    paper, a = new(tmp_path)
    feed(paper, a, rows())
    everything = paper.events(a, limit=10_000)["events"]
    out, after = [], 0
    while after is not None:
        page = paper.events(a, after_seq=after, limit=1)
        out, after = out + page["events"], page["next_after_seq"]
    assert out == everything


def test_prospective_data_cannot_be_dated_in_the_future(tmp_path):
    paper = service.Paper(tmp_path / "f", clock=lambda: NOW)
    a = paper.create_attempt(paper.freeze(draft())["protocol_id"])["attempt_id"]
    with pytest.raises(service.Refused, match="masa depan"):
        paper.import_segment(a, csv_bytes(rows()[:10]))


def test_a_command_and_its_key_are_stored_together(tmp_path, monkeypatch):
    paper, a = new(tmp_path)
    feed(paper, a, rows()[:100])

    def dying(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(journal.Journal, "commit_step", dying)
        with pytest.raises(KeyboardInterrupt):
            paper.command(a, "pause", "jeda", expected_seq=100, key="k")
    again = paper.command(a, "pause", "jeda", expected_seq=100, key="k")
    assert again == {"seq": 101, "status": "PAUSED"}
    paper.resume_processing(a)
    assert paper.view(a)["status"] == "PAUSED"


def test_two_requests_in_one_process_do_not_steal_the_lease(tmp_path, monkeypatch):
    paper, a = new(tmp_path)
    seen = []
    real = journal.Journal.commit_step

    def nested(self, *args, **kw):
        if not seen:
            seen.append(1)
            with pytest.raises(journal.Busy):
                paper.command(a, "pause", "jeda", expected_seq=300)
        return real(self, *args, **kw)

    monkeypatch.setattr(journal.Journal, "commit_step", nested)
    assert feed(paper, a, rows()[:300])[0]["status"] == "accepted" and seen


# --- findings of the second review ---

def test_a_missing_last_minute_within_tolerance_keeps_the_day_valid(tmp_path):
    from app.paper import calendar

    data = [r for r in walk(minutes=10 * 1440) if calendar.local(r[0]).strftime("%H:%M") != "16:59"]
    paper, a = new(tmp_path)
    feed(paper, a, data)
    assert paper.daily(a)["summary"]["valid_days"] >= 5


def test_a_prospective_command_does_not_act_on_bars_older_than_itself(tmp_path):
    data = rows()
    clock = [NOW]
    paper = service.Paper(tmp_path / "p", clock=lambda: clock[0])
    a = paper.create_attempt(paper.freeze(draft(rule={"lookback_h1": 5}))["protocol_id"])["attempt_id"]
    clock[0] = data[-1][0] + 3_600_000
    feed(paper, a, data[:5000])
    clock[0] = data[7000][0]  # the user pauses now; bars before this moment arrive later
    said = paper.command(a, "pause", "jeda", expected_seq=5000)
    assert said["status"] == "PAUSED"
    clock[0] = data[-1][0] + 3_600_000
    feed(paper, a, data[5000:])
    paused = [e["at"] for e in paper.events(a, limit=10_000)["events"]
              if e["kind"] == "skip" and e["reason"] == "paused"]
    assert paused and min(paused) >= data[7000][0]
    quality = {d["date"]: d["quality"] for d in paper.daily(a)["days"]}
    from app.paper import calendar
    assert quality[calendar.session_date(data[8500][0])] == "paused"


def test_a_retry_that_raced_the_first_request_gets_the_stored_answer(tmp_path, monkeypatch):
    paper, a = new(tmp_path)
    feed(paper, a, rows()[:100])
    first = paper.command(a, "pause", "jeda", expected_seq=100, key="k")
    real, calls = service.Paper._answered, []

    def late(self, key, request):
        calls.append(1)
        return None if len(calls) == 1 else real(self, key, request)  # not there yet at the first look

    monkeypatch.setattr(service.Paper, "_answered", late)
    assert paper.command(a, "pause", "jeda", expected_seq=100, key="k") == first


def test_opening_a_new_ledger_waits_while_another_opener_holds_it(tmp_path):
    import threading

    other = sqlite3.connect(tmp_path / "paper.db", isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    other.execute("CREATE TABLE busy (x)")  # a first opener in the middle of its schema, file not yet WAL
    release = threading.Timer(0.3, lambda: other.execute("COMMIT"))
    release.start()
    try:
        assert service.Paper(tmp_path).attempts() == []
    finally:
        release.join()
        other.close()
