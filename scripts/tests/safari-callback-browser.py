"""Local HTTPS/HTTP browser comparison. No real SSO, tokens or desktop app launch."""
import argparse
import html
import http.client
import importlib.util
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import socket
import site
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

# Python -I omits the script directory from sys.path. Load only our exact sibling
# helper, without adding cwd/user paths to module lookup.
_metadata_spec = importlib.util.spec_from_file_location(
    'connection_event_metadata', Path(__file__).resolve().with_name('connection_event_metadata.py'))
if _metadata_spec is None or _metadata_spec.loader is None:
    raise RuntimeError('Missing local metadata helper')
_metadata = importlib.util.module_from_spec(_metadata_spec)
_metadata_spec.loader.exec_module(_metadata)
metadata_checks, required_failures = _metadata.metadata_checks, _metadata.required_failures
review_gap_policy = _metadata.review_gap_policy
REVIEW_GAP_SCENARIOS = ('manual-repeat', 'collector-404', 'collector-429', 'collector-disconnect')

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:
    sys.path.append(site.getusersitepackages())
    from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument('--artifacts', type=Path, default=Path(__file__).resolve().parents[2] / '.scratch-backup/browser-investigation')
parser.add_argument('--gateway-fixtures', type=Path, help='Optional actual Java-generated completion HTML directory')
parser.add_argument('--telemetry-only', action='store_true', help='Run only collector origin controls and telemetry cases')
parser.add_argument('--review-gaps-only', action='store_true', help='Only local repeat-click and collector failure cases')
parser.add_argument('--static-page', type=Path, help='Optional versioned Nginx-compatible frontend success page')
args = parser.parse_args()
root = args.artifacts.resolve()
root.mkdir(parents=True, exist_ok=True)
openssl = shutil.which('openssl') or 'C:/Program Files/Git/usr/bin/openssl.exe'
subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(root / 'key.pem'),
                '-out', str(root / 'cert.pem'), '-days', '1', '-subj', '/CN=localhost', '-addext',
                'subjectAltName=DNS:localhost,IP:127.0.0.1'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
lock = threading.Lock()
traces = {}
telemetry = {}
attempt_runs = {}
collector_reply_attempts = {}
collector_replies_written = {}


