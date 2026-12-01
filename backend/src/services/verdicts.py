"""判废会话:外检报数、更正、领样、回单,全部按入账先后生效。

每个写操作先锁定会话行再入账,因此同时提交的更正与领样按入账顺序逐个生效;
领样快照记录当时的区间与外检依据,可按领样号回读。证据凑不出同时符合组数
和回单的废样标记时自动停派,更正恢复可行后自动复工。
"""
from uuid import uuid4

from src.database import pool
from src.domain import verdict
from src.enums import SessionState
from src.errors import Problem
from src.models import audit
from src.models import runs as run_store
from src.models import verdicts as store


def _session(conn, session_id, lock=False):
    session = store.get_session(conn, session_id, lock=lock)
    if session is None:
        raise Problem(404, "session_missing", "Verdict session was not found.")
    return session


def _evidence(conn, session_id):
    groups = [
        {"key": row["group_key"], "members": list(row["members"]), "defective": row["defective"]}
        for row in store.list_groups(conn, session_id)
    ]
    receipts = {row["sample_id"]: row["defective"] for row in store.list_receipts(conn, session_id)}
    return groups, receipts


def _solve(fn, *args):
    try:
        return fn(*args)
    except ValueError as error:
        raise Problem(422, "invalid_evidence", str(error)) from None
    except RuntimeError:
        raise Problem(503, "solver_unavailable", "The verdict solver could not finish; retry later.") from None


def _refresh_state(conn, session):
    groups, receipts = _evidence(conn, session["id"])
    ok = _solve(verdict.feasible, session["samples"], groups, receipts)
    state = SessionState.ACTIVE if ok else SessionState.HALTED
    if state != session["state"]:
        store.set_state(conn, session["id"], state)
        session["state"] = state
    return state


def _checkout_out(row):
    return {
        "checkout_no": row["checkout_no"],
        "sample_id": row["sample_id"],
        "status": row["status"],
        "created_at": row["created_at"],
        "returned_at": row["returned_at"],
        "snapshot": row["snapshot"],
    }


def _receipt_out(row, reused):
    return {
        "sample_id": row["sample_id"],
        "defective": row["defective"],
        "reused": reused,
        "created_at": row["created_at"],
    }


