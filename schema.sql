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

COMMIT;
