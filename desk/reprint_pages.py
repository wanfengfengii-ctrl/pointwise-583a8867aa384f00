"""补印交接的网页（内台与外桌共用同一服务，库内容决定可见角色）。"""
from html import escape
from sqlite3 import Connection

from reprint import groups as inside
from reprint import outside as outside_desk


def _shell(title: str, body: str) -> str:
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/static/workbench.css"><title>' + escape(title) +
            '</title><main><nav><a href="/">原纸队列</a> · <a href="/reprints">补印交接</a></nav>'
            '<h1>' + escape(title) + '</h1>' + body + '</main></html>')


def _form(action: str, fields: dict, button: str) -> str:
    hidden = ''.join(
        f'<input type="hidden" name="{escape(name)}" value="{escape(str(value), quote=True)}">'
        for name, value in fields.items())
    return f'<form method="post" action="{escape(action, quote=True)}">{hidden}<button>{escape(button)}</button></form>'


def _list_inside_groups(db: Connection) -> str:
    rows = db.execute('SELECT group_id FROM reprint_groups ORDER BY group_id').fetchall()
    if not rows:
        return '<p>本台尚无补印组。</p>'
    items = ''.join(
        f'<li><a href="/reprints/{escape(row["group_id"], quote=True)}">'
        f'补印组 {escape(row["group_id"])}</a></li>' for row in rows)
    return '<ul>' + items + '</ul>'


def _list_outside_groups(db: Connection) -> str:
    rows = db.execute('SELECT group_id FROM outside_groups ORDER BY group_id').fetchall()
    if not rows:
        return '<p>外桌库尚无装入的领件。</p>'
    items = ''.join(
        f'<li><a href="/reprints/{escape(row["group_id"], quote=True)}">'
        f'外桌补印组 {escape(row["group_id"])}</a></li>' for row in rows)
    return '<ul>' + items + '</ul>'


def render_reprints_home(db: Connection, notice: str = '') -> str:
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ''
    body = (
        notice_html +
        '<section><h2>内台补印组</h2>' + _list_inside_groups(db) +
        '<h3>新开补印组</h3>'
        '<form method="post" action="/reprints">'
        '<p><label>操作号 <input name="operation_id" required></label></p>'
        '<p><label>三张原纸号（逗号分隔，恰三张）<input name="paper_ids" required></label></p>'
        '<p><label>外桌原纸 <input name="outside_paper_id" required></label></p>'
        '<p><label>小网版实物（screen_id:plate_id，逗号分隔）<input name="screens" required></label></p>'
        '<button>开补印组</button></form></section>'
        '<section><h2>外桌装单</h2>' + _list_outside_groups(db) +
        '<h3>装入领件</h3>'
        '<form method="post" action="/reprints/load">'
        '<p><label>装单操作号 <input name="operation_id" required></label></p>'
        '<p><label>领件 JSON（含 group_id、paper_id、screens）<textarea name="grant" rows="6" cols="48" required></textarea></label></p>'
        '<button>装入领件</button></form></section>'
    )
    return _shell('补印交接', body)


def _paper_rows(status: dict) -> str:
    rows = []
    for paper in status['papers']:
        options = '、'.join(escape(item) for item in paper['available_screen_ids']) or '—'
        reason = escape(paper['reason']) if paper['reason'] else '可办'
        rows.append(f'<tr><td>{escape(paper["paper_id"])}</td><td>{options}</td><td>{reason}</td></tr>')
    return '<table border="1"><tr><th>原纸</th><th>当前可办实物</th><th>挡办说明</th></tr>' + ''.join(rows) + '</table>'


