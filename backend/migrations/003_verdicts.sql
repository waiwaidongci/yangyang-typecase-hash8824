CREATE TABLE verdict_sessions (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    created_by uuid NOT NULL REFERENCES users(id),
    quota integer NOT NULL CHECK (quota BETWEEN 1 AND 50),
    state text NOT NULL DEFAULT 'active' CHECK (state IN ('active','halted')),
    samples jsonb NOT NULL,
    ledger_seq integer NOT NULL DEFAULT 0,
    checkout_seq integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE verdict_groups (
    session_id uuid NOT NULL REFERENCES verdict_sessions(id) ON DELETE CASCADE,
    group_key text NOT NULL,
    members jsonb NOT NULL,
    defective integer NOT NULL CHECK (defective >= 0),
    reported_at timestamptz NOT NULL DEFAULT now(),
    corrected_at timestamptz,
    PRIMARY KEY (session_id, group_key)
);
CREATE TABLE verdict_checkouts (
    session_id uuid NOT NULL REFERENCES verdict_sessions(id) ON DELETE CASCADE,
    checkout_no integer NOT NULL,
    sample_id text NOT NULL,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','returned')),
    request_key text,
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    returned_at timestamptz,
    PRIMARY KEY (session_id, checkout_no),
    UNIQUE (session_id, request_key),
    CHECK ((status='returned') = (returned_at IS NOT NULL))
);
CREATE TABLE verdict_receipts (
    session_id uuid NOT NULL REFERENCES verdict_sessions(id) ON DELETE CASCADE,
    sample_id text NOT NULL,
    defective boolean NOT NULL,
    request_key text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, sample_id),
    UNIQUE (session_id, request_key)
);
CREATE TABLE verdict_ledger (
    session_id uuid NOT NULL REFERENCES verdict_sessions(id) ON DELETE CASCADE,
    seq integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('report','correct','checkout','receipt')),
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, seq)
);
CREATE INDEX verdict_sessions_recent ON verdict_sessions (created_at DESC, id DESC);
CREATE INDEX verdict_checkouts_open ON verdict_checkouts (session_id) WHERE status='open';