def record(run, event, **data):
    if not run:
        return
    with lock:
        item = traces[run]
        item['events'].append({'ms': round((time.monotonic() - item['start']) * 1000, 1), 'event': event, **data})


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200, headers=None, content_type='text/html; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body.encode('utf-8') if isinstance(body, str) else body)

    def do_POST(self):
        if self.path != '/mcp-connection-events':
            return self.send('', 404)
        # Match the raw complete, single Origin; never accept opaque/null origins.
        expected_origin = f'https://localhost:{server.server_port}'
        if self.headers.get_all('Origin', []) != [expected_origin]:
            return self.send('', 403)
        size = int(self.headers.get('Content-Length', '0'))
        if not 0 < size <= 512:
            return self.send('', 400)
        data = json.loads(self.rfile.read(size))
        run = attempt_runs.get(data.get('attempt_id'))
        if (not run or set(data) != {'attempt_id', 'event', 'source'}
            or data['event'] not in ('page_ready', 'auto_navigation_attempted', 'manual_return_clicked')
            or data['source'] not in ('react_page', 'static_page')):
            return self.send('', 400)
        with lock:
            telemetry[run].append(dict(data=data, cookie_present=bool(self.headers.get('Cookie')),
                referrer_present=bool(self.headers.get('Referer')), content_type=self.headers.get('Content-Type'),
                origin=self.headers.get('Origin')))
        scenario = next((value for value in REVIEW_GAP_SCENARIOS if run.endswith('-' + value)), None)
        status = review_gap_policy(scenario)['collector_status'] if scenario else (503 if run.endswith('-unavailable') else 204)
        with lock:
            collector_reply_attempts.setdefault(run, []).append(status)
        if status == 0:
            # Interrupt only this owned synthetic collector connection after receipt.
            # Do not affect the page, callback listener, or any outside endpoint.
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        result = self.send('', status, {'Content-Length': '0'})
        self.wfile.flush()
        with lock:
            collector_replies_written.setdefault(run, []).append(status)
        return result

    def do_GET(self):
        url = urlsplit(self.path)
        q = {k: values[0] for k, values in parse_qs(url.query).items()}
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        run = q.get('run') or (cookie['test_run'].value if 'test_run' in cookie else '')
        if self.server.kind == 'callback':
            record(run, 'loopback_callback', destination=self.headers.get('Sec-Fetch-Dest'),
                   code=q.get('code'), state=q.get('state'))
            scenario = next((value for value in REVIEW_GAP_SCENARIOS if run.endswith('-' + value)), None)
            refusal_count = review_gap_policy(scenario)['manual_clicks'] if scenario else 1
            if '-telemetry-' in run and ('-manual' in run or scenario):
                callbacks = sum(e['event'] == 'loopback_callback' for e in traces[run]['events'])
                if callbacks <= refusal_count:
                    # Synthetic receiver refuses to replace the document; no real app is launched.
                    return self.send('', 204)
            return self.send('<h1>Local callback received</h1>')
        if url.path == '/start':
            return self.send('', 302, {'Location': '/sso/callback?' + urlencode(q),
                'Set-Cookie': f'test_run={run}; Path=/; Secure; SameSite=Lax'})
        if url.path == '/sso/callback':
            record(run, 'synthetic_sso_callback')
            return self.send('', 302, {'Location': '/authorize/complete?' + urlencode(q)})
        if url.path == '/authorize/complete':
            record(run, 'synthetic_gateway_authorized')
            callback = f'http://127.0.0.1:{listener.server_port}/callback?' + urlencode({
                'code': 'synthetic', 'state': 's+1', 'run': run})
            return self.send('', 302, {'Location': '/mcp-authorized?' + urlencode({**q, 'callback': callback})})
        if url.path == '/mcp-authorized':
            record(run, 'success_page_requested')
            config = json.dumps({'role': q['role'], 'mode': q['mode']})
            css = '<link rel="stylesheet" href="/fixed.css">' if q['revision'] == 'fixed' else ''
            return self.send(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{{margin:0}}</style>{css}<div id="root"></div>'
                f'<script>window.testConfig={config}</script><script src="/{q["revision"]}.js"></script>')
        if url.path == '/fixed.css':
            return self.send((root / 'fixed.css').read_bytes(), content_type='text/css')
        if url.path == '/gateway-wait-complete' and args.gateway_fixtures:
            return self.send((args.gateway_fixtures / 'builtin.html').read_bytes())
        if url.path == '/gateway-complete' and args.gateway_fixtures:
            record(run, 'gateway_builtin_page_requested')
            content = (args.gateway_fixtures / 'direct-loopback.html').read_text(encoding='utf-8')
            original = 'http://127.0.0.1:50241/callback?code=synthetic&state=s%2B1'
            target = f'http://127.0.0.1:{listener.server_port}/callback?code=synthetic&state=s%2B1&run={run}'
            # Only the synthetic callback address is changed to this test listener's ephemeral port.
            content = content.replace(html.escape(original, quote=True), html.escape(target, quote=True))
            content = content.replace(original, target)
            return self.send(content)
        if url.path == '/static-complete' and args.static_page:
            record(run, 'static_success_page_requested')
            return self.send(args.static_page.read_text(encoding='utf-8'))
        if url.path in ['/old.js', '/fixed.js']:
            return self.send((root / url.path[1:]).read_bytes(), content_type='text/javascript')
        if url.path == '/api/v1/user/info':
            record(run, 'user_info_requested')
            time.sleep(0.371)
            record(run, 'user_info_response', role=q['role'])
            return self.send(json.dumps({'user_id': 101, 'role': q['role'], 'has_admin_console': q['role'] == 'admin',
                'has_workbench': True}), content_type='application/json')
        if url.path.startswith('/workspace'):
            record(run, 'workspace_requested')
            return self.send('<h1>Workspace</h1>')
        return self.send('', 404)