def create(data, actor_id):
    with pool.connection() as conn:
        run = run_store.retrieve(conn, data.run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if run["state"] != "succeeded":
            raise Problem(409, "run_not_finished", "Verdict sessions require a successful run.")
        records = run["report"]["artifact"]["records"]
        samples = [{"id": record["id"], "code": record["sparse_code"]} for record in records]
        if not samples:
            raise Problem(422, "session_empty", "The run produced no samples.")
        if len(samples) > verdict.MAX_SAMPLES:
            raise Problem(422, "session_too_large", f"Runs above {verdict.MAX_SAMPLES} samples are not supported.")
        session = store.insert_session(conn, uuid4(), data.run_id, actor_id, data.quota, samples)
        audit.record(conn, actor_id, "verdict.session", session["id"],
                     {"run_id": str(data.run_id), "samples": len(samples)})
        session_id = session["id"]
    return detail(session_id)


def detail(session_id):
    with pool.connection() as conn:
        session = _session(conn, session_id)
        group_rows = store.list_groups(conn, session_id)
        receipts = {row["sample_id"]: row["defective"] for row in store.list_receipts(conn, session_id)}
        open_count = len(store.open_checkouts(conn, session_id))
    groups = [{"key": row["group_key"], "members": list(row["members"]), "defective": row["defective"]}
              for row in group_rows]
    bounds = _solve(verdict.interval, session["samples"], groups, receipts)
    return {
        "id": session["id"],
        "run_id": session["run_id"],
        "state": session["state"],
        "quota": session["quota"],
        "ledger_seq": session["ledger_seq"],
        "open_checkouts": open_count,
        "created_at": session["created_at"],
        "interval": {"lower": bounds[0], "upper": bounds[1], "width": bounds[1] - bounds[0]} if bounds else None,
        "groups": [
            {"key": row["group_key"], "defective": row["defective"],
             "members": list(row["members"]), "corrected": row["corrected_at"] is not None}
            for row in group_rows
        ],
        "receipts": receipts,
    }


def list_sessions(limit, offset):
    with pool.connection() as conn:
        return store.list_sessions(conn, limit, offset)


def _check_group(group, known):
    if len(set(group.members)) != len(group.members):
        raise Problem(422, "invalid_group", f"Group {group.key} repeats a sample.")
    unknown = sorted(set(group.members) - known)
    if unknown:
        raise Problem(422, "invalid_group", f"Group {group.key} names unknown samples: {', '.join(unknown[:3])}.")
    if group.defective > len(group.members):
        raise Problem(422, "invalid_group", f"Group {group.key} defective count exceeds its size.")


def report(data, session_id, actor_id):
    with pool.connection() as conn:
        session = _session(conn, session_id, lock=True)
        known = {row["id"] for row in session["samples"]}
        existing = {row["group_key"] for row in store.list_groups(conn, session_id)}
        seen = set()
        for group in data.groups:
            if group.key in existing or group.key in seen:
                raise Problem(409, "group_exists", f"Group {group.key} already reported; correct it instead.")
            seen.add(group.key)
            _check_group(group, known)
        for group in data.groups:
            store.add_group(conn, session_id, group.key, group.members, group.defective)
        store.append_ledger(conn, session_id, "report",
                            {"groups": [group.model_dump() for group in data.groups]})
        state = _refresh_state(conn, session)
        audit.record(conn, actor_id, "verdict.report", session_id,
                     {"groups": len(data.groups), "state": str(state)})
    return detail(session_id)


def correct(session_id, key, data, actor_id):
    with pool.connection() as conn:
        session = _session(conn, session_id, lock=True)
        group = next((row for row in store.list_groups(conn, session_id) if row["group_key"] == key), None)
        if group is None:
            raise Problem(404, "group_missing", "Group was not reported.")
        if data.defective > len(group["members"]):
            raise Problem(422, "invalid_group", "Defective count exceeds the group size.")
        store.set_group_count(conn, session_id, key, data.defective)
        store.append_ledger(conn, session_id, "correct", {"key": key, "defective": data.defective})
        state = _refresh_state(conn, session)
        audit.record(conn, actor_id, "verdict.correct", session_id, {"key": key, "state": str(state)})
    return detail(session_id)


def checkout(session_id, actor_id, key):
    with pool.connection() as conn:
        session = _session(conn, session_id, lock=True)
        if key:
            existing = store.checkout_by_key(conn, session_id, key)
            if existing is not None:
                return _checkout_out(existing)
        if session["state"] == SessionState.HALTED:
            raise Problem(409, "dispatch_halted",
                          "No marking fits the group counts and receipts; correct the counts first.")
        open_rows = store.open_checkouts(conn, session_id)
        if len(open_rows) >= session["quota"]:
            raise Problem(409, "quota_exhausted", "Checked-out samples still hold the dispatch quota.")
        groups, receipts = _evidence(conn, session_id)
        excluded = [row["sample_id"] for row in open_rows]
        pick = _solve(verdict.choose, session["samples"], groups, receipts, excluded)
        if pick is None:
            if not _solve(verdict.feasible, session["samples"], groups, receipts):
                store.set_state(conn, session_id, SessionState.HALTED)
                raise Problem(409, "dispatch_halted",
                              "No marking fits the group counts and receipts; correct the counts first.")
            raise Problem(409, "no_candidate", "Every sample is checked out or already received.")
        checkout_no = store.bump_checkout_seq(conn, session_id)
        seq = store.append_ledger(conn, session_id, "checkout",
                                  {"checkout_no": checkout_no, "sample_id": pick["sample_id"]})
        snapshot = {
            "ledger_seq": seq,
            "interval": {"lower": pick["lower"], "upper": pick["upper"], "width": pick["width"]},
            "groups": groups,
            "receipts": receipts,
            "pick": {field: pick[field] for field in
                     ("sample_id", "worst_case_width", "guaranteed_shrink", "candidates", "evaluated", "truncated")},
        }
        row = store.insert_checkout(conn, session_id, checkout_no, pick["sample_id"], key, snapshot)
        audit.record(conn, actor_id, "verdict.checkout", session_id,
                     {"checkout_no": checkout_no, "sample_id": pick["sample_id"]})
        return _checkout_out(row)


def receipt(session_id, data, actor_id, key):
    with pool.connection() as conn:
        session = _session(conn, session_id, lock=True)
        if key:
            existing = store.receipt_by_key(conn, session_id, key)
            if existing is not None:
                if existing["sample_id"] != data.sample_id or existing["defective"] != data.defective:
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this receipt.")
                return _receipt_out(existing, reused=True)
        prior = store.receipt_by_sample(conn, session_id, data.sample_id)
        if prior is not None:
            if prior["defective"] != data.defective:
                raise Problem(409, "receipt_conflict",
                              "A different receipt is already recorded for this sample.")
            return _receipt_out(prior, reused=True)
        open_row = store.open_checkout_for(conn, session_id, data.sample_id)
        if open_row is None:
            raise Problem(409, "receipt_without_checkout", "Sample is not currently checked out.")
        row = store.add_receipt(conn, session_id, data.sample_id, data.defective, key)
        store.mark_returned(conn, session_id, open_row["checkout_no"])
        store.append_ledger(conn, session_id, "receipt",
                            {"sample_id": data.sample_id, "defective": data.defective})
        state = _refresh_state(conn, session)
        audit.record(conn, actor_id, "verdict.receipt", session_id,
                     {"sample_id": data.sample_id, "state": str(state)})
        return _receipt_out(row, reused=False)


def readback(session_id, checkout_no):
    with pool.connection() as conn:
        _session(conn, session_id)
        row = store.get_checkout(conn, session_id, checkout_no)
    if row is None:
        raise Problem(404, "checkout_missing", "Checkout number was not found.")
    return _checkout_out(row)


def ledger(session_id, limit, offset):
    with pool.connection() as conn:
        _session(conn, session_id)
        return store.list_ledger(conn, session_id, limit, offset)
