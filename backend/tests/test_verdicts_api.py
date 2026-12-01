"""判废会话 API 端到端流程;需要 PostgreSQL(设置 DATABASE_URL 后运行)。

绕过登录接口(其限流依赖 Redis),直接用项目令牌构造身份。
"""
import os
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs PostgreSQL")

RECORDS = [
    {"id": "p1", "sparse_code": "1:1 5:1"},
    {"id": "p2", "sparse_code": "1:1 5:1"},
    {"id": "p3", "sparse_code": "2:1"},
    {"id": "p4", "sparse_code": "3:1"},
]


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from src.app import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db(client):
    from src.database import pool

    with pool.connection() as conn:
        conn.execute(
            """TRUNCATE verdict_ledger, verdict_receipts, verdict_checkouts, verdict_groups,
            verdict_sessions, reviews, runs, datasets, users, audit_events CASCADE"""
        )
    yield


def make_user(username, role):
    from src.database import pool
    from src.models import users
    from src.security import password_digest

    with pool.connection() as conn:
        users.insert(conn, username, role, password_digest("integration-pass-1"))
        return users.by_username(conn, username)


def auth(user):
    from src.security import issue_token

    return {"Authorization": f"Bearer {issue_token(str(user['id']))}"}


def make_run(user_id, records, state="succeeded"):
    from src.database import pool

    dataset_id, run_id = uuid4(), uuid4()
    report = {
        "artifact": {"columns": ["id", "sparse_code"], "records": records},
        "metrics": {}, "diagnostics": {}, "handoff": {},
    }
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO datasets(id,name,checksum,rows,row_count,created_by) VALUES (%s,%s,%s,%s,%s,%s)",
            (dataset_id, f"ds-{uuid4().hex[:8]}", "0" * 64, Jsonb([{"id": r["id"]} for r in records]),
             len(records), user_id),
        )
        if state == "succeeded":
            conn.execute(
                """INSERT INTO runs(id,dataset_id,created_by,state,parameters,report,finished_at)
                VALUES (%s,%s,%s,'succeeded','{}',%s,now())""",
                (run_id, dataset_id, user_id, Jsonb(report)),
            )
        else:
            conn.execute(
                "INSERT INTO runs(id,dataset_id,created_by,state,parameters) VALUES (%s,%s,%s,'queued','{}')",
                (run_id, dataset_id, user_id),
            )
    return run_id


def test_dispatch_cycle(client, db):
    analyst = make_user("analyst-a", "analyst")
    reader = make_user("reader-a", "reader")
    run_id = make_run(analyst["id"], RECORDS)

    created = client.post("/api/verdict-sessions", json={"run_id": str(run_id), "quota": 2}, headers=auth(analyst))
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert created.json()["interval"] == {"lower": 0, "upper": 1, "width": 1}

    reported = client.post(f"/api/verdict-sessions/{sid}/groups", json={"groups": [
        {"key": "lot-a", "members": ["p1", "p2", "p3"], "defective": 1},
        {"key": "lot-b", "members": ["p3", "p4"], "defective": 1},
    ]}, headers=auth(analyst))
    assert reported.status_code == 200, reported.text
    assert reported.json()["interval"] == {"lower": 0, "upper": 1, "width": 1}
    assert reported.json()["state"] == "active"

    first = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                        headers={**auth(analyst), "Idempotency-Key": "co-1"})
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["checkout_no"] == 1
    assert body["sample_id"] == "p3"
    assert body["status"] == "open"
    snap = body["snapshot"]
    assert snap["interval"] == {"lower": 0, "upper": 1, "width": 1}
    assert snap["receipts"] == {}
    assert [group["key"] for group in snap["groups"]] == ["lot-a", "lot-b"]
    assert snap["pick"]["worst_case_width"] == 0
    assert snap["pick"]["guaranteed_shrink"] == 1

    retry = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                        headers={**auth(analyst), "Idempotency-Key": "co-1"})
    assert retry.status_code == 201 and retry.json()["checkout_no"] == 1

    second = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                         headers={**auth(analyst), "Idempotency-Key": "co-2"})
    assert second.status_code == 201 and second.json()["sample_id"] == "p4"

    full = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                       headers={**auth(analyst), "Idempotency-Key": "co-3"})
    assert full.status_code == 409 and full.json()["code"] == "quota_exhausted"

    got = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": "p3", "defective": True},
                      headers={**auth(analyst), "Idempotency-Key": "rc-1"})
    assert got.status_code == 201, got.text
    assert got.json()["reused"] is False

    retried = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": "p3", "defective": True},
                          headers={**auth(analyst), "Idempotency-Key": "rc-1"})
    assert retried.status_code == 201 and retried.json()["reused"] is True

    entries = client.get(f"/api/verdict-sessions/{sid}/ledger", headers=auth(reader)).json()
    assert [entry["kind"] for entry in entries].count("receipt") == 1

    conflict = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": "p3", "defective": False},
                           headers=auth(analyst))
    assert conflict.status_code == 409 and conflict.json()["code"] == "receipt_conflict"

    stray = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": "p2", "defective": True},
                        headers=auth(analyst))
    assert stray.status_code == 409 and stray.json()["code"] == "receipt_without_checkout"

    detail = client.get(f"/api/verdict-sessions/{sid}", headers=auth(reader)).json()
    assert detail["interval"] == {"lower": 0, "upper": 0, "width": 0}
    assert detail["open_checkouts"] == 1

    back = client.get(f"/api/verdict-sessions/{sid}/checkouts/1", headers=auth(reader))
    assert back.status_code == 200
    assert back.json()["status"] == "returned"
    assert back.json()["snapshot"]["interval"] == {"lower": 0, "upper": 1, "width": 1}
    assert back.json()["snapshot"]["receipts"] == {}

    halted = client.put(f"/api/verdict-sessions/{sid}/groups/lot-a", json={"defective": 0}, headers=auth(analyst))
    assert halted.status_code == 200, halted.text
    assert halted.json()["state"] == "halted"
    assert halted.json()["interval"] is None

    refused = client.post(f"/api/verdict-sessions/{sid}/checkouts", headers=auth(analyst))
    assert refused.status_code == 409 and refused.json()["code"] == "dispatch_halted"

    resumed = client.put(f"/api/verdict-sessions/{sid}/groups/lot-a", json={"defective": 1}, headers=auth(analyst))
    assert resumed.json()["state"] == "active"

    third = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                        headers={**auth(analyst), "Idempotency-Key": "co-4"})
    assert third.status_code == 201, third.text
    assert third.json()["sample_id"] == "p1"
    corrected = {group["key"]: group for group in third.json()["snapshot"]["groups"]}
    assert corrected["lot-a"]["defective"] == 1

    entries = client.get(f"/api/verdict-sessions/{sid}/ledger?limit=50", headers=auth(reader)).json()
    assert [entry["seq"] for entry in entries] == [1, 2, 3, 4, 5, 6, 7]
    assert [entry["kind"] for entry in entries] == [
        "report", "checkout", "checkout", "receipt", "correct", "correct", "checkout",
    ]