def render_inside_group_page(db: Connection, group_id: str, notice: str = '',
                             status_code: int = 200) -> tuple[int, str]:
    status = inside.get_group_status(db, group_id)
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ''
    grant = status['grant']
    grant_items = ''.join(
        f'<li>{escape(screen["screen_id"])} · 色版 {escape(screen["plate_id"])}</li>'
        for screen in grant['screens'])
    outside_receipt = status['outside_receipt']
    receipt_html = ('<p>外桌原执尚未核回。</p>' if outside_receipt is None else
                    '<p data-outside-receipt="' + escape(outside_receipt['receipt_id'], quote=True) +
                    '">外桌原执 ' + escape(outside_receipt['receipt_id']) +
                    ' · 实物 ' + escape(outside_receipt['screen_id']) +
                    ' · 色版 ' + escape(outside_receipt['plate_id']) + '</p>')
    unreturned = '、'.join(escape(item) for item in status['unreturned_screen_ids']) or '无'
    press_forms = []
    for paper in status['papers']:
        for screen_id in paper['available_screen_ids']:
            press_forms.append(_form(
                f'/reprints/{escape(group_id, quote=True)}/press',
                {'operation_id': '', 'paper_id': paper['paper_id'], 'screen_id': screen_id},
                f'{paper["paper_id"]} 用 {screen_id} 实压'))
    press_html = ('<p>当前没有可办的内台实压。</p>' if not press_forms else
                  ''.join(press_forms))
    receive_form = _form(
        f'/reprints/{escape(group_id, quote=True)}/receive',
        {'operation_id': '', 'receipt': ''}, '核回外桌原执（粘贴 receipt JSON）')
    return_form = _form(
        f'/reprints/{escape(group_id, quote=True)}/return',
        {'operation_id': '', 'screen_ids': ''}, '点收余版（逗号分隔实物号，可留空）')
    body = (
        notice_html +
        f'<p data-rule>{escape(status["rule"])}</p>'
        '<section><h2>领件规则与获准网版</h2>'
        f'<p>外桌原纸：{escape(grant["paper_id"])}</p><ul>{grant_items}</ul></section>'
        '<section><h2>原纸办理</h2>' + _paper_rows(status) + '</section>'
        '<section><h2>内台实压</h2>' + press_html + '</section>'
        '<section><h2>外桌核回</h2>' + receipt_html +
        f'<p>未用待点收实物：{unreturned}</p>' + receive_form + return_form + '</section>'
        '<section><h2>查回</h2>'
        '<form method="get" action="/reprints/' + escape(group_id, quote=True) + '/operations">'
        '<input name="operation_id" required><button>查补印操作</button></form></section>'
    )
    return status_code, _shell(f'补印组 {group_id}', body)


def render_outside_group_page(db: Connection, group_id: str, notice: str = '',
                              status_code: int = 200) -> tuple[int, str]:
    status = outside_desk.get_status(db, group_id)
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ''
    grant_items = ''.join(
        f'<li>{escape(screen["screen_id"])} · 色版 {escape(screen["plate_id"])}</li>'
        for screen in status['grant']['screens'])
    receipt = status['receipt']
    receipt_html = ('<p>尚未实压。</p>' if receipt is None else
                    '<p data-outside-receipt="' + escape(receipt['receipt_id'], quote=True) +
                    '">已实压原执 ' + escape(receipt['receipt_id']) + ' · 实物 ' +
                    escape(receipt['screen_id']) + ' · 色版 ' + escape(receipt['plate_id']) + '</p>')
    forms = []
    if receipt is None:
        for screen_id in status['available_screen_ids']:
            forms.append(_form(
                f'/reprints/{escape(group_id, quote=True)}/press',
                {'operation_id': '', 'paper_id': status['paper_id'], 'screen_id': screen_id},
                f'用 {screen_id} 实压 {status["paper_id"]}'))
    press_html = '<p>本桌已无可办实压。</p>' if not forms else ''.join(forms)
    body = (
        notice_html +
        f'<p data-rule>{escape(status["rule"])}</p>'
        '<section><h2>领件规则与获准网版</h2>'
        f'<p>外桌原纸：{escape(status["paper_id"])}</p><ul>{grant_items}</ul></section>'
        '<section><h2>本台实办原执</h2>' + receipt_html + press_html + '</section>'
        '<section><h2>查回</h2>'
        '<form method="get" action="/reprints/' + escape(group_id, quote=True) + '/operations">'
        '<input name="operation_id" required><button>查补印操作</button></form></section>'
    )
    return status_code, _shell(f'外桌补印组 {group_id}', body)