listener = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
listener.kind = 'callback'
server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
server.kind = 'site'
tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
tls.load_cert_chain(root / 'cert.pem', root / 'key.pem')
server.socket = tls.wrap_socket(server.socket, server_side=True)
for service in [listener, server]:
    threading.Thread(target=service.serve_forever, daemon=True).start()

results = []
failures = []


def run_case(browser, name, revision, mode, role, manual=False):
    run = f'{name}-{revision}-{mode}-{role}' + ('-manual' if manual else '')
    traces[run] = {'start': time.monotonic(), 'events': []}
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()
    messages, errors = [], []
    page.on('console', lambda msg: messages.append(msg.text))
    page.on('pageerror', lambda error: errors.append(str(error)))
    url = f'https://localhost:{server.server_port}/start?' + urlencode({
        'run': run, 'revision': revision, 'mode': mode, 'role': role})
    try:
        page.goto(url, wait_until='load')
        if manual:
            if revision == 'old':
                page.wait_for_timeout(1200)
                assert not any(e['event'] == 'loopback_callback' for e in traces[run]['events'])
            page.get_by_role('link', name='返回应用').click(timeout=7000)
        if revision == 'fixed' or manual:
            page.wait_for_url('**/callback?**', timeout=10000)
        elif role == 'user':
            page.wait_for_url('**/workspace/', timeout=10000)
        page.wait_for_timeout(1200)
        events = traces[run]['events']
        callbacks = sum(e['event'] == 'loopback_callback' for e in events)
        workspace = sum(e['event'] == 'workspace_requested' for e in events)
        user_checks = sum(e['event'] == 'user_info_requested' for e in events)
        if revision == 'fixed':
            assert callbacks == 1, f'Expected exactly one callback, got {callbacks}'
            assert workspace == 0, 'Callback was stolen by workspace redirect'
            if mode == 'full':
                assert user_checks == 0, 'Standalone handoff mounted UserProvider'
        elif mode == 'mounted' and not manual:
            assert callbacks == (0 if name == 'webkit' else 1)
            assert workspace == (1 if role == 'user' else 0)
        elif mode == 'full' and not manual:
            assert callbacks == (0 if name == 'webkit' else 1)
            assert workspace == (1 if role == 'user' else 0)
        if manual:
            assert callbacks == 1
        assert not errors, errors
        status = 'PASS'
    except Exception as error:
        failures.append({'case': run, 'error': str(error)})
        status = 'FAIL'
        callbacks = sum(e['event'] == 'loopback_callback' for e in traces[run]['events'])
        workspace = sum(e['event'] == 'workspace_requested' for e in traces[run]['events'])
        user_checks = sum(e['event'] == 'user_info_requested' for e in traces[run]['events'])
    page.screenshot(path=str(root / (run + '.png')), full_page=True)
    results.append({'case': run, 'status': status, 'browser_version': browser.version,
        'callbacks': callbacks, 'workspace': workspace, 'user_checks': user_checks,
        'final_path': urlsplit(page.url).path, 'console': messages, 'page_errors': errors,
        'events': traces[run]['events']})
    print(run, status, 'callbacks=', callbacks, 'workspace=', workspace, flush=True)
    context.close()


