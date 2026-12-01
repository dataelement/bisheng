"""Project-only read-only transport bridge; no BISHENG imports or remote writes."""
from __future__ import annotations
import argparse
import hmac
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
SERVICES = HERE.parents[2] / 'services'
sys.path.insert(0, str(SERVICES / 'transport-history'))
import contract

spec = importlib.util.spec_from_file_location('transport_bridge_history', SERVICES / 'transport-history/server.py')
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)
MAX_BODY = 65536
GUARD = '.bridge-scope.json'


def ended(outcome, answer, **extra):
    return {'protocol': 'transport-readonly-bridge-v1', 'status': 'final', 'outcome': outcome,
            'terminal': True, 'next_action': 'none', 'answer': answer, **extra}


def read_token(path):
    path = Path(path)
    mode = path.lstat()
    if not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) & 0o077:
        raise ValueError('Token file must be a regular private 0400/0600 file')
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(descriptor, 'r') as stream:
        value = stream.read(258).strip()
    if not re.fullmatch(r'[A-Za-z0-9._~-]{24,256}', value):
        raise ValueError('Invalid token file')
    return value


def normalize_inquiry(request):
    if request.get('action') != 'inquiry':
        return request
    if 'query' in request and 'target' in request:
        raise ValueError('Conflicting inquiry representations')
    target = request.get('target', request.get('query'))
    if not isinstance(target, dict):
        return request
    target = dict(target)
    if 'cargo' in target:
        cargo = target.pop('cargo')
        cargo_fields = {'model', 'gross_weight_kg', 'package_dimensions_cm'}
        if not isinstance(cargo, dict) or cargo.keys() - cargo_fields or cargo.keys() & target.keys():
            raise ValueError('Conflicting or unknown cargo fields')
        target.update(cargo)
    if 'package_dimensions_cm' in target:
        dimensions = target.pop('package_dimensions_cm')
        axes = {'length', 'width', 'height'}
        if not isinstance(dimensions, dict) or dimensions.keys() != axes or {'length_cm', 'width_cm', 'height_cm', 'packaging'} & target.keys():
            raise ValueError('Expected three unambiguous dimensions in centimeters')
        target.update({axis + '_cm': dimensions[axis] for axis in axes})
    if 'special' in target:
        special = target.pop('special')
        if {'dangerous_goods', 'cargo_type'} & target.keys() or special not in ([], ['dangerous_goods']):
            raise ValueError('Ambiguous dangerous-goods criteria')
        if special:
            target['dangerous_goods'] = '危化品'
    if 'transport_mode' in target:
        if 'mode' in target:
            raise ValueError('Conflicting transport modes')
        target['mode'] = target.pop('transport_mode')
    if 'weight_unit' in target:
        unit = target.pop('weight_unit')
        weight = target.get('gross_weight')
        if 'gross_weight_kg' in target or type(weight) not in (int, float) or not isinstance(unit, str):
            raise ValueError('Expected an unambiguous gross weight and unit')
        target['gross_weight'] = {'value': weight, 'unit': unit}
    if 'dimensions' in target:
        dimensions = target.pop('dimensions')
        if not isinstance(dimensions, dict) or dimensions.keys() != {'length', 'width', 'height', 'unit'} or {'length_cm', 'width_cm', 'height_cm', 'packaging'} & target.keys():
            raise ValueError('Expected three unambiguous packaging dimensions and a unit')
        target['packaging'] = dimensions
    if 'cargo_type' in target:
        cargo_type = target.pop('cargo_type')
        if 'dangerous_goods' in target or cargo_type not in ('dangerous_goods', 'non_dangerous_goods'):
            raise ValueError('Ambiguous cargo type')
        target['dangerous_goods'] = '危化品' if cargo_type == 'dangerous_goods' else '非危化品'
    return {**{key: value for key, value in request.items() if key != 'query'}, 'target': target}


