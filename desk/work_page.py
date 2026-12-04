from dataclasses import dataclass
from html import escape
from pathlib import Path
from sqlite3 import Connection
from string import Template
from uuid import uuid4

from desk.action_form import ActionForm, paper_path, render_action_form, request_path
from desk.resume import resume_old_operation
from jobs.lookup import get_job_for_paper
from jobs.plans import JobPlan
from jobs.substitute import list_substitutes
from press.accept import OperationPending, accept_imprint
from press.continue_job import check_second_imprint
from press.imprint import PressReceipt, read_imprints
from press.operations import ImprintRequest, InFlightOperations
from proof.catalog import Plate
from proof.retirement import require_available_plate


_TEMPLATE_PATH = Path(__file__).with_name('templates') / 'work_page.html'


@dataclass(frozen=True)
class WorkPage:
    status_code: int
    html: str


def _eligible_choices(db: Connection, job: JobPlan, facts: tuple[PressReceipt, ...]):
    if not facts:
        try:
            return 1, [require_available_plate(db, job.plate_for(1))], []
        except ValueError as error:
            return 1, [], [str(error)]
    plate_ids = [job.plate_for(2), *(item.plate_id for item in list_substitutes(db, job.paper_id))]
    available = []
    reasons = []
    for plate_id in plate_ids:
        try:
            available.append(check_second_imprint(db, job, plate_id, facts))
        except ValueError as error:
            reasons.append(str(error))
    return 2, available, reasons


def _show_choices(paper_id: str, sequence: int, choices: list[Plate], previous: ImprintRequest | None):
    items = []
    for plate in choices:
        plate_id = escape(plate.plate_id, quote=True)
        pattern = escape(plate.pattern)
        if previous and previous.sequence == sequence and previous.plate_id == plate.plate_id:
            action = render_action_form(ActionForm('press', previous))
        else:
            request = ImprintRequest(paper_id, uuid4().hex, sequence, plate.plate_id)
            href = escape(request_path(request), quote=True)
            action = (f'<a href="{href}" data-sequence="{sequence}" data-plate="{plate_id}">'
                      f'打开 {plate_id} 实压单</a>')
        items.append(f'<li>{action}<span class="pattern">{pattern}</span></li>')
    return '<ul>' + ''.join(items) + '</ul>' if items else '<p>本纸当前没有可实压的色版。</p>'


def _show_facts(facts: tuple[PressReceipt, ...]):
    if not facts:
        return '<p>尚无实压。</p>'
    rows = []
    for record in facts:
        request = record.request
        receipt = escape(record.receipt_id, quote=True)
        rows.append(f'<li data-receipt="{receipt}">第 {request.sequence} 笔 '
                    f'{escape(request.plate_id)} · 原执 {receipt}</li>')
    return '<ol>' + ''.join(rows) + '</ol>'


def _show_inspection(paper_id: str):
    href = escape(paper_path(paper_id), quote=True)
    return (f'<form method="post" action="{href}/inspect">'
            '<button>核收这张原纸</button></form>')


def _reprint_panel(db: Connection, paper_id: str) -> str:
    from reprint.groups import get_paper_group_id, get_group_status

    group_id = get_paper_group_id(db, paper_id)
    if group_id is None:
        facts = read_imprints(db, paper_id)
        if len(facts) == 1 and facts[0].request.sequence == 1:
            return ('<section data-reprint-entry><h2>补印交接</h2>'
                    '<p>本纸仅有首压，可在补印交接页为三张原纸开补印组。</p>'
                    '<p><a href="/reprints">前往补印交接开组</a></p></section>')
        return ''
    status = get_group_status(db, group_id)
    paper = next(item for item in status['papers'] if item['paper_id'] == paper_id)
    grant = status['grant']
    grant_items = ''.join(
        f'<li>{escape(screen["screen_id"])} · 色版 {escape(screen["plate_id"])}</li>'
        for screen in grant['screens'])
    available = '、'.join(escape(item) for item in paper['available_screen_ids']) or '—'
    reason = escape(paper['reason']) if paper['reason'] else '当前可办'
    outside = ('外桌原执已核回：' + escape(status['outside_receipt']['receipt_id'])
               if status['outside_receipt'] else '外桌原执待核')
    return (
        '<section data-reprint-group="' + escape(group_id, quote=True) + '"><h2>补印交接</h2>'
        f'<p>所属补印组：<a href="/reprints/{escape(group_id, quote=True)}">{escape(group_id)}</a></p>'
        f'<p data-rule>{escape(status["rule"])}</p>'
        f'<p>本纸当前获准实物：{available}</p><p>挡办说明：{reason}</p>'
        f'<p>{outside}</p><p>待点收余版：'
        + ('、'.join(escape(item) for item in status['unreturned_screen_ids']) or '无')
        + '</p><h3>领件获准网版（外桌纸 ' + escape(grant['paper_id']) + '）</h3>'
        f'<ul>{grant_items}</ul></section>'
    )