def run_gateway_case(browser, name, javascript):
    run = f'{name}-gateway-builtin-' + ('automatic' if javascript else 'native-link-no-javascript')
    traces[run] = {'start': time.monotonic(), 'events': []}
    context = browser.new_context(ignore_https_errors=True, java_script_enabled=javascript)
    page = context.new_page()
    errors, messages = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: messages.append(message.text))
    try:
        page.goto(f'https://localhost:{server.server_port}/gateway-complete?run={run}', wait_until='load')
        if not javascript:
            link = page.locator('#mcp-return')
            assert link.count() == 1, 'A native return link must exist without JavaScript'
            link.click()
        page.wait_for_url('**/callback?**', timeout=10000)
        page.wait_for_timeout(400)
        callbacks = [event for event in traces[run]['events'] if event['event'] == 'loopback_callback']
        assert len(callbacks) == 1
        assert callbacks[0]['state'] == 's+1'
        assert callbacks[0]['code'] == 'synthetic'
        assert not any(event['event'] == 'workspace_requested' for event in traces[run]['events'])
        assert not errors, errors
        status = 'PASS'
    except Exception as error:
        status = 'FAIL'
        failures.append({'case': run, 'error': str(error)})
    results.append({'case': run, 'status': status, 'browser_version': browser.version,
        'events': traces[run]['events'], 'console': messages, 'page_errors': errors})
    page.screenshot(path=str(root / (run + '.png')), full_page=True)
    print(run, status, flush=True)
    context.close()


def run_static_case(browser, name):
    run = f'{name}-105-static-success'
    traces[run] = {'start': time.monotonic(), 'events': []}
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()
    errors, messages = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: messages.append(message.text))
    try:
        callback = f'http://127.0.0.1:{listener.server_port}/callback?' + urlencode({
            'code': 'synthetic', 'state': 's+1', 'run': run})
        page.goto(f'https://localhost:{server.server_port}/static-complete?' + urlencode({
            'callback': callback, 'run': run}), wait_until='load')
        page.wait_for_url('**/callback?**', timeout=10000)
        events = traces[run]['events']
        callbacks = [event for event in events if event['event'] == 'loopback_callback']
        assert len(callbacks) == 1
        assert callbacks[0]['code'] == 'synthetic' and callbacks[0]['state'] == 's+1'
        assert not any(event['event'] in ('workspace_requested', 'user_info_requested') for event in events)
        assert not errors, errors
        status = 'PASS'
    except Exception as error:
        status = 'FAIL'
        failures.append({'case': run, 'error': str(error)})
    results.append({'case': run, 'status': status, 'browser_version': browser.version,
        'events': traces[run]['events'], 'console': messages, 'page_errors': errors})
    print(run, status, flush=True)
    context.close()


def run_theme_case(browser, name, entry, viewport):
    """Visual assertions on real rendered pages; callback delivery is tested separately above."""
    run = f'{name}-theme-{entry}-{viewport[0]}'
    traces[run] = {'start': time.monotonic(), 'events': []}
    context = browser.new_context(ignore_https_errors=True,
        viewport={'width': viewport[1], 'height': viewport[2]})
    # Hold only the 300ms automatic handoff while inspecting the success UI.
    # Do not launch any real desktop application or change functional-flow tests.
    context.add_init_script("""const nativeTimeout = window.setTimeout.bind(window);
window.setTimeout=(fn,ms,...args)=>nativeTimeout(ms===300?()=>{}:fn,ms,...args);
window.open=()=>null;""")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    callback = f'http://127.0.0.1:{listener.server_port}/callback?code=synthetic&state=s%2B1&run={run}'
    base = f'https://localhost:{server.server_port}'
    try:
        if entry.startswith('react-'):
            url = base + '/mcp-authorized?' + urlencode({'run': run, 'revision': 'fixed',
                'mode': 'full', 'role': entry.removeprefix('react-'), 'callback': callback})
        elif entry == 'static':
            url = base + '/static-complete?' + urlencode({'run': run, 'callback': callback})
        else:
            url = base + ('/gateway-wait-complete' if entry == 'gateway-wait' else '/gateway-complete') + '?run=' + run
        page.goto(url, wait_until='load')
        if entry == 'gateway-wait':
            page.evaluate('(url)=>finish(url)', callback)
        page.get_by_role('heading', name='授权已完成', exact=True).wait_for()
        link = page.get_by_role('link', name='返回应用', exact=True)
        assert link.count() == 1, 'Expected exactly one accessible Return to app link'
        assert link.get_attribute('href') == callback, 'Callback changed while applying the theme'
        assert link.evaluate('(el)=>getComputedStyle(el).backgroundColor') == 'rgb(22, 156, 71)'
        card = page.locator('.mcp-success-card')
        assert card.count() == 1 and card.bounding_box()['width'] <= 576
        assert page.locator('body').evaluate('(el)=>el.scrollWidth<=innerWidth')
        copy = page.locator('body').inner_text()
        assert '请返回发起授权的应用，确认连接状态。' in copy
        assert '若浏览器询问是否打开应用，请选择“打开”。' in copy
        assert not any(client in copy.lower() for client in ['千问', 'qwen', 'workbuddy'])
        assert not errors, errors
        page.screenshot(path=str(root / (run + '.png')), full_page=True)
        status = 'PASS'
    except Exception as error:
        status = 'FAIL'
        failures.append({'case': run, 'error': str(error)})
    results.append({'case': run, 'status': status, 'browser_version': browser.version, 'page_errors': errors})
    print(run, status, flush=True)
    context.close()