class Application:
    def __init__(self, snapshot, state, token_file):
        self.token = read_token(token_file)
        original = Path(state)
        if original.is_symlink():
            raise ValueError('State root cannot be a symlink')
        original.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = original.resolve()
        self.root.chmod(0o700)
        self.internal_token = secrets.token_urlsafe(32)
        self.upstream = history.make_server(snapshot, self.internal_token, bind='127.0.0.1')
        self.snapshot = self.upstream.app.snapshot
        self.snapshot_id = self.upstream.app.snapshot_id
        self.origin = 'http://127.0.0.1:' + str(self.upstream.server_port)
        self.thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.thread.start()
        self.capacity = threading.BoundedSemaphore(4)
        self.lock = threading.Lock()
        self.context_locks = {}

    def close(self):
        self.upstream.shutdown()
        self.upstream.server_close()
        self.thread.join(3)

    def guard(self, root):
        path = root / GUARD
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            raise ValueError('Invalid context state')
        value = contract.loads(path.read_bytes())
        if (set(value) != {'version', 'mode', 'query', 'snapshot_id'} or value['version'] != 1
                or value['snapshot_id'] != self.snapshot_id or value['mode'] not in ('pending', 'confirmed', 'direct', 'failed')):
            raise ValueError('Invalid context state')
        contract.active_query(value['query'], allow_empty=True)
        return value

    def save(self, root, mode, query):
        path = root / GUARD
        if path.is_symlink():
            raise ValueError('Invalid context state')
        raw = contract.encode({'version': 1, 'mode': mode, 'query': query, 'snapshot_id': self.snapshot_id})
        with tempfile.NamedTemporaryFile(dir=root, prefix='.scope-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            temporary.chmod(0o600)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def candidates(self, query, context, outcome='master_candidates'):
        records = contract.select(self.snapshot['details'], self.snapshot['bills'], query)
        houses = list(dict.fromkeys(row['house_no'] for row in records if row['house_no']))
        if not records:
            outcome = 'master_not_found' if outcome == 'master_candidates' else outcome
        # This is a fresh whitelist, never a redacted native fee payload.
        label = '\n'.join('- ' + number for number in houses) or '暂无可核对的分单号。'
        answer = ('主单号：' + '、'.join(query.get('master_numbers', [])) + '\n\n按主单定位的分单候选（分单尚未确认）：\n\n' + label
                  + '\n\n请提供要核对的分单号，再按主单与分单组合查询。当前不展示费用、费用单或F引用。')
        if outcome == 'pair_not_confirmed':
            answer = '未能在同一运输记录中核实全部主单与分单组合；本轮不返回费用。\n\n' + answer
        if outcome == 'needs_pair_confirmation':
            answer = '当前仅有未确认的主单候选，不能查看或筛选费用详情。请通过history补充分单号确认。\n\n' + answer
        if outcome == 'master_not_found':
            answer = '当前快照和条件下没有该主单的分单候选；不代表生产历史不存在。'
        return ended(outcome, answer, context_id=context, snapshot_id=self.snapshot_id,
                     association={'status': outcome, 'requires_confirmation': True},
                     master_numbers=query.get('master_numbers', []), candidate_house_numbers=houses,
                     unidentified_house_records=sum(not row['house_no'] for row in records))

    def worker(self, request, root):
        env = dict(os.environ)
        # Only a short-lived INTERNAL loopback credential is inherited by workers.
        env.update(TRANSPORT_API_ORIGIN=self.origin, TRANSPORT_MOCK_TOKEN=self.internal_token,
                   PYTHONDONTWRITEBYTECODE='1')
        done = subprocess.run([sys.executable, '-B', str(SERVICES / 'transport-native/service.py'), '--worker', str(root)],
                              input=contract.encode(request), capture_output=True, timeout=75, env=env)
        if done.returncode or len(done.stdout) > 1024 * 1024:
            raise ValueError('Execution failed')
        result = contract.loads(done.stdout)
        if result.get('terminal') is not True or result.get('next_action') != 'none' or not isinstance(result.get('answer'), str):
            raise ValueError('Execution protocol failed')
        return result

    def execute(self, payload):
        try:
            if not isinstance(payload, dict) or set(payload) - {'request_json', 'context_id'} or 'request_json' not in payload:
                raise ValueError('Invalid envelope')
            value = payload['request_json']
            request = contract.loads(value) if isinstance(value, str) else contract.loads(contract.encode(value))
            if not isinstance(request, dict):
                raise ValueError('Invalid request')
            request = normalize_inquiry(request)
            # Validate the exact existing public request schema without executing.
            sys.path.insert(0, str(SERVICES / 'transport-native/engine'))
            import tool_adapter
            if request.get('action') == 'confirm':
                if (set(request) - {'action', 'query', 'page_size'} or not isinstance(request.get('query'), dict)
                        or set(request['query']) - {'master_numbers', 'house_numbers'}
                        or not request['query'].get('house_numbers')):
                    raise ValueError('Confirmation requires house identity')
                tool_adapter.validate({'request': {**request, 'action': 'history'}})
            else:
                # The native worker supplies the actual current query_id for a detail continuation.
                validation = {**request, 'query_id': '0' * 12} if request.get('action') == 'detail' and 'query_id' not in request else request
                tool_adapter.validate({'request': validation})
            context = payload.get('context_id', '')
            if not isinstance(context, str):
                raise ValueError('Invalid context')
        except Exception:
            return ended('invalid_request', '运输请求格式或条件无效，本轮已结束。')
        if not self.capacity.acquire(blocking=False):
            return ended('busy', '运输查询服务暂忙，本轮已结束，请稍后重试。')
        held = None
        try:
            with self.lock:
                if context:
                    if not re.fullmatch('[a-f0-9]{48}', context):
                        return ended('invalid_context', '运输上下文无效，请重新查询。')
                    root = self.root / context
                    if root.is_symlink() or not root.is_dir() or time.time() - root.stat().st_mtime > 86400:
                        return ended('expired_context', '运输上下文不存在或已过期，请重新查询。')
                    guard = self.guard(root)
                else:
                    if request['action'] not in ('history', 'inquiry', 'explain_limits'):
                        return ended('needs_master_query' if request['action']=='confirm' else 'needs_query',
                                     '缺少有效查询上下文，请重新按主单查询候选；候选确认不能作为独立分单查询执行。')
                    if len(list(self.root.iterdir())) >= 256:
                        return ended('capacity', '运输上下文容量已满，请联系管理员处理后重试。')
                    context = secrets.token_hex(24)
                    root = self.root / context
                    root.mkdir(mode=0o700)
                    guard = {'mode': 'direct', 'query': {}}
                    self.save(root, 'direct', {})
                held = self.context_locks.setdefault(context, threading.Lock())
                if not held.acquire(blocking=False):
                    held = None
                    return ended('busy', '当前运输查询正在处理中，本轮已结束，请稍后重试。')
            guard = self.guard(root)
            action = request['action']
            confirming = action == 'confirm'
            if action == 'confirm':
                stored = guard['query']
                if not stored.get('master_numbers') or guard['mode'] not in ('pending', 'confirmed'):
                    return ended('needs_master_query', '没有有效主单候选上下文，请重新按主单查询候选。')
                supplied = request['query'].get('master_numbers')
                if supplied and {contract.norm(n) for n in supplied} != {contract.norm(n) for n in stored['master_numbers']}:
                    base = {key: value for key, value in stored.items() if key != 'house_numbers'}
                    self.save(root, 'pending', base)
                    return self.candidates(base, context, 'invalid_confirmation')
                request = {**request, 'action': 'history', 'query': {
                    **{key: value for key, value in stored.items() if key != 'house_numbers'},
                    'house_numbers': request['query']['house_numbers']}}
                action = 'history'
            if action == 'history':
                query = contract.active_query(request['query'])
                if guard['mode'] == 'pending' and not confirming:
                    if not query.get('master_numbers') or query.get('house_numbers'):
                        return self.candidates(guard['query'], context, 'needs_pair_confirmation')
                if query.get('master_numbers'):
                    base = {key: value for key, value in query.items() if key != 'house_numbers'}
                    self.save(root, 'pending', base)
                    if not query.get('house_numbers'):
                        return self.candidates(base, context)
                    records = contract.select(self.snapshot['details'], self.snapshot['bills'], query)
                    found = {contract.norm(row['house_no']) for row in records if row['house_no']}
                    expected = {contract.norm(number) for number in query['house_numbers']}
                    if not records or found != expected:
                        return self.candidates(base, context, 'pair_not_confirmed')
                    result = self.worker(request, root)
                    association = result.get('association') or {}
                    if association.get('status') != 'pair_matched':
                        return ended('execution_error', '运输组合核验未能完成；本轮不返回费用。', context_id=context)
                    self.save(root, 'confirmed', query)
                else:
                    self.save(root, 'failed', query)
                    result = self.worker(request, root)
                    if result.get('outcome') in ('ok', 'no_records'):
                        self.save(root, 'direct', query)
            elif guard['mode'] == 'pending':
                return self.candidates(guard['query'], context, 'needs_pair_confirmation')
            elif guard['mode'] == 'failed' and action not in ('inquiry', 'explain_limits'):
                return ended('needs_query', '上次查询未完成，不能复用旧费用引用，请重新查询。', context_id=context)
            else:
                if action == 'inquiry':
                    self.save(root, 'failed', {})
                result = self.worker(request, root)
                if action == 'inquiry' and result.get('outcome') in ('ok', 'recommended', 'no_records'):
                    self.save(root, 'direct', {})
            # A defense at the release boundary, including filter/show/reset/detail.
            association = result.get('association') or {}
            if association.get('status') in ('master_candidates', 'master_not_found', 'pair_not_confirmed', 'partial_pair_match'):
                query = {key: value for key, value in self.guard(root)['query'].items() if key != 'house_numbers'}
                self.save(root, 'pending', query)
                return self.candidates(query, context, 'needs_pair_confirmation')
            result['context_id'] = context
            if request['action'] != 'detail' and 'bills' in result:
                # Match the user-facing summary contract. The model only gets the
                # F reference and coverage counts until it explicitly opens F01.
                result['bills'] = [
                    {key: value for key, value in bill.items() if key != 'bill_no'}
                    for bill in result['bills']
                ]
            # Preserve the proven legacy F01 continuation links.
            answer, prefix = result['answer'], ''
            if answer.startswith('```business-process\n'):
                end = answer.find('\n```', len('```business-process\n'))
                if end >= 0:
                    prefix, answer = answer[:end + 4], answer[end + 4:]
            result['answer'] = prefix + re.sub(r'(?<![A-Za-z0-9])F\d{2,}(?![A-Za-z0-9])',
                lambda m: '[' + m[0] + '](#transport-context-' + context + '-' + m[0] + ')', answer)
            return result
        except subprocess.TimeoutExpired:
            return ended('timeout', '运输查询超时，本轮已结束；这不表示没有历史。')
        except Exception:
            return ended('execution_error', '运输查询未能完成，本轮已结束；这不表示没有历史。')
        finally:
            if held is not None:
                held.release()
            self.capacity.release()


class Handler(BaseHTTPRequestHandler):
    server_version = 'TransportReadonlyBridge/1.0'

    def log_message(self, *_):
        pass

    def reply(self, status, payload):
        raw = contract.encode(payload)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path == '/health':
            return self.reply(200 if self.server.app.thread.is_alive() else 503,
                              {'status': 'ok' if self.server.app.thread.is_alive() else 'unhealthy',
                               'service': 'transport-readonly-bridge'})
        if self.path == '/openapi.json':
            return self.reply(200, contract.loads((HERE / 'openapi.json').read_bytes()))
        return self.reply(404, ended('not_found', '接口不存在。'))

    def do_POST(self):
        self.connection.settimeout(5)
        if self.path != '/transport/execute':
            return self.reply(404, ended('not_found', '接口不存在。'))
        expected = ('Bearer ' + self.server.app.token).encode()
        if not hmac.compare_digest(self.headers.get('Authorization', '').encode(), expected):
            return self.reply(401, ended('unauthorized', '运输工具鉴权失败，本轮已结束。'))
        length = self.headers.get('Content-Length', '')
        if self.headers.get('Transfer-Encoding') or not length.isdigit() or not 0 < int(length) <= MAX_BODY:
            return self.reply(413, ended('invalid_request', '请求大小超限。'))
        if self.headers.get_content_type() != 'application/json':
            return self.reply(415, ended('invalid_request', '请求格式错误。'))
        try:
            payload = contract.loads(self.rfile.read(int(length)))
        except Exception:
            return self.reply(400, ended('invalid_request', '请求无法解析。'))
        return self.reply(200, self.server.app.execute(payload))

    def do_PUT(self):
        return self.reply(405, ended('method_not_allowed', '接口只提供只读运输查询。'))

    do_PATCH = do_DELETE = do_PUT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot', required=True)
    parser.add_argument('--state', required=True)
    parser.add_argument('--token-file', required=True)
    parser.add_argument('--bind', default='127.0.0.1', choices=['127.0.0.1', '0.0.0.0'])
    parser.add_argument('--port', type=int, default=8080)
    args = parser.parse_args()
    app = Application(args.snapshot, args.state, args.token_file)
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.daemon_threads = True
    server.app = app
    try:
        server.serve_forever()
    finally:
        server.server_close()
        app.close()


if __name__ == '__main__':
    main()
