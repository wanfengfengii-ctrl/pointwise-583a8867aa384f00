from dataclasses import dataclass
from sqlite3 import Connection


@dataclass(frozen=True)
class Paper:
    paper_id: str


def bind_paper(db: Connection, paper_id: str) -> Paper:
    if not isinstance(paper_id, str) or not paper_id.strip() or paper_id in ('.', '..'):
        raise ValueError('原纸号无效')
    result = db.execute(
        'INSERT INTO papers (paper_id) VALUES (?) ON CONFLICT(paper_id) DO NOTHING',
        (paper_id,),
    )
    if result.rowcount == 0:
        raise ValueError(f'原纸已有印单：{paper_id}')
    return Paper(paper_id)


def get_paper(db: Connection, paper_id: str) -> Paper:
    row = db.execute('SELECT paper_id FROM papers WHERE paper_id = ?', (paper_id,)).fetchone()
    if row is None:
        raise KeyError(f'未知原纸：{paper_id}')
    return Paper(row['paper_id'])
