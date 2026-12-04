import argparse
import json
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import quote, urlencode

from check_project import main as run_original_checks
from desk.server import WorkbenchServer, initialize_store, load_example_shift, serve
from tests.http_fixture import WorkMarkup


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


class Desk:
    def __init__(self, database):
        self.database = database
        self.server = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.close()

    def start(self):
        initialize_store(self.database)
        self.server = WorkbenchServer(HOST, 0, self.database)
        self.worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        self.worker.start()

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.worker.join()
            self.server.server_close()
            self.server = None

    def restart(self):
        self.close()
        self.start()

    def request(self, path, payload=None, *, form=False, discard=False):
        headers = {}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
            body = (urlencode(payload) if form else json.dumps(payload)).encode("utf-8")
        method = "GET" if body is None else "POST"
        with closing(HTTPConnection(HOST, self.server.server_port, timeout=10)) as client:
            client.request(method, path, body=body, headers=headers)
            with client.getresponse() as response:
                raw = response.read()
                if discard:
                    return None
                kind = response.headers.get_content_type()
                return response.status, json.loads(raw) if kind == "application/json" else raw.decode("utf-8")

    def expect(self, status, path, payload=None, *, form=False):
        actual, result = self.request(path, payload, form=form)
        if actual != status:
            raise AssertionError(f"{path}: expected HTTP {status}, got {actual}: {result}")
        return result


def read_examples():
    return json.loads((ROOT / "examples" / "reprint_groups.json").read_text(encoding="utf-8"))


def paper_path(paper):
    return "/papers/" + quote(paper, safe="")


def prepare(inside, case):
    examples = read_examples()
    candidates = examples["cases"][case]
    for plate in examples["plates"]:
        inside.expect(201, "/api/plates", plate)
    pair = {"first_plate": "P", "second_plate": "S"}
    approved = inside.expect(201, "/api/pairs", pair)
    for paper, color_plates in candidates.items():
        inside.expect(201, "/api/jobs", {**pair, "paper_id": paper, "approval_id": approved["approval_id"]})
        path = paper_path(paper)
        first_link = WorkMarkup(inside.expect(200, path)).choices[(1, "P")]
        page = WorkMarkup(inside.expect(200, first_link))
        first = next(form for form in page.forms if form.fields.get("action") == "press")
        inside.request(first.target, first.fields, form=True, discard=True)
        for plate in color_plates:
            inside.expect(201, "/api" + path + "/substitutes", {"plate_id": plate})
    inside.expect(200, "/api/plates/S/retire", {})
    return {"operation_id": "open-" + case, "paper_ids": list(candidates),
            "outside_paper_id": "A-01", "screens": examples["screens"]}


@contextmanager
def exercise(case):
    with TemporaryDirectory(prefix="reprint-desks-") as directory:
        root = Path(directory)
        with Desk(root / "inside.sqlite3") as inside, Desk(root / "outside.sqlite3") as outside:
            yield inside, outside, prepare(inside, case)


def fixture_smoke():
    for case, candidates in read_examples()["cases"].items():
        with exercise(case) as (inside, outside, opening):
            inside.restart()
            outside.restart()
            outside.expect(404, "/api/plates/P")
            outside.expect(404, "/api/papers/A-01/imprints")
            observed = {}
            for paper in opening["paper_ids"]:
                path = paper_path(paper)
                facts = inside.expect(200, "/api" + path + "/imprints")["imprints"]
                if len(facts) != 1 or (facts[0]["sequence"], facts[0]["plate_id"]) != (1, "P"):
                    raise AssertionError((paper, facts))
                original = facts[0]
                lookup = inside.expect(200, "/api" + path + "/operations/" + original["operation_id"])
                if lookup["status"] != "committed" or lookup["receipt"] != original:
                    raise AssertionError(lookup)
                choices = WorkMarkup(inside.expect(200, path)).choices
                if set(choices) != {(2, plate) for plate in candidates[paper]}:
                    raise AssertionError((paper, choices))
                observed[paper] = {"first_receipt": original["receipt_id"],
                                   "ordinary_color_choices": sorted(plate for _, plate in choices)}
            print(json.dumps({"case": case, "inside": observed, "outside": "empty"}, ensure_ascii=False))