def test_guards(client, db):
    analyst = make_user("analyst-b", "analyst")
    reader = make_user("reader-b", "reader")

    missing = client.post("/api/verdict-sessions", json={"run_id": str(uuid4())}, headers=auth(analyst))
    assert missing.status_code == 404

    queued = make_run(analyst["id"], RECORDS, state="queued")
    early = client.post("/api/verdict-sessions", json={"run_id": str(queued)}, headers=auth(analyst))
    assert early.status_code == 409 and early.json()["code"] == "run_not_finished"

    run_id = make_run(analyst["id"], RECORDS)
    created = client.post("/api/verdict-sessions", json={"run_id": str(run_id)}, headers=auth(analyst))
    assert created.status_code == 201
    sid = created.json()["id"]

    anonymous = client.get(f"/api/verdict-sessions/{sid}")
    assert anonymous.status_code == 401

    forbidden = client.post(f"/api/verdict-sessions/{sid}/groups", headers=auth(reader),
                            json={"groups": [{"key": "g1", "members": ["p1"], "defective": 0}]})
    assert forbidden.status_code == 403

    unknown_member = client.post(f"/api/verdict-sessions/{sid}/groups", headers=auth(analyst),
                                 json={"groups": [{"key": "g1", "members": ["p1", "nope"], "defective": 1}]})
    assert unknown_member.status_code == 422

    over_count = client.post(f"/api/verdict-sessions/{sid}/groups", headers=auth(analyst),
                             json={"groups": [{"key": "g1", "members": ["p1"], "defective": 2}]})
    assert over_count.status_code == 422

    reported = client.post(f"/api/verdict-sessions/{sid}/groups", headers=auth(analyst),
                           json={"groups": [{"key": "g1", "members": ["p1", "p2"], "defective": 1}]})
    assert reported.status_code == 200
    duplicate = client.post(f"/api/verdict-sessions/{sid}/groups", headers=auth(analyst),
                            json={"groups": [{"key": "g1", "members": ["p1"], "defective": 0}]})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "group_exists"

    ghost_group = client.put(f"/api/verdict-sessions/{sid}/groups/ghost", json={"defective": 1},
                             headers=auth(analyst))
    assert ghost_group.status_code == 404

    ghost_checkout = client.get(f"/api/verdict-sessions/{sid}/checkouts/99", headers=auth(reader))
    assert ghost_checkout.status_code == 404

    no_checkout = client.post(f"/api/verdict-sessions/{sid}/receipts", headers=auth(analyst),
                              json={"sample_id": "p1", "defective": True})
    assert no_checkout.status_code == 409 and no_checkout.json()["code"] == "receipt_without_checkout"

    checked = client.post(f"/api/verdict-sessions/{sid}/checkouts",
                          headers={**auth(analyst), "Idempotency-Key": "k1"})
    picked = checked.json()["sample_id"]
    got = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": picked, "defective": True},
                      headers={**auth(analyst), "Idempotency-Key": "rk"})
    assert got.status_code == 201
    other = next(sid_ for sid_ in ("p1", "p2", "p3", "p4") if sid_ != picked)
    clash = client.post(f"/api/verdict-sessions/{sid}/receipts", json={"sample_id": other, "defective": True},
                        headers={**auth(analyst), "Idempotency-Key": "rk"})
    assert clash.status_code == 409 and clash.json()["code"] == "request_key_conflict"