def run_telemetry_case(browser, name, entry, scenario):
    run = f'{name}-telemetry-{entry}-{scenario}'
    traces[run] = {'start': time.monotonic(), 'events': []}
    telemetry[run] = []
    attempt = ('%032x' % (len(attempt_runs) + 1))
    attempt_runs[attempt] = run
    supplied = 'A' * 32 if scenario == 'invalid' else attempt
    context = browser.new_context(ignore_https_errors=True)
    base = f'https://localhost:{server.server_port}'
    context.add_cookies([dict(name='synthetic_session', value='must-not-be-sent', url=base)])
    # Observe the SAME native fetch promise, without changing its result, options,
    # timing policy or body. Only fixed status/boolean evidence leaves the page.
    context.add_init_script('''const originalFetch=window.fetch.bind(window);
window.fetch=(input,options)=>{const pending=originalFetch(input,options);
if(input==='/mcp-connection-events') pending.then(response=>console.debug('MCP_TEST_RECEIPT:'+JSON.stringify({status:response.status})),()=>console.debug('MCP_TEST_RECEIPT:'+JSON.stringify({network_failed:true})));
return pending;};''')
    page = context.new_page()
    errors, collector_http_statuses, collector_network_failures, collector_js_results = [], [], [], []
    def receipt_observation(message):
        if message.text.startswith('MCP_TEST_RECEIPT:'):
            value = json.loads(message.text.removeprefix('MCP_TEST_RECEIPT:'))
            if value == {'network_failed': True} or (set(value) == {'status'} and type(value['status']) is int and 100 <= value['status'] <= 599):
                collector_js_results.append(value)
    page.on('console', receipt_observation)
    page.on('response', lambda response: collector_http_statuses.append(response.status)
            if response.url == base + '/mcp-connection-events' else None)
    page.on('requestfailed', lambda request: collector_network_failures.append(True)
            if request.url == base + '/mcp-connection-events' else None)
    gap_policy = review_gap_policy(scenario) if scenario in REVIEW_GAP_SCENARIOS else None
    manual_clicks = gap_policy['manual_clicks'] if gap_policy else (1 if scenario == 'manual' else 0)
    page.on('pageerror', lambda error: errors.append(type(error).__name__))
    callback = f'http://127.0.0.1:{listener.server_port}/callback?code=synthetic&state=s%2B1&run={run}'
    endpoint = '/mcp-authorized' if entry == 'react' else '/static-complete'
    query = dict(run=run, revision='fixed', mode='full', role='user', callback=callback, attempt_id=supplied)
    stage, checks = 'page_load', {}
    try:
        page.goto(base + endpoint + '?' + urlencode(query), wait_until='load')
        if manual_clicks:
            page.wait_for_function('document.querySelector("a.mcp-success-return") !== null')
            # Wait for the real 300ms attempt to reach our synthetic 204 receiver.
            until = time.monotonic() + 8
            while not any(e['event'] == 'loopback_callback' for e in traces[run]['events']):
                assert time.monotonic() < until
                page.wait_for_timeout(30)
            link = page.get_by_role('link', name='返回应用', exact=True)
            assert link.get_attribute('href') == callback
            assert page.get_by_text(attempt, exact=True).count() == 1
            if gap_policy and gap_policy['collector_status'] in (404, 429):
                stage = 'collector_http_failure_observed'
                until = time.monotonic() + 5
                while (gap_policy['collector_status'] not in collector_replies_written.get(run, [])
                       or (gap_policy['collector_status'] not in collector_http_statuses and not collector_network_failures)) and time.monotonic() < until:
                    page.wait_for_timeout(30)
                assert gap_policy['collector_status'] in collector_replies_written.get(run, [])
                # A server-written failure AND browser-observed HTTP/network failure
                # are required. Promise/status receipt is a separate observation:
                # native keepalive telemetry may remain unobserved and must never
                # delay or disable the original manual link.
                assert gap_policy['collector_status'] in collector_http_statuses or collector_network_failures
            if gap_policy and gap_policy['collector_status'] == 0:
                stage = 'collector_disconnect_observed'
                until = time.monotonic() + 5
                while not collector_network_failures and time.monotonic() < until:
                    page.wait_for_timeout(30)
                assert collector_network_failures
            for index in range(manual_clicks):
                stage = 'native_manual_click_' + str(index + 1)
                assert link.get_attribute('href') == callback
                link.click()
                if index + 1 < manual_clicks:
                    until = time.monotonic() + 8
                    while sum(e['event'] == 'loopback_callback' for e in traces[run]['events']) < index + 2:
                        assert time.monotonic() < until
                        page.wait_for_timeout(30)
                    # The first user gesture also failed to hand off. The SAME native
                    # link remains actionable; the next click is not a timer replay.
                    assert '/callback?' not in page.url
                    assert link.is_visible()

        page.wait_for_url('**/callback?**', timeout=10000)
        expected_events = [] if scenario == 'invalid' else ['page_ready', 'auto_navigation_attempted'] + (['manual_return_clicked'] if manual_clicks else [])
        until = time.monotonic() + 5
        while len(telemetry[run]) < len(expected_events) and time.monotonic() < until:
            page.wait_for_timeout(30)
        rows = telemetry[run]
        stage = 'event_order_and_count'
        assert [r['data']['event'] for r in rows] == expected_events
        checks = metadata_checks(rows, base, attempt, 'react_page' if entry == 'react' else 'static_page')
        rejected_checks = required_failures(checks, name)
        if rejected_checks:
            stage = 'metadata_' + rejected_checks[0]
            raise AssertionError(stage)
        stage = 'page_errors'
        assert not errors
        stage = 'callback_unchanged'
        assert page.url == callback
        stage = 'no_automatic_or_event_retry'
        callback_count = sum(e['event'] == 'loopback_callback' for e in traces[run]['events'])
        assert callback_count == manual_clicks + 1
        if gap_policy:
            assert collector_reply_attempts.get(run) == [gap_policy['collector_status']] * len(expected_events)
        status = 'PASS'
    except Exception as error:
        status = 'FAIL'
        failures.append({'case': run, 'error_class': type(error).__name__, 'failure_check': stage})
    results.append(dict(case=run,status=status, events=telemetry[run], page_errors=errors, metadata_checks=checks,
                        failure_check=stage if status == 'FAIL' else None,
                        known_browser_difference='webkit_raw_cookie_despite_omit' if name == 'webkit' and any(r['cookie_present'] for r in telemetry[run]) else None,
                        gateway_cookie_stripping_verified=False,
                        manual_clicks=manual_clicks,
                        callback_attempts=sum(e['event'] == 'loopback_callback' for e in traces[run]['events']),
                        collector_http_statuses=collector_http_statuses,
                        collector_js_results=collector_js_results,
                        no_js_receipt_observed=not bool(collector_js_results),
                        collector_replies_written=collector_replies_written.get(run, []),
                        collector_network_failures=len(collector_network_failures),
                        collector_reply_attempts=collector_reply_attempts.get(run, []),
                        manual_receiver='synthetic HTTP 204 refusal; not OS protocol handling' if manual_clicks else None))
    print(run, status, flush=True)
    context.close()


