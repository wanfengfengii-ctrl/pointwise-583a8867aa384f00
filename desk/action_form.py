from dataclasses import dataclass
from html import escape
from urllib.parse import quote, urlencode

from press.operations import ImprintRequest


@dataclass(frozen=True)
class ActionForm:
    action: str
    request: ImprintRequest


def paper_path(paper_id: str) -> str:
    return '/papers/' + quote(paper_id, safe='')


def request_path(request: ImprintRequest) -> str:
    query = urlencode({'operation_id': request.operation_id, 'sequence': request.sequence,
                       'plate_id': request.plate_id})
    return paper_path(request.paper_id) + '?' + query


def read_action_form(fields) -> ActionForm:
    action = fields.get('action')
    if action not in ('press', 'lookup'):
        raise ValueError('工作页动作须为实压或查回')
    sequence = fields.get('sequence')
    if sequence not in ('1', '2'):
        raise ValueError('工作页实压序次须为一或二')
    request = ImprintRequest(fields.get('paper_id'), fields.get('operation_id'), int(sequence),
                             fields.get('plate_id'))
    return ActionForm(action, request)


def render_action_form(form: ActionForm) -> str:
    request = form.request
    fields = {'action': form.action, 'paper_id': request.paper_id,
              'operation_id': request.operation_id, 'sequence': request.sequence,
              'plate_id': request.plate_id}
    hidden = ''.join(
        f'<input type="hidden" name="{name}" value="{escape(str(value), quote=True)}">'
        for name, value in fields.items()
    )
    label = '查回原操作' if form.action == 'lookup' else f'实压 {request.plate_id} 版'
    target = escape(request_path(request), quote=True)
    return f'<form method="post" action="{target}">{hidden}<button>{escape(label)}</button></form>'
