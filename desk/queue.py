from html import escape
from sqlite3 import Connection

from desk.action_form import paper_path
from jobs.lookup import list_issued_jobs


def render_queue(db: Connection) -> str:
    rows = []
    for job in list_issued_jobs(db):
        href = escape(paper_path(job.paper_id), quote=True)
        first = escape(job.first_plate)
        second = escape(job.second_plate)
        rows.append(f'<li><a href="{href}">{escape(job.paper_id)}</a> · {first} → {second}</li>')
    listing = '<ul>' + ''.join(rows) + '</ul>' if rows else '<p>当班尚无已签发原纸。</p>'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/static/workbench.css"><title>原纸队列</title>'
            '<main><h1>原纸队列</h1>' + listing + '</main></html>')
