from psycopg.types.json import Jsonb


SESSION = "id, run_id, created_by, quota, state, samples, ledger_seq, checkout_seq, created_at"
CHECKOUT = "checkout_no, sample_id, status, snapshot, created_at, returned_at"
RECEIPT = "sample_id, defective, request_key, created_at"


def insert_session(conn, session_id, run_id, actor, quota, samples):
    return conn.execute(
        f"""INSERT INTO verdict_sessions(id, run_id, created_by, quota, samples)
        VALUES (%s,%s,%s,%s,%s) RETURNING {SESSION}""",
        (session_id, run_id, actor, quota, Jsonb(samples)),
    ).fetchone()


def get_session(conn, session_id, lock=False):
    tail = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT {SESSION} FROM verdict_sessions WHERE id=%s{tail}", (session_id,)).fetchone()


def list_sessions(conn, limit, offset):
    return conn.execute(
        """SELECT s.id, s.run_id, s.quota, s.state, s.ledger_seq, s.created_at,
            (SELECT count(*) FROM verdict_checkouts c
             WHERE c.session_id=s.id AND c.status='open') AS open_checkouts
        FROM verdict_sessions s ORDER BY s.created_at DESC, s.id DESC LIMIT %s OFFSET %s""",
        (limit, offset),
    ).fetchall()


def set_state(conn, session_id, state):
    conn.execute("UPDATE verdict_sessions SET state=%s WHERE id=%s", (state, session_id))


def append_ledger(conn, session_id, kind, payload):
    seq = conn.execute(
        "UPDATE verdict_sessions SET ledger_seq=ledger_seq+1 WHERE id=%s RETURNING ledger_seq", (session_id,),
    ).fetchone()["ledger_seq"]
    conn.execute(
        "INSERT INTO verdict_ledger(session_id, seq, kind, payload) VALUES (%s,%s,%s,%s)",
        (session_id, seq, kind, Jsonb(payload)),
    )
    return seq


def add_group(conn, session_id, key, members, defective):
    conn.execute(
        "INSERT INTO verdict_groups(session_id, group_key, members, defective) VALUES (%s,%s,%s,%s)",
        (session_id, key, Jsonb(members), defective),
    )


def set_group_count(conn, session_id, key, defective):
    return conn.execute(
        """UPDATE verdict_groups SET defective=%s, corrected_at=now()
        WHERE session_id=%s AND group_key=%s RETURNING group_key""",
        (defective, session_id, key),
    ).fetchone()


def list_groups(conn, session_id):
    return conn.execute(
        """SELECT group_key, members, defective, reported_at, corrected_at
        FROM verdict_groups WHERE session_id=%s ORDER BY group_key""",
        (session_id,),
    ).fetchall()


def bump_checkout_seq(conn, session_id):
    return conn.execute(
        "UPDATE verdict_sessions SET checkout_seq=checkout_seq+1 WHERE id=%s RETURNING checkout_seq",
        (session_id,),
    ).fetchone()["checkout_seq"]


def insert_checkout(conn, session_id, checkout_no, sample_id, request_key, snapshot):
    return conn.execute(
        f"""INSERT INTO verdict_checkouts(session_id, checkout_no, sample_id, request_key, snapshot)
        VALUES (%s,%s,%s,%s,%s) RETURNING {CHECKOUT}""",
        (session_id, checkout_no, sample_id, request_key, Jsonb(snapshot)),
    ).fetchone()


def get_checkout(conn, session_id, checkout_no):
    return conn.execute(
        f"SELECT {CHECKOUT} FROM verdict_checkouts WHERE session_id=%s AND checkout_no=%s",
        (session_id, checkout_no),
    ).fetchone()


def checkout_by_key(conn, session_id, request_key):
    return conn.execute(
        f"SELECT {CHECKOUT} FROM verdict_checkouts WHERE session_id=%s AND request_key=%s",
        (session_id, request_key),
    ).fetchone()


def open_checkouts(conn, session_id):
    return conn.execute(
        "SELECT checkout_no, sample_id FROM verdict_checkouts WHERE session_id=%s AND status='open' ORDER BY checkout_no",
        (session_id,),
    ).fetchall()


def open_checkout_for(conn, session_id, sample_id):
    return conn.execute(
        "SELECT checkout_no FROM verdict_checkouts WHERE session_id=%s AND sample_id=%s AND status='open'",
        (session_id, sample_id),
    ).fetchone()


def mark_returned(conn, session_id, checkout_no):
    conn.execute(
        "UPDATE verdict_checkouts SET status='returned', returned_at=now() WHERE session_id=%s AND checkout_no=%s",
        (session_id, checkout_no),
    )


def add_receipt(conn, session_id, sample_id, defective, request_key):
    return conn.execute(
        f"""INSERT INTO verdict_receipts(session_id, sample_id, defective, request_key)
        VALUES (%s,%s,%s,%s) RETURNING {RECEIPT}""",
        (session_id, sample_id, defective, request_key),
    ).fetchone()


def receipt_by_sample(conn, session_id, sample_id):
    return conn.execute(
        f"SELECT {RECEIPT} FROM verdict_receipts WHERE session_id=%s AND sample_id=%s",
        (session_id, sample_id),
    ).fetchone()


def receipt_by_key(conn, session_id, request_key):
    return conn.execute(
        f"SELECT {RECEIPT} FROM verdict_receipts WHERE session_id=%s AND request_key=%s",
        (session_id, request_key),
    ).fetchone()


def list_receipts(conn, session_id):
    return conn.execute(
        "SELECT sample_id, defective, created_at FROM verdict_receipts WHERE session_id=%s ORDER BY created_at, sample_id",
        (session_id,),
    ).fetchall()


def list_ledger(conn, session_id, limit, offset):
    return conn.execute(
        "SELECT seq, kind, payload, created_at FROM verdict_ledger WHERE session_id=%s ORDER BY seq LIMIT %s OFFSET %s",
        (session_id, limit, offset),
    ).fetchall()