def run_collector_origin_controls():
    for kind, origins in [('missing', []), ('null', ['null']), ('foreign', ['https://other.example.invalid']),
                          ('duplicate', [f'https://localhost:{server.server_port}'] * 2)]:
        conn = http.client.HTTPSConnection('localhost', server.server_port, context=ssl._create_unverified_context(), timeout=3)
        try:
            conn.putrequest('POST', '/mcp-connection-events')
            for origin in origins:
                conn.putheader('Origin', origin)
            conn.putheader('Content-Type', 'text/plain')
            conn.putheader('Content-Length', '2')
            conn.endheaders(b'{}')
            response = conn.getresponse()
            ok = response.status == 403
            response.read()
            results.append(dict(case='collector-origin-' + kind, status='PASS' if ok else 'FAIL'))
            if not ok:
                failures.append(dict(case='collector-origin-' + kind, error_class='UnexpectedStatus'))
        finally:
            conn.close()

try:
    run_collector_origin_controls()
    with sync_playwright() as p:
        for name in ['chrome', 'webkit']:
            browser = p.chromium.launch(channel='chrome', headless=True) if name == 'chrome' else p.webkit.launch(headless=True)
            try:
                if not (args.telemetry_only or args.review_gaps_only):
                    for role in ['user', 'admin']:
                        run_case(browser, name, 'old', 'mounted', role)
                        run_case(browser, name, 'old', 'full', role)
                        run_case(browser, name, 'fixed', 'full', role)
                    run_case(browser, name, 'fixed', 'full', 'user', manual=True)
                    if name == 'webkit':
                        run_case(browser, name, 'old', 'mounted', 'admin', manual=True)
                    if args.gateway_fixtures:
                        run_gateway_case(browser, name, javascript=True)
                        run_gateway_case(browser, name, javascript=False)
                    if args.static_page:
                        run_static_case(browser, name)
                for entry in (['react', 'static'] if args.static_page else ['react']):
                    for scenario in (REVIEW_GAP_SCENARIOS if args.review_gaps_only else ('auto', 'manual', 'unavailable', 'invalid') + REVIEW_GAP_SCENARIOS):
                        run_telemetry_case(browser, name, entry, scenario)
                if not (args.telemetry_only or args.review_gaps_only):
                    entries = ['react-user', 'react-admin']
                    if args.static_page:
                        entries.append('static')
                    if args.gateway_fixtures:
                        entries += ['gateway-direct', 'gateway-wait']
                    for viewport in [('desktop', 1280, 800), ('mobile', 390, 844)]:
                        for entry in entries:
                            run_theme_case(browser, name, entry, viewport)
            finally:
                browser.close()
finally:
    server.shutdown()
    listener.shutdown()
    report = {'limitations': ['Windows WebKit is not macOS Safari', 'Synthetic backend and loopback listener',
        'The mounted mode is a controlled timing replay; full mode uses the actual App and UserProvider',
        'App-scheme callbacks are not launched; no desktop app or production service was contacted'],
        'results': results, 'failures': failures}
    (root / 'browser-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
if failures:
    print(json.dumps(failures, ensure_ascii=False, indent=2))
    sys.exit(1)
