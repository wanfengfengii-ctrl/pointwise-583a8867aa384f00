import argparse
import json
import sqlite3
from contextlib import closing
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from desk.action_form import read_action_form
from desk.queue import render_queue
from desk.work_page import get_work_page, post_work_action
from inspection.readback import read_acceptance
from inspection.seal import seal_paper
from jobs.issue import issue_job
from jobs.lookup import get_job_for_paper
from jobs.substitute import register_substitute
from press.accept import OperationPending, accept_imprint
from press.imprint import read_imprints
from press.operations import ImprintRequest, InFlightOperations
from press.receipts import lookup_receipt
from proof.catalog import get_plate, register_plate
from proof.pairing import approve_pair
from proof.retirement import retire_plate
from reprint import groups as reprint_groups
from reprint import outside as outside_desk
from reprint.state import ReprintInFlight
from reprint.validation import (ReprintInputError, require_grant, require_paper_ids,
                                require_screens, require_screen_ids, require_text as require_reprint_text)
from desk.reprint_pages import (render_inside_group_page, render_reprints_home,
                                render_outside_group_page)


_ROOT = Path(__file__).resolve().parents[1]


def connect_store(database):
    db = sqlite3.connect(database, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def initialize_store(database):
    with closing(connect_store(database)) as db:
        db.execute('PRAGMA journal_mode = WAL').fetchone()
        db.executescript((_ROOT / 'schema.sql').read_text(encoding='utf-8'))
        columns = {row['name'] for row in db.execute('PRAGMA table_info(imprints)')}
        if 'screen_id' not in columns:
            db.execute('ALTER TABLE imprints ADD COLUMN screen_id TEXT')


def load_example_shift(database) -> bool:
    sample = json.loads((_ROOT / 'examples' / 'shift.json').read_text(encoding='utf-8'))
    shift_id = sample['shift_id']
    with closing(connect_store(database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM imported_shifts WHERE shift_id = ?', (shift_id,)).fetchone():
            return False
        for plate in sample['plates']:
            register_plate(db, **plate)
        for job in sample['jobs']:
            first, second = job['first_plate'], job['second_plate']
            approved = approve_pair(db, first, second)
            issue_job(db, job['paper_id'], approved.approval_id, first, second)
        db.execute('INSERT INTO imported_shifts (shift_id) VALUES (?)', (shift_id,))
        return True


class InputError(ValueError):
    pass


def _fields(raw):
    try:
        grouped = parse_qs(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=16)
    except ValueError as error:
        raise InputError('表单字段格式无效') from error
    if any(len(values) != 1 for values in grouped.values()):
        raise InputError('表单字段不得重复')
    return {name: values[0] for name, values in grouped.items()}


def _text(payload, name):
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise InputError(f'{name} 须为非空字符串')
    return value


def _integer(payload, name):
    value = payload.get(name)
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise InputError(f'{name} 须为有效正整数')
    return value


def _recovery_context(paper_id, query):
    if not query:
        return None
    fields = _fields(query)
    if set(fields) != {'operation_id', 'sequence', 'plate_id'}:
        raise InputError('旧页须提供原操作号、序次及实压版')
    try:
        return read_action_form({**fields, 'action': 'lookup', 'paper_id': paper_id}).request
    except ValueError as error:
        raise InputError(str(error)) from error


def _acceptance_page(report):
    number = escape(report.acceptance_id, quote=True)
    paper = escape(report.paper_id)
    href = '/acceptances/' + quote(report.acceptance_id, safe='')
    rows = ''.join(
        f'<li>第 {row.sequence} 笔 {escape(row.plate_id)} · 原执 {escape(row.receipt_id)}</li>'
        for row in report.lineage
    )
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/static/workbench.css"><title>验收件</title>'
            f'<main><nav><a href="/">原纸队列</a></nav><h1>验收件 {number}</h1>'
            f'<p>原纸 {paper}</p><ol>{rows}</ol><a href="{href}">按号领取验收件</a></main></html>')


class WorkbenchHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle('GET')

    def do_POST(self):
        self._handle('POST')

    def _handle(self, method):
        target = urlsplit(self.path)
        parts = tuple(unquote(part) for part in target.path.split('/')[1:])
        is_api = parts[:1] == ('api',)
        try:
            with closing(connect_store(self.server.database)) as db:
                if is_api:
                    code, payload = self._api(db, method, parts[1:])
                    self._json(code, payload)
                else:
                    self._desk(db, method, parts, target.query)
        except (BrokenPipeError, ConnectionResetError):
            return
        except (InputError, UnicodeError) as error:
            self._error(is_api, 400, str(error))
        except ReprintInputError as error:
            self._error(is_api, 400, str(error))
        except KeyError as error:
            self._error(is_api, 404, str(error.args[0]))
        except ValueError as error:
            self._error(is_api, 409, str(error))
        except sqlite3.Error as error:
            self.log_error('SQLite: %s', error)
            self._error(is_api, 500, '存储办理失败，请按原号查回')

    def _body(self, media_type):
        if self.headers.get_content_type() != media_type:
            raise InputError(f'请求正文类型须为 {media_type}')
        try:
            size = int(self.headers.get('Content-Length', ''))
        except ValueError as error:
            raise InputError('缺少有效正文长度') from error
        if not 0 <= size <= 131072:
            raise InputError('请求正文长度无效')
        data = self.rfile.read(size)
        if len(data) != size:
            raise InputError('请求正文未送齐')
        return data.decode('utf-8')

    def _read_json(self):
        try:
            value = json.loads(self._body('application/json'))
        except json.JSONDecodeError as error:
            raise InputError('JSON 正文无效') from error
        if not isinstance(value, dict):
            raise InputError('JSON 正文须为对象')
        return value

    def _desk(self, db, method, parts, query):
        active = self.server.in_flight
        match method, parts:
            case 'GET', ('',):
                self._html(200, render_queue(db))
            case 'GET', ('static', 'workbench.css'):
                data = (_ROOT / 'desk' / 'static' / 'workbench.css').read_bytes()
                self._send(200, 'text/css; charset=utf-8', data)
            case 'GET', ('papers', paper):
                page = get_work_page(db, active, paper, _recovery_context(paper, query))
                self._html(page.status_code, page.html)
            case 'POST', ('papers', paper):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                try:
                    form = read_action_form(fields)
                except ValueError as error:
                    raise InputError(str(error)) from error
                context = _recovery_context(paper, query)
                if context is not None and form.request != context:
                    raise InputError('表单内容与原办理链接不一致')
                page = post_work_action(db, active, paper, form)
                self._html(page.status_code, page.html)
            case 'POST', ('papers', paper, 'inspect'):
                try:
                    report = seal_paper(db, paper)
                except ValueError as error:
                    page = get_work_page(db, active, paper, notice=str(error), status_code=409)
                    self._html(page.status_code, page.html)
                else:
                    self._html(201, _acceptance_page(report))
            case 'GET', ('acceptances', number):
                self._html(200, _acceptance_page(read_acceptance(db, number)))
            case 'GET', ('reprints',):
                self._html(200, render_reprints_home(db))
            case 'POST', ('reprints',):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                paper_ids = self._parse_paper_id_list(fields.get('paper_ids', ''))
                screens = self._parse_screen_list(fields.get('screens', ''))
                operation_id = fields.get('operation_id', '')
                outside_paper_id = fields.get('outside_paper_id', '')
                if not operation_id.strip() or not outside_paper_id.strip():
                    raise InputError('操作号与外桌原纸不能为空')
                status, _code = reprint_groups.open_group(
                    db, self.server.reprint_in_flight, operation_id, paper_ids,
                    outside_paper_id, screens)
                self._html(*self._reprint_html_page(db, status['group_id']))
            case 'POST', ('reprints', 'load'):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                try:
                    grant = json.loads(fields.get('grant', ''))
                    if not isinstance(grant, dict):
                        raise InputError('领件须为 JSON 对象')
                    operation_id = fields.get('operation_id', '')
                    if not operation_id.strip():
                        raise InputError('装单操作号不能为空')
                except json.JSONDecodeError as error:
                    raise InputError(f'领件 JSON 无效：{error}') from error
                try:
                    status, _code = outside_desk.load_grant(
                        db, self.server.reprint_in_flight, operation_id, grant)
                except (ValueError, KeyError) as error:
                    self._html(409, render_reprints_home(db, str(error)))
                    return
                self._html(*self._reprint_html_page(db, status['group_id']))
            case 'GET', ('reprints', group):
                self._html(*self._reprint_html_page(db, group))
            case 'POST', ('reprints', group, 'press'):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                operation_id = fields.get('operation_id', '')
                paper_id = fields.get('paper_id', '')
                screen_id = fields.get('screen_id', '')
                if not operation_id.strip() or not paper_id.strip() or not screen_id.strip():
                    raise InputError('实压须含操作号、原纸号与实物号')
                try:
                    self._reprint_press(
                        db, self.server.reprint_in_flight, group, operation_id, paper_id, screen_id)
                except ValueError as error:
                    self._html(*self._reprint_html_page(db, group, str(error), 409))
                    return
                self._html(*self._reprint_html_page(db, group))
            case 'POST', ('reprints', group, 'receive'):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                try:
                    receipt = json.loads(fields.get('receipt', ''))
                except json.JSONDecodeError as error:
                    raise InputError('外桌回件须为 receipt JSON') from error
                operation_id = fields.get('operation_id', '')
                if not operation_id.strip():
                    raise InputError('核回操作号不能为空')
                try:
                    reprint_groups.receive_outside_receipt(
                        db, self.server.reprint_in_flight, group, operation_id, receipt)
                except ValueError as error:
                    self._html(*self._reprint_html_page(db, group, str(error), 409))
                    return
                self._html(*self._reprint_html_page(db, group))
            case 'POST', ('reprints', group, 'return'):
                fields = _fields(self._body('application/x-www-form-urlencoded'))
                operation_id = fields.get('operation_id', '')
                if not operation_id.strip():
                    raise InputError('点收操作号不能为空')
                raw = fields.get('screen_ids', '')
                screen_ids = [item.strip() for item in raw.split(',') if item.strip()]
                try:
                    reprint_groups.return_screens(
                        db, self.server.reprint_in_flight, group, operation_id, screen_ids)
                except ValueError as error:
                    self._html(*self._reprint_html_page(db, group, str(error), 409))
                    return
                self._html(*self._reprint_html_page(db, group))
            case 'GET', ('reprints', group, 'operations'):
                query_fields = _fields(query)
                operation = query_fields.get('operation_id', '')
                if not operation.strip():
                    raise InputError('查回须提供操作号')
                code, status = self._reprint_lookup(
                    db, self.server.reprint_in_flight, group, operation)
                self._json(code, status)
            case _:
                raise KeyError('工作台入口未找到')

    def _reprint_html_page(self, db, group, notice='', status_code=200):
        inside_row = db.execute(
            'SELECT 1 FROM reprint_groups WHERE group_id = ?', (group,)).fetchone()
        if inside_row is not None:
            return render_inside_group_page(db, group, notice, status_code)
        return render_outside_group_page(db, group, notice, status_code)

    @staticmethod
    def _parse_paper_id_list(raw):
        papers = [item.strip() for item in raw.split(',') if item.strip()]
        if len(papers) != 3 or len(set(papers)) != 3:
            raise InputError('paper_ids 须为恰含三个不同原纸号的列表')
        if any(item in ('.', '..') for item in papers):
            raise InputError('原纸号无效')
        return papers

    @staticmethod
    def _parse_screen_list(raw):
        screens = []
        seen = set()
        for chunk in (item.strip() for item in raw.split(',') if item.strip()):
            parts = chunk.split(':', 1)
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                raise InputError('网版须按 screen_id:plate_id 填写')
            screen_id, plate_id = parts[0].strip(), parts[1].strip()
            if screen_id in seen:
                raise InputError(f'实物号重复：{screen_id}')
            seen.add(screen_id)
            screens.append({'screen_id': screen_id, 'plate_id': plate_id})
        if not screens:
            raise InputError('至少登记一件小网版实物')
        return screens

    def _api(self, db, method, parts):
        active = self.server.in_flight
        reprint_active = self.server.reprint_in_flight
        match method, parts:
            case 'GET', ('plates', plate):
                return 200, get_plate(db, plate).as_dict()
            case 'GET', ('papers', paper, 'operations', operation):
                get_job_for_paper(db, paper)
                lookup = lookup_receipt(db, active, paper, operation)
                return (202 if lookup.status == 'pending' else 200), lookup.as_dict()
            case 'GET', ('papers', paper, 'imprints'):
                get_job_for_paper(db, paper)
                return 200, {'paper_id': paper, 'imprints': [record.as_dict() for record in read_imprints(db, paper)]}
            case 'GET', ('acceptances', number):
                return 200, read_acceptance(db, number).as_dict()
            case 'GET', ('reprints',):
                return 200, self._reprint_index(db)
            case 'POST', ('reprints',):
                payload = self._read_json()
                operation_id = require_reprint_text(payload, 'operation_id')
                request = {'operation_id': operation_id,
                           'paper_ids': require_paper_ids(payload),
                           'outside_paper_id': require_reprint_text(payload, 'outside_paper_id'),
                           'screens': require_screens(payload)}
                response, code = reprint_groups.open_group(
                    db, reprint_active, operation_id, request['paper_ids'],
                    request['outside_paper_id'], request['screens'])
                return code, response
            case 'POST', ('reprints', 'load'):
                payload = self._read_json()
                grant = require_grant(payload)
                operation_id = require_reprint_text(payload, 'operation_id')
                response, code = outside_desk.load_grant(db, reprint_active, operation_id, grant)
                return code, response
            case 'GET', ('reprints', group):
                return 200, self._reprint_group_status(db, group)
            case 'POST', ('reprints', group, 'press'):
                payload = self._read_json()
                response, code = self._reprint_press(
                    db, reprint_active, group,
                    require_reprint_text(payload, 'operation_id'),
                    require_reprint_text(payload, 'paper_id'),
                    require_reprint_text(payload, 'screen_id'))
                return code, response
            case 'POST', ('reprints', group, 'receive'):
                payload = self._read_json()
                receipt = payload.get('receipt')
                if not isinstance(receipt, dict):
                    raise ReprintInputError('receive 须提交外桌回件 receipt 对象')
                response, code = reprint_groups.receive_outside_receipt(
                    db, reprint_active, group,
                    require_reprint_text(payload, 'operation_id'), receipt)
                return code, response
            case 'POST', ('reprints', group, 'return'):
                payload = self._read_json()
                response, code = reprint_groups.return_screens(
                    db, reprint_active, group,
                    require_reprint_text(payload, 'operation_id'),
                    require_screen_ids(payload))
                return code, response
            case 'GET', ('reprints', group, 'operations', operation):
                return self._reprint_lookup(db, reprint_active, group, operation)
            case 'POST', ('imprints',):
                payload = self._read_json()
                try:
                    request = ImprintRequest(_text(payload, 'paper_id'), _text(payload, 'operation_id'),
                                             _integer(payload, 'sequence'), _text(payload, 'plate_id'))
                except ValueError as error:
                    raise InputError(str(error)) from error
                try:
                    return 200, accept_imprint(db, active, request).as_dict()
                except OperationPending:
                    return 202, {'status': 'pending', 'paper_id': request.paper_id,
                                 'operation_id': request.operation_id, 'receipt': None}
            case 'POST', ('papers', paper, 'inspect'):
                return 201, seal_paper(db, paper).as_dict()
            case 'POST', _:
                payload = self._read_json()
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    return self._catalog_or_jobs(db, parts, payload)
            case _:
                raise KeyError('业务接口未找到')

    def _reprint_index(self, db):
        inside = [row['group_id'] for row in db.execute(
            'SELECT group_id FROM reprint_groups ORDER BY group_id')]
        outside = [row['group_id'] for row in db.execute(
            'SELECT group_id FROM outside_groups ORDER BY group_id')]
        return {'inside_group_ids': inside, 'outside_group_ids': outside}

    def _reprint_group_status(self, db, group):
        inside_row = db.execute(
            'SELECT 1 FROM reprint_groups WHERE group_id = ?', (group,)).fetchone()
        if inside_row is not None:
            return reprint_groups.get_group_status(db, group)
        return outside_desk.get_status(db, group)

    def _reprint_press(self, db, reprint_active, group, operation_id, paper_id, screen_id):
        inside_row = db.execute(
            'SELECT 1 FROM reprint_groups WHERE group_id = ?', (group,)).fetchone()
        if inside_row is not None:
            return reprint_groups.inside_press(
                db, reprint_active, group, operation_id, paper_id, screen_id)
        return outside_desk.press(
            db, reprint_active, group, operation_id, paper_id, screen_id)

    def _reprint_lookup(self, db, reprint_active, group, operation):
        inside_row = db.execute(
            'SELECT 1 FROM reprint_groups WHERE group_id = ?', (group,)).fetchone()
        if inside_row is not None:
            return reprint_groups.lookup_operation(db, reprint_active, group, operation)
        return outside_desk.lookup_operation(db, reprint_active, group, operation)

    def _catalog_or_jobs(self, db, parts, payload):
        match parts:
            case ('plates',):
                plate = register_plate(db, _text(payload, 'plate_id'), _text(payload, 'pattern'),
                                       payload.get('origin'), payload.get('marks'))
                return 201, plate.as_dict()
            case ('plates', plate, 'retire'):
                return 200, retire_plate(db, plate).as_dict()
            case ('pairs',):
                pair = approve_pair(db, _text(payload, 'first_plate'), _text(payload, 'second_plate'))
                return 201, pair.as_dict()
            case ('jobs',):
                job = issue_job(db, _text(payload, 'paper_id'), _integer(payload, 'approval_id'),
                                _text(payload, 'first_plate'), _text(payload, 'second_plate'))
                return 201, job.as_dict()
            case ('papers', paper, 'substitutes'):
                return 201, register_substitute(db, paper, _text(payload, 'plate_id')).as_dict()
            case _:
                raise KeyError('业务接口未找到')

    def _send(self, status, content_type, body):
        try:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # Sending the response is outside the business transaction.
            return

    def _json(self, status, payload):
        self._send(status, 'application/json; charset=utf-8',
                   json.dumps(payload, ensure_ascii=False).encode('utf-8'))

    def _html(self, status, text):
        self._send(status, 'text/html; charset=utf-8', text.encode('utf-8'))

    def _error(self, is_api, status, message):
        if is_api:
            self._json(status, {'error': message})
        else:
            self._html(status, '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                       f'<main><p>{escape(message)}</p><a href="/">原纸队列</a></main></html>')


class WorkbenchServer(ThreadingHTTPServer):
    def __init__(self, host, port, database):
        self.database = database
        self.in_flight = InFlightOperations()
        self.reprint_in_flight = ReprintInFlight()
        super().__init__((host, port), WorkbenchHandler)


def serve(database, host='127.0.0.1', port=8000):
    initialize_store(database)
    with WorkbenchServer(host, port, database) as server:
        print(f'工作台已启用 http://{host}:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


def _demo():
    from tempfile import TemporaryDirectory
    from threading import Thread
    from urllib.request import ProxyHandler, Request, build_opener

    with TemporaryDirectory(prefix='screenprint-demo-') as directory:
        database = Path(directory) / 'shift.sqlite3'
        initialize_store(database)
        load_example_shift(database)
        with WorkbenchServer('127.0.0.1', 0, database) as server:
            worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
            worker.start()
            base = f'http://127.0.0.1:{server.server_port}'
            client = build_opener(ProxyHandler({}))

            def fetch(path, payload=None, *, form=False, discard=False):
                headers = {}
                data = None
                if payload is not None:
                    headers['Content-Type'] = ('application/x-www-form-urlencoded' if form
                                               else 'application/json')
                    data = (urlencode(payload) if form else json.dumps(payload)).encode('utf-8')
                with client.open(Request(base + path, data=data, headers=headers), timeout=10) as response:
                    raw = response.read()
                    if discard:
                        return None
                    if response.headers.get_content_type() == 'application/json':
                        return json.loads(raw)
                    return raw.decode('utf-8')

            def press_form(sequence, plate, operation):
                context = {'sequence': str(sequence), 'plate_id': plate, 'operation_id': operation}
                return '/papers/A-01?' + urlencode(context), {**context, 'paper_id': 'A-01', 'action': 'press'}

            try:
                first_url, first = press_form(1, 'P', 'demo-1')
                fetch(first_url, first, form=True, discard=True)
                fetch('/api/plates/S/retire', {})
                fetch('/api/papers/A-01/substitutes', {'plate_id': 'T'})
                page = fetch(first_url)
                first_receipt = fetch('/api/papers/A-01/operations/demo-1')['receipt']
                if f'data-original-receipt="{first_receipt["receipt_id"]}"' not in page or 'data-plate="T"' not in page:
                    raise RuntimeError('重开的网页没有显示原执及替代版')
                second_url, second = press_form(2, 'T', 'demo-2')
                fetch(second_url, second, form=True)
                records = fetch('/api/papers/A-01/imprints')['imprints']
                signed = fetch('/api/papers/A-01/inspect', {})
                archived = fetch('/api/acceptances/' + signed['acceptance_id'])
                actual = [[item['sequence'], item['plate_id']] for item in records]
                expected = [[1, 'P'], [2, 'T']]
                expected_archive = [[1, 'P', 'demo-1', 'R-1'], [2, 'T', 'demo-2', 'R-2']]
                actual_archive = [[item['sequence'], item['plate_id'], item['operation_id'], item['receipt_id']]
                                  for item in archived['lineage']]
                if (actual != expected or archived != signed or archived['paper_id'] != 'A-01'
                        or actual_archive != expected_archive):
                    raise RuntimeError('实压记录或验收出处与当班剧本不符')
                scenario = {
                    'case_id': 'V4.retirement_view',
                    'input': {'paper_id': 'A-01', 'planned': ['P', 'S'], 'retired': 'S', 'chosen': 'T'},
                    'expected': expected, 'actual': actual, 'downstream_expected': expected_archive,
                    'downstream_actual': actual_archive,
                    'code_paths': ['desk/work_page.py', 'desk/resume.py', 'press/continue_job.py', 'inspection/seal.py'],
                    'oracle': '手按提交顺序列 P、T，各是干净库的第 1 和第 2 笔实压。',
                }
                print('POINTWISE_SCENARIO ' + json.dumps(scenario, ensure_ascii=False))
            finally:
                server.shutdown()
                worker.join()


def main(argv=None):
    parser = argparse.ArgumentParser(description='河湾社区丝印工作台')
    commands = parser.add_subparsers(dest='command', required=True)
    seed = commands.add_parser('seed', help='显式导入当班样例')
    seed.add_argument('--db', default='workbench.sqlite3')
    run = commands.add_parser('serve', help='启动本机工作台')
    run.add_argument('--db', default='workbench.sqlite3')
    run.add_argument('--host', default='127.0.0.1')
    run.add_argument('--port', type=int, default=8000)
    commands.add_parser('demo', help='在临时库演示续印和验收')
    arguments = parser.parse_args(argv)
    if arguments.command == 'demo':
        _demo()
    elif arguments.command == 'seed':
        try:
            initialize_store(arguments.db)
            inserted = load_example_shift(arguments.db)
        except (ValueError, KeyError, sqlite3.Error) as error:
            parser.exit(1, f'当班样例导入失败：{error}\n')
        print('已导入当班样例' if inserted else '该班样例已导入')
    else:
        serve(arguments.db, arguments.host, arguments.port)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
