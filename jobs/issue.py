from sqlite3 import Connection

from jobs.papers import bind_paper
from jobs.plans import JobPlan, freeze_plan
from proof.pairing import get_approved_pair, require_approved_order


def issue_job(db: Connection, paper_id: str, approval_id: int,
              first_plate: str, second_plate: str) -> JobPlan:
    """Bind a paper and its original plan in the caller's write transaction."""
    approval = get_approved_pair(db, approval_id)
    require_approved_order(db, approval, first_plate, second_plate)
    paper = bind_paper(db, paper_id)
    inserted = db.execute(
        '''INSERT INTO jobs (paper_id, approval_id, first_plate, second_plate)
           VALUES (?, ?, ?, ?)''',
        (paper.paper_id, approval.approval_id, first_plate, second_plate),
    )
    return freeze_plan(inserted.lastrowid, paper.paper_id, approval)
