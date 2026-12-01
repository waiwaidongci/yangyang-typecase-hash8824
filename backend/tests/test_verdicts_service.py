"""服务层行为测试:以内存版 store/pool 替代数据库,验证入账顺序与状态语义。"""
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.errors import Problem
from src.schemas.verdicts import CorrectInput, ReceiptInput, ReportInput, SessionCreate
from src.services import verdicts as svc


def now():
    return datetime.now(timezone.utc)


class FakeStore:
    def __init__(self):
        self.sessions = {}
        self.groups = {}
        self.checkouts = {}
        self.receipts = {}
        self.ledgers = {}

    def insert_session(self, conn, session_id, run_id, actor, quota, samples):
        row = {"id": session_id, "run_id": run_id, "created_by": actor, "quota": quota,
               "state": "active", "samples": samples, "ledger_seq": 0, "checkout_seq": 0,
               "created_at": now()}
        self.sessions[session_id] = row
        self.ledgers[session_id] = []
        return row

    def get_session(self, conn, session_id, lock=False):
        return self.sessions.get(session_id)

    def list_sessions(self, conn, limit, offset):
        rows = sorted(self.sessions.values(), key=lambda r: (r["created_at"], r["id"]), reverse=True)
        return [{**row, "open_checkouts": len(self.open_checkouts(conn, row["id"]))}
                for row in rows[offset:offset + limit]]

    def set_state(self, conn, session_id, state):
        self.sessions[session_id]["state"] = state

    def append_ledger(self, conn, session_id, kind, payload):
        session = self.sessions[session_id]
        session["ledger_seq"] += 1
        entry = {"seq": session["ledger_seq"], "kind": kind, "payload": payload, "created_at": now()}
        self.ledgers[session_id].append(entry)
        return entry["seq"]

    def add_group(self, conn, session_id, key, members, defective):
        self.groups[(session_id, key)] = {"group_key": key, "members": list(members),
                                          "defective": defective, "reported_at": now(), "corrected_at": None}

    def set_group_count(self, conn, session_id, key, defective):
        row = self.groups.get((session_id, key))
        if row is not None:
            row["defective"] = defective
            row["corrected_at"] = now()
        return row

    def list_groups(self, conn, session_id):
        rows = [row for (sid, _), row in self.groups.items() if sid == session_id]
        return sorted(rows, key=lambda row: row["group_key"])

    def bump_checkout_seq(self, conn, session_id):
        self.sessions[session_id]["checkout_seq"] += 1
        return self.sessions[session_id]["checkout_seq"]

    def insert_checkout(self, conn, session_id, checkout_no, sample_id, request_key, snapshot):
        row = {"checkout_no": checkout_no, "sample_id": sample_id, "status": "open",
               "request_key": request_key, "snapshot": snapshot, "created_at": now(), "returned_at": None}
        self.checkouts[(session_id, checkout_no)] = row
        return row

    def get_checkout(self, conn, session_id, checkout_no):
        return self.checkouts.get((session_id, checkout_no))

    def checkout_by_key(self, conn, session_id, request_key):
        return next((row for (sid, _), row in self.checkouts.items()
                     if sid == session_id and row["request_key"] == request_key), None)

    def open_checkouts(self, conn, session_id):
        rows = [row for (sid, _), row in sorted(self.checkouts.items())
                if sid == session_id and row["status"] == "open"]
        return rows

    def open_checkout_for(self, conn, session_id, sample_id):
        return next((row for (sid, _), row in self.checkouts.items()
                     if sid == session_id and row["sample_id"] == sample_id and row["status"] == "open"), None)

    def mark_returned(self, conn, session_id, checkout_no):
        row = self.checkouts[(session_id, checkout_no)]
        row["status"] = "returned"
        row["returned_at"] = now()

    def add_receipt(self, conn, session_id, sample_id, defective, request_key):
        row = {"sample_id": sample_id, "defective": defective, "request_key": request_key, "created_at": now()}
        self.receipts[(session_id, sample_id)] = row
        return row

    def receipt_by_sample(self, conn, session_id, sample_id):
        return self.receipts.get((session_id, sample_id))

    def receipt_by_key(self, conn, session_id, request_key):
        return next((row for (sid, _), row in self.receipts.items()
                     if sid == session_id and row["request_key"] == request_key), None)

    def list_receipts(self, conn, session_id):
        return [row for (sid, _), row in self.receipts.items() if sid == session_id]

    def list_ledger(self, conn, session_id, limit, offset):
        return self.ledgers[session_id][offset:offset + limit]


