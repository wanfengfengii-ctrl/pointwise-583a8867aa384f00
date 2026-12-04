from sqlite3 import Connection

from jobs.papers import get_paper
from jobs.plans import JobPlan


def get_job_for_paper(db: Connection, paper_id: str) -> JobPlan:
    paper = get_paper(db, paper_id)
    row = db.execute('SELECT * FROM jobs WHERE paper_id = ?', (paper.paper_id,)).fetchone()
    if row is None:
        raise KeyError(f'原纸尚未签发印单：{paper_id}')
    return JobPlan(**dict(row))


def list_issued_jobs(db: Connection) -> tuple[JobPlan, ...]:
    rows = db.execute('SELECT * FROM jobs ORDER BY paper_id')
    return tuple(JobPlan(**dict(row)) for row in rows)
