BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS plates (
    plate_id TEXT PRIMARY KEY NOT NULL,
    pattern TEXT NOT NULL,
    origin TEXT NOT NULL,
    marks TEXT NOT NULL,
    basis TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1))
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id INTEGER PRIMARY KEY,
    first_plate TEXT NOT NULL REFERENCES plates,
    second_plate TEXT NOT NULL REFERENCES plates,
    basis TEXT NOT NULL,
    UNIQUE (first_plate, second_plate),
    CHECK (first_plate <> second_plate)
);

CREATE TABLE IF NOT EXISTS papers (
    paper_id TEXT PRIMARY KEY NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id INTEGER PRIMARY KEY,
    paper_id TEXT NOT NULL UNIQUE REFERENCES papers,
    approval_id INTEGER NOT NULL REFERENCES approvals,
    first_plate TEXT NOT NULL REFERENCES plates,
    second_plate TEXT NOT NULL REFERENCES plates,
    CHECK (first_plate <> second_plate)
);

CREATE TABLE IF NOT EXISTS substitutes (
    job_id INTEGER NOT NULL REFERENCES jobs,
    plate_id TEXT NOT NULL REFERENCES plates,
    PRIMARY KEY (job_id, plate_id)
);

CREATE TABLE IF NOT EXISTS imprints (
    paper_id TEXT NOT NULL REFERENCES jobs(paper_id),
    sequence INTEGER NOT NULL CHECK (sequence IN (1, 2)),
    operation_id TEXT NOT NULL UNIQUE,
    plate_id TEXT NOT NULL REFERENCES plates,
    basis TEXT NOT NULL,
    PRIMARY KEY (paper_id, sequence)
);

CREATE TABLE IF NOT EXISTS receipts (
    receipt_number INTEGER PRIMARY KEY,
    operation_id TEXT NOT NULL UNIQUE REFERENCES imprints(operation_id)
);

CREATE TABLE IF NOT EXISTS acceptances (
    acceptance_id TEXT PRIMARY KEY NOT NULL,
    paper_id TEXT NOT NULL UNIQUE REFERENCES jobs(paper_id),
    snapshot TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imported_shifts (
    shift_id TEXT PRIMARY KEY NOT NULL
);

-- 补印组：发单时冻结的三纸补印安排
CREATE TABLE IF NOT EXISTS reprint_groups (
    group_id TEXT PRIMARY KEY NOT NULL,
    operation_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    grant_snapshot TEXT NOT NULL,
    opening_snapshot TEXT NOT NULL,
    response_snapshot TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reprint_papers (
    group_id TEXT NOT NULL REFERENCES reprint_groups,
    position INTEGER NOT NULL CHECK (position IN (1, 2, 3)),
    paper_id TEXT NOT NULL,
    desk TEXT NOT NULL CHECK (desk IN ('inside', 'outside')),
    first_operation_id TEXT NOT NULL,
    first_receipt_id TEXT NOT NULL,
    first_basis TEXT NOT NULL,
    eligible_plates TEXT NOT NULL,
    eligible_screens TEXT NOT NULL,
    screen_id TEXT,
    operation_id2 TEXT,
    receipt_id2 TEXT,
    outside_receipt_snapshot TEXT,
    PRIMARY KEY (group_id, paper_id),
    UNIQUE (group_id, position)
);

CREATE TABLE IF NOT EXISTS reprint_screens (
    group_id TEXT NOT NULL REFERENCES reprint_groups,
    screen_id TEXT NOT NULL,
    plate_id TEXT NOT NULL,
    location TEXT NOT NULL CHECK (location IN ('inside', 'outside')),
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0, 1)),
    returned INTEGER NOT NULL DEFAULT 0 CHECK (returned IN (0, 1)),
    PRIMARY KEY (group_id, screen_id)
);

CREATE TABLE IF NOT EXISTS reprint_operations (
    group_id TEXT NOT NULL REFERENCES reprint_groups,
    desk TEXT NOT NULL CHECK (desk IN ('inside', 'outside')),
    operation_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    request_snapshot TEXT NOT NULL,
    response_snapshot TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    PRIMARY KEY (group_id, desk, operation_id)
);

-- 外桌独立库：仅凭领件落印
CREATE TABLE IF NOT EXISTS outside_groups (
    group_id TEXT PRIMARY KEY NOT NULL,
    paper_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    grant_snapshot TEXT NOT NULL,
    load_snapshot TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outside_screens (
    group_id TEXT NOT NULL REFERENCES outside_groups,
    screen_id TEXT NOT NULL,
    plate_id TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0, 1)),
    PRIMARY KEY (group_id, screen_id)
);

CREATE TABLE IF NOT EXISTS outside_receipts (
    group_id TEXT NOT NULL REFERENCES outside_groups,
    operation_id TEXT NOT NULL,
    paper_id TEXT NOT NULL,
    screen_id TEXT NOT NULL,
    plate_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    receipt_number INTEGER PRIMARY KEY,
    UNIQUE (group_id, operation_id)
);

CREATE TABLE IF NOT EXISTS outside_operations (
    group_id TEXT NOT NULL REFERENCES outside_groups,
    operation_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    request_snapshot TEXT NOT NULL,
    response_snapshot TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    PRIMARY KEY (group_id, operation_id)
);

COMMIT;