def get_work_page(db: Connection, active: InFlightOperations, paper_id: str,
                  previous: ImprintRequest | None = None, *, notice: str = '',
                  status_code: int = 200) -> WorkPage:
    job = get_job_for_paper(db, paper_id)
    feedback = [f'<p class="notice">{escape(notice)}</p>'] if notice else []
    resume = None
    rejected = False
    if previous is not None:
        if previous.paper_id != paper_id:
            raise ValueError('旧操作与当前原纸不一致')
        try:
            resume = resume_old_operation(db, active, ActionForm('lookup', previous))
        except ValueError as error:
            feedback.append(f'<p class="notice">{escape(str(error))}</p>')
            rejected = True
            status_code = 409

    facts = read_imprints(db, paper_id)
    inspection = ''
    reprint_panel = _reprint_panel(db, paper_id)
    if resume and resume.receipt:
        receipt = escape(resume.receipt.receipt_id, quote=True)
        operation = escape(resume.form.request.operation_id)
        feedback.append(f'<p data-original-receipt="{receipt}">原操作 {operation} 已成立 · 原执 {receipt}</p>')
    if rejected:
        state, actions = 'blocked', '<p>请从队列重新打开该纸。</p>'
    elif resume and resume.status == 'pending':
        state = 'pending'
        status_code = 202 if status_code == 200 else status_code
        operation = escape(resume.form.request.operation_id, quote=True)
        feedback.append(f'<p data-pending-operation="{operation}">原操作 {operation} 待查。</p>')
        actions = render_action_form(resume.form)
    elif [fact.request.sequence for fact in facts] == [1, 2]:
        state, actions = 'complete', '<p>双版实压齐套。</p>'
        inspection = _show_inspection(paper_id)
    elif _reprint_panel_belongs(db, paper_id):
        state = 'blocked'
        actions = '<p>该纸已入补印组，旧入口不再新办普通二压，请到补印交接页办理。</p>'
    else:
        sequence, choices, reasons = _eligible_choices(db, job, facts)
        state = 'ready' if choices else 'blocked'
        reusable = previous if resume and resume.status == 'not_committed' else None
        if reusable:
            feedback.append('<p>原操作尚未成立，请按本纸当前进度办理。</p>')
        feedback.extend(f'<p>{escape(reason)}</p>' for reason in reasons)
        actions = _show_choices(paper_id, sequence, choices, reusable)

    template = Template(_TEMPLATE_PATH.read_text(encoding='utf-8'))
    return WorkPage(status_code, template.substitute(
        paper=escape(paper_id, quote=True), first=escape(job.first_plate),
        second=escape(job.second_plate), state=state, feedback=''.join(feedback),
        facts=_show_facts(facts), actions=actions, inspection=inspection,
        reprint=reprint_panel,
    ))


def _reprint_panel_belongs(db: Connection, paper_id: str) -> bool:
    from reprint.groups import get_paper_group_id

    return get_paper_group_id(db, paper_id) is not None


def post_work_action(db: Connection, active: InFlightOperations, paper_id: str,
                     form: ActionForm) -> WorkPage:
    if form.request.paper_id != paper_id:
        raise ValueError('表单与当前原纸不一致')
    if form.action == 'press':
        try:
            accept_imprint(db, active, form.request)
        except OperationPending:
            return get_work_page(db, active, paper_id, form.request)
        except (ValueError, KeyError) as error:
            return get_work_page(db, active, paper_id, form.request,
                                 notice=str(error.args[0]), status_code=409)
    return get_work_page(db, active, paper_id, form.request)
