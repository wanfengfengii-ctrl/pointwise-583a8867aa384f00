import json
from dataclasses import dataclass
from sqlite3 import Connection

from inspection.check import check_paper
from inspection.lineage import PlateLineage, build_lineage
from jobs.lookup import get_job_for_paper


@dataclass(frozen=True)
class Acceptance:
    acceptance_id: str
    paper_id: str
    lineage: tuple[PlateLineage, ...]

    def as_dict(self):
        return {'acceptance_id': self.acceptance_id, 'paper_id': self.paper_id,
                'lineage': [item.as_dict() for item in self.lineage]}

    @classmethod
    def from_snapshot(cls, snapshot: str):
        value = json.loads(snapshot)
        lineage = tuple(
            PlateLineage(entry['sequence'], entry['plate_id'], entry['operation_id'],
                         entry['receipt_id'], entry.get('screen_id'))
            for entry in value['lineage']
        )
        return cls(value['acceptance_id'], value['paper_id'], lineage)


def seal_paper(db: Connection, paper_id: str) -> Acceptance:
    with db:
        db.execute('BEGIN IMMEDIATE')
        job = get_job_for_paper(db, paper_id)
        prior = db.execute('SELECT snapshot FROM acceptances WHERE paper_id = ?', (paper_id,)).fetchone()
        if prior is not None:
            return Acceptance.from_snapshot(prior['snapshot'])
        check = check_paper(db, paper_id)
        if not check.acceptable:
            raise ValueError(check.reason)
        report = Acceptance(f'A-{job.job_id}', paper_id, build_lineage(check.imprints))
        db.execute(
            'INSERT INTO acceptances (acceptance_id, paper_id, snapshot) VALUES (?, ?, ?)',
            (report.acceptance_id, paper_id, json.dumps(report.as_dict(), ensure_ascii=False)),
        )
        return report
