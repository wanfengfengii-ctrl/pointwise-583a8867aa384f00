from dataclasses import asdict, dataclass

from proof.pairing import ApprovedPair


@dataclass(frozen=True)
class JobPlan:
    job_id: int
    paper_id: str
    approval_id: int
    first_plate: str
    second_plate: str

    def plate_for(self, sequence: int) -> str:
        if sequence == 1:
            return self.first_plate
        if sequence == 2:
            return self.second_plate
        raise ValueError('双版安排仅接受序次一或二')

    def as_dict(self):
        return asdict(self)


def freeze_plan(job_id: int, paper_id: str, approval: ApprovedPair) -> JobPlan:
    return JobPlan(job_id, paper_id, approval.approval_id, approval.first_plate, approval.second_plate)
