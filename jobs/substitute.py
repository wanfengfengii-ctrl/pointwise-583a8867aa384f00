from dataclasses import asdict, dataclass
from sqlite3 import Connection

from jobs.lookup import get_job_for_paper
from proof.catalog import get_plate


@dataclass(frozen=True)
class SubstituteCandidate:
    job_id: int
    plate_id: str

    def as_dict(self):
        return asdict(self)


def register_substitute(db: Connection, paper_id: str, plate_id: str) -> SubstituteCandidate:
    job = get_job_for_paper(db, paper_id)
    plate = get_plate(db, plate_id)
    if plate.plate_id in (job.first_plate, job.second_plate):
        raise ValueError('替代版须为原双版安排之外的色版')
    db.execute(
        '''INSERT INTO substitutes (job_id, plate_id) VALUES (?, ?)
           ON CONFLICT(job_id, plate_id) DO NOTHING''', (job.job_id, plate.plate_id),
    )
    return SubstituteCandidate(job.job_id, plate.plate_id)


def list_substitutes(db: Connection, paper_id: str) -> tuple[SubstituteCandidate, ...]:
    job = get_job_for_paper(db, paper_id)
    rows = db.execute('SELECT * FROM substitutes WHERE job_id = ? ORDER BY plate_id', (job.job_id,))
    return tuple(SubstituteCandidate(**dict(row)) for row in rows)