def _first_operation(desk, paper):
    facts = desk.expect(200, f'/api/papers/{paper}/imprints')['imprints']
    return facts[0]['operation_id']


def reprint_demo():
    """在内台与外桌两个临时库上演示一次完整补印交接与验收取件。"""
    with exercise('contested') as (inside, outside, opening):
        opened = inside.expect(201, '/api/reprints', opening)
        group = opened['group_id']
        grant = opened['grant']
        print('开组', json.dumps({'group_id': group, 'rule': opened['rule'],
                                  'grant_screens': [s['screen_id'] for s in grant['screens']]},
                                 ensure_ascii=False))
        loaded = outside.expect(201, '/api/reprints/load',
                                {'operation_id': 'demo-load', 'grant': grant})
        print('外桌装单', sorted(loaded['available_screen_ids']))
        # 外桌发出实压后丢弃响应，重开后按原号查回。
        outside.request(f'/api/reprints/{group}/press',
                        {'operation_id': 'demo-outside-press', 'paper_id': 'A-01',
                         'screen_id': 't-1'}, discard=True)
        outside.restart()
        lookup = outside.expect(200, f'/api/reprints/{group}/operations/demo-outside-press')
        receipt = lookup['response']
        print('外桌断联查回原执', receipt['receipt_id'], receipt['screen_id'])
        confirmed = inside.expect(
            200, f'/api/reprints/{group}/receive',
            {'operation_id': 'demo-receive', 'receipt': receipt})
        print('内台核回原执', confirmed['receipt_id'], '保留外桌操作号', confirmed['operation_id'])
        inside.expect(200, f'/api/reprints/{group}/return',
                      {'operation_id': 'demo-return', 'screen_ids': ['v-1']})
        inside.expect(200, f'/api/reprints/{group}/press',
                      {'operation_id': 'demo-inside-w', 'paper_id': 'A-02', 'screen_id': 'w-1'})
        inside.expect(200, f'/api/reprints/{group}/press',
                      {'operation_id': 'demo-inside-v', 'paper_id': 'A-03', 'screen_id': 'v-1'})
        inside.restart()
        archived = []
        for paper in ('A-01', 'A-02', 'A-03'):
            sealed = inside.expect(201, f'/api/papers/{paper}/inspect', {})
            fixed = inside.expect(200, '/api/acceptances/' + sealed['acceptance_id'])
            archived.append([paper, [[item['sequence'], item['plate_id'],
                                      item.get('screen_id'), item['operation_id']]
                                     for item in fixed['lineage']]])
        scenario = {
            'case_id': 'V5.reprint_handover',
            'input': opening,
            'expected': [
                ['A-01', [[1, 'P', None, _first_operation(inside, 'A-01')],
                          [2, 'T', 't-1', 'demo-outside-press']]],
                ['A-02', [[1, 'P', None, _first_operation(inside, 'A-02')],
                          [2, 'W', 'w-1', 'demo-inside-w']]],
                ['A-03', [[1, 'P', None, _first_operation(inside, 'A-03')],
                          [2, 'V', 'v-1', 'demo-inside-v']]],
            ],
            'actual': archived,
            'code_paths': ['reprint/groups.py', 'reprint/outside.py', 'inspection/seal.py'],
            'oracle': '外桌实压 t-1，核回后点收余版 v-1，内台再以 w-1、v-1 补齐乙、丙两纸。',
        }
        print('POINTWISE_SCENARIO ' + json.dumps(scenario, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description="补印样例与工作台")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify")
    commands.add_parser("reprint-demo")
    web = commands.add_parser("serve")
    web.add_argument("--host", default=HOST, choices=[HOST])
    web.add_argument("--port", type=int, default=8000)
    web.add_argument("--db", default="workbench.sqlite3")
    args = parser.parse_args(argv)
    if args.command == "serve":
        initialize_store(args.db)
        load_example_shift(args.db)
        serve(args.db, args.host, args.port)
        return 0
    result = run_original_checks()
    if result:
        return result
    if args.command == "reprint-demo":
        reprint_demo()
        return 0
    fixture_smoke()
    reprint_demo()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
