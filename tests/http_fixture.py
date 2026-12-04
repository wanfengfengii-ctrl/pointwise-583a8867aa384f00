import json
import socket
import unittest
from contextlib import closing
from dataclasses import dataclass
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import quote, urlencode

from desk.server import WorkbenchServer, initialize_store, load_example_shift


@dataclass
class Form:
    target: str
    fields: dict[str, str]


class WorkMarkup(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.choices = {}
        self.forms = []
        self._form = None
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'a' and 'data-plate' in fields:
            self.choices[(int(fields['data-sequence']), fields['data-plate'])] = fields['href']
        if tag == 'form':
            self._form = Form(fields['action'], {})
        if tag == 'input' and self._form is not None and fields.get('type') == 'hidden':
            self._form.fields[fields['name']] = fields['value']

    def handle_endtag(self, tag):
        if tag == 'form' and self._form is not None:
            self.forms.append(self._form)
            self._form = None


def plate_input(plate_id, pattern='芦苇', origin=(10, 20), points=((1, 2), (4, 2))):
    return {'plate_id': plate_id, 'pattern': pattern, 'origin': list(origin),
            'marks': [{'name': name, 'x': x, 'y': y} for name, (x, y) in zip(('u', 'v'), points)]}


class WorkbenchCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix='screenprint-test-'))
        self.database = Path(directory) / 'workbench.sqlite3'
        self.server = None
        self.addCleanup(self.stop_server)
        self.start_server()

    def start_server(self):
        initialize_store(self.database)
        self.server = WorkbenchServer('127.0.0.1', 0, self.database)
        self.worker = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.worker.start()

    def stop_server(self):
        if self.server is not None:
            self.server.shutdown()
            self.worker.join()
            self.server.server_close()
            self.server = None

    def restart(self):
        self.stop_server()
        self.start_server()

    def seed(self):
        return load_example_shift(self.database)

    def request(self, path, payload=None, *, form=False):
        headers = {}
        data = None
        if payload is not None:
            headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
            data = (urlencode(payload) if form else json.dumps(payload)).encode('utf-8')
        with closing(HTTPConnection('127.0.0.1', self.server.server_port, timeout=12)) as connection:
            connection.request('GET' if data is None else 'POST', path, body=data, headers=headers)
            with connection.getresponse() as response:
                body = response.read().decode('utf-8')
                if response.headers.get_content_type() == 'application/json':
                    body = json.loads(body)
                return response.status, body

    def discard_post_response(self, form, *, truncate=False):
        data = urlencode(form.fields).encode('ascii')
        headers = (f'POST {form.target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n'
                   'Content-Type: application/x-www-form-urlencoded\r\n'
                   f'Content-Length: {len(data)}\r\n\r\n').encode('ascii')
        with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=12) as client:
            client.sendall(headers + (data[:-1] if truncate else data))
            client.shutdown(socket.SHUT_WR)
            # End of stream synchronizes with dispatch. No response data reaches the recovery step.
            while client.recv(4096):
                pass

    def approval(self, first, second):
        code, body = self.request('/api/pairs', {'first_plate': first, 'second_plate': second})
        self.assertEqual(code, 201, body)
        return body

    def issue(self, paper, first, second):
        approval = self.approval(first, second)
        request = {'paper_id': paper, 'approval_id': approval['approval_id'],
                   'first_plate': first, 'second_plate': second}
        code, body = self.request('/api/jobs', request)
        self.assertEqual(code, 201, body)
        return body

    def open_form(self, paper, sequence, plate):
        code, page = self.request('/papers/' + quote(paper, safe=''))
        self.assertEqual(code, 200, page)
        choices = WorkMarkup(page).choices
        self.assertIn((sequence, plate), choices)
        path = choices[(sequence, plate)]
        code, page = self.request(path)
        self.assertEqual(code, 200, page)
        forms = [form for form in WorkMarkup(page).forms if form.fields.get('action') == 'press']
        self.assertEqual(len(forms), 1, page)
        form = forms[0]
        self.assertEqual(form.target, path)
        self.assertEqual(form.fields['paper_id'], paper)
        self.assertEqual(form.fields['plate_id'], plate)
        self.assertEqual(form.fields['sequence'], str(sequence))
        return form

    def post_form(self, form):
        return self.request(form.target, form.fields, form=True)

    def press(self, paper, sequence, plate):
        form = self.open_form(paper, sequence, plate)
        code, body = self.post_form(form)
        self.assertEqual(code, 200, body)
        code, lookup = self.lookup(paper, form.fields['operation_id'])
        self.assertEqual((code, lookup['status']), (200, 'committed'))
        return form, lookup['receipt']

    def lookup(self, paper, operation):
        return self.request(f'/api/papers/{quote(paper, safe="")}/operations/{quote(operation, safe="")}')

    def imprints(self, paper):
        code, body = self.request(f'/api/papers/{quote(paper, safe="")}/imprints')
        self.assertEqual(code, 200, body)
        return body['imprints']

    def retire(self, plate):
        code, body = self.request(f'/api/plates/{quote(plate, safe="")}/retire', {})
        self.assertEqual(code, 200, body)
        self.assertFalse(body['available'])

    def substitute(self, paper, plate):
        code, body = self.request(f'/api/papers/{quote(paper, safe="")}/substitutes', {'plate_id': plate})
        self.assertEqual(code, 201, body)
        self.assertEqual(body['plate_id'], plate)

    def submit_intent(self, paper, operation, sequence, plate):
        return self.request('/api/imprints', {'paper_id': paper, 'operation_id': operation,
                                             'sequence': sequence, 'plate_id': plate})