class FakeRuns:
    def __init__(self):
        self.rows = {}

    def add(self, state, records):
        run_id = uuid4()
        report = {"artifact": {"records": records}} if state == "succeeded" else None
        self.rows[run_id] = {"id": run_id, "state": state, "report": report}
        return run_id

    def retrieve(self, conn, run_id):
        return self.rows.get(run_id)


RECORDS = [
    {"id": "p1", "sparse_code": "1:1 5:1"},
    {"id": "p2", "sparse_code": "1:1 5:1"},
    {"id": "p3", "sparse_code": "2:1"},
    {"id": "p4", "sparse_code": "3:1"},
]
GROUPS = [
    {"key": "lot-a", "members": ["p1", "p2", "p3"], "defective": 1},
    {"key": "lot-b", "members": ["p3", "p4"], "defective": 1},
]


@pytest.fixture()
def service(monkeypatch):
    store = FakeStore()
    runs = FakeRuns()
    audits = []
    monkeypatch.setattr(svc, "store", store)
    monkeypatch.setattr(svc, "run_store", runs)
    monkeypatch.setattr(svc, "audit", SimpleNamespace(record=lambda *args: audits.append(args)))
    monkeypatch.setattr(svc, "pool", SimpleNamespace(connection=lambda: nullcontext()))
    return SimpleNamespace(store=store, runs=runs, audits=audits, actor=uuid4())


def make_session(service, quota=2):
    run_id = service.runs.add("succeeded", RECORDS)
    return svc.create(SessionCreate(run_id=run_id, quota=quota), service.actor)


def report_groups(service, session_id):
    return svc.report(ReportInput(groups=GROUPS), session_id, service.actor)


def problem(error):
    return error.value.status, error.value.code


def test_create_requires_finished_run(service):
    with pytest.raises(Problem) as error:
        svc.create(SessionCreate(run_id=uuid4()), service.actor)
    assert problem(error) == (404, "run_missing")
    queued = service.runs.add("queued", RECORDS)
    with pytest.raises(Problem) as error:
        svc.create(SessionCreate(run_id=queued), service.actor)
    assert problem(error) == (409, "run_not_finished")


def test_checkout_picks_maximin_and_snapshots(service):
    session = make_session(service)
    sid = session["id"]
    assert session["interval"] == {"lower": 0, "upper": 1, "width": 1}

    reported = report_groups(service, sid)
    assert reported["interval"] == {"lower": 0, "upper": 1, "width": 1}

    first = svc.checkout(sid, service.actor, "co-1")
    assert first["checkout_no"] == 1
    assert first["sample_id"] == "p3"
    assert first["snapshot"]["interval"] == {"lower": 0, "upper": 1, "width": 1}
    assert first["snapshot"]["receipts"] == {}
    assert first["snapshot"]["pick"]["guaranteed_shrink"] == 1

    replay = svc.checkout(sid, service.actor, "co-1")
    assert replay["checkout_no"] == 1
    assert service.store.sessions[sid]["ledger_seq"] == 2

    second = svc.checkout(sid, service.actor, "co-2")
    assert second["sample_id"] == "p4"

    with pytest.raises(Problem) as error:
        svc.checkout(sid, service.actor, "co-3")
    assert problem(error) == (409, "quota_exhausted")


def test_receipt_idempotent_and_frees_quota(service):
    session = make_session(service)
    sid = session["id"]
    report_groups(service, sid)
    svc.checkout(sid, service.actor, "co-1")
    svc.checkout(sid, service.actor, "co-2")

    got = svc.receipt(sid, ReceiptInput(sample_id="p3", defective=True), service.actor, "rc-1")
    assert got["reused"] is False
    assert svc.detail(sid)["open_checkouts"] == 1
    assert svc.detail(sid)["interval"] == {"lower": 0, "upper": 0, "width": 0}

    retried = svc.receipt(sid, ReceiptInput(sample_id="p3", defective=True), service.actor, "rc-1")
    assert retried["reused"] is True
    kinds = [entry["kind"] for entry in svc.ledger(sid, 50, 0)]
    assert kinds.count("receipt") == 1

    with pytest.raises(Problem) as error:
        svc.receipt(sid, ReceiptInput(sample_id="p3", defective=False), service.actor, None)
    assert problem(error) == (409, "receipt_conflict")

    with pytest.raises(Problem) as error:
        svc.receipt(sid, ReceiptInput(sample_id="p2", defective=True), service.actor, None)
    assert problem(error) == (409, "receipt_without_checkout")

    back = svc.readback(sid, 1)
    assert back["status"] == "returned"
    assert back["snapshot"]["interval"] == {"lower": 0, "upper": 1, "width": 1}
    assert back["snapshot"]["receipts"] == {}

    third = svc.checkout(sid, service.actor, "co-3")
    assert third["sample_id"] == "p1"


def test_halt_and_resume_on_correction(service):
    session = make_session(service)
    sid = session["id"]
    report_groups(service, sid)
    svc.checkout(sid, service.actor, "co-1")
    svc.receipt(sid, ReceiptInput(sample_id="p3", defective=True), service.actor, None)

    halted = svc.correct(sid, "lot-a", CorrectInput(defective=0), service.actor)
    assert halted["state"] == "halted"
    assert halted["interval"] is None

    with pytest.raises(Problem) as error:
        svc.checkout(sid, service.actor, None)
    assert problem(error) == (409, "dispatch_halted")

    resumed = svc.correct(sid, "lot-a", CorrectInput(defective=1), service.actor)
    assert resumed["state"] == "active"

    kinds = [entry["kind"] for entry in svc.ledger(sid, 50, 0)]
    assert kinds == ["report", "checkout", "receipt", "correct", "correct"]


def test_report_validation(service):
    session = make_session(service)
    sid = session["id"]
    with pytest.raises(Problem) as error:
        svc.report(ReportInput(groups=[{"key": "g", "members": ["p1", "ghost"], "defective": 1}]),
                   sid, service.actor)
    assert problem(error) == (422, "invalid_group")
    with pytest.raises(Problem) as error:
        svc.report(ReportInput(groups=[{"key": "g", "members": ["p1"], "defective": 2}]), sid, service.actor)
    assert problem(error) == (422, "invalid_group")

    report_groups(service, sid)
    with pytest.raises(Problem) as error:
        svc.report(ReportInput(groups=[{"key": "lot-a", "members": ["p1"], "defective": 0}]), sid, service.actor)
    assert problem(error) == (409, "group_exists")
    with pytest.raises(Problem) as error:
        svc.correct(sid, "ghost", CorrectInput(defective=1), service.actor)
    assert problem(error) == (404, "group_missing")
    with pytest.raises(Problem) as error:
        svc.correct(sid, "lot-a", CorrectInput(defective=9), service.actor)
    assert problem(error) == (422, "invalid_group")
    with pytest.raises(Problem) as error:
        svc.readback(sid, 99)
    assert problem(error) == (404, "checkout_missing")


def test_receipt_key_conflict(service):
    session = make_session(service)
    sid = session["id"]
    report_groups(service, sid)
    svc.checkout(sid, service.actor, None)
    svc.receipt(sid, ReceiptInput(sample_id="p3", defective=True), service.actor, "rk")
    with pytest.raises(Problem) as error:
        svc.receipt(sid, ReceiptInput(sample_id="p4", defective=True), service.actor, "rk")
    assert problem(error) == (409, "request_key_conflict")
