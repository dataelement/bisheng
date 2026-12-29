const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const html = fs.readFileSync(path.resolve(__dirname, '../../src/frontend/platform/public/mcp-authorized.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
function page(callback, attemptQuery = "", failure = "") {
  const fields = Object.fromEntries(['t','m','fb','a','ok','next','open-hint','diagnostic','attempt-id'].map(id => [id, { style: { display: id === 'fb' ? 'none' : '' } }]));
  const navigations = [], timers = new Map(), frames = [], posts = [];
  const context = vm.createContext({
    URL, URLSearchParams,
    fetch: (url, options) => { posts.push({url, options}); if(failure === "throw") throw new Error("synthetic"); return failure === "reject" ? Promise.reject(new Error("synthetic")) : new Promise(() => {}); },
    location: { search: '?callback=' + encodeURIComponent(callback) + attemptQuery, set href(value) { navigations.push(value); } },
    document: { getElementById: id => fields[id], createElement: tag => { frames.push(tag); return { style: {} }; },
      body: { appendChild() {} } },
    setTimeout: fn => { const id = timers.size + 1; timers.set(id, fn); return id; },
    clearTimeout: id => timers.delete(id),
  });
  vm.runInContext(script, context);
  return { fields, navigations, timers, frames, posts,
    flush() { const pending = [...timers.values()]; timers.clear(); pending.forEach(fn => fn()); } };
}
let count = 0;
for (const callback of ['http://127.0.0.1:50241/cb?code=synthetic&state=s%2B1',
  'http://localhost:50241/cb?code=synthetic', 'http://[::1]:50241/cb?code=synthetic',
  'qwenwork-cn://mcp-oauth?code=synthetic&state=s%2B1']) {
  const p = page(callback);
  assert.equal(p.fields.fb.style.display, 'block', 'Manual link must be visible immediately');
  assert.equal(p.fields.a.href, callback);
  assert.equal(p.fields.a.textContent, '返回应用', 'The return action is client-neutral');
  assert.equal(p.fields.t.textContent, '授权已完成');
  assert.equal(p.fields.m.textContent, '请返回发起授权的应用，确认连接状态。');
  assert.deepEqual(p.frames, []);
  assert.equal(p.navigations.length, 0);
  p.flush(); p.flush();
  assert.deepEqual(p.navigations, [callback]);
  count++;
  const manual = page(callback);
  assert.notEqual(manual.fields.a.onclick(), false);
  manual.flush();
  assert.equal(manual.navigations.length, 0);
  count++;
}
for (const callback of ['', 'https://evil.example/cb', 'http://localhost.evil.example/cb',
  'http://user:pass@127.0.0.1/cb', 'other-app://mcp-oauth', 'qwenwork-cn://mcp-oauth/extra',
  'qwenwork-cn://mcp-oauth:123', 'qwenwork-cn://mcp-oauth#fragment', 'javascript:alert(1)']) {
  const p = page(callback);
  assert.equal(p.timers.size, 0);
  assert.notEqual(p.fields.fb.style.display, 'block');
  assert.equal(p.fields.a.href, undefined);
  count++;
}
console.log(`PASS ${count} static success page cases`);
assert.match(html, /#169c47/i, 'The approved Zhiyuan green theme is present');
assert.match(html, /mcp-success-card/, 'Use the 3.2 success-card layout');
const visibleCopy = html.split('<script>')[0].replace(/<style>[\s\S]*?<\/style>/g, '').replace(/<[^>]+>/g, '');
assert.doesNotMatch(visibleCopy, /千问|Qwen|WorkBuddy/i, 'No client-specific success-page copy');

const attempt = '0123456789abcdef0123456789abcdef';
for (const failure of ['', 'throw', 'reject']) {
  const cb = 'http://localhost:50241/cb?code=synthetic&state=s%2B1';
  const p = page(cb, '&attempt_id=' + attempt, failure);
  assert.equal(p.fields['attempt-id'].textContent, attempt);
  p.flush(); p.fields.a.onclick(); p.fields.a.onclick(); p.flush();
  assert.deepEqual(p.navigations, [cb]);
  assert.deepEqual(p.posts.map(x => JSON.parse(x.options.body)), ['page_ready','auto_navigation_attempted','manual_return_clicked'].map(event => ({attempt_id:attempt,event,source:'static_page'})));
  for(const post of p.posts) {
    assert.equal(post.url, '/mcp-connection-events');
    assert.equal(post.options.credentials, 'omit'); assert.equal(post.options.keepalive, true);
    assert.equal(post.options.referrerPolicy, 'no-referrer'); assert.equal(post.options.redirect, 'error');
    assert.equal(post.options.mode, 'cors'); assert.equal(post.options.method, 'POST');
    assert.equal(post.options.headers['Content-Type'], 'text/plain');
  }
}
for (const query of ['', '&attempt_id=' + 'A'.repeat(32), '&attempt_id=' + 'a'.repeat(31), '&attempt_id=' + 'a'.repeat(33), '&attempt_id=' + attempt + '%0A', '&attempt_id=' + attempt + '&attempt_id=' + attempt]) {
  const p=page('http://localhost:50241/cb?code=synthetic', query); p.flush();
  assert.equal(p.posts.length, 0); assert.equal(p.fields['attempt-id'].textContent, undefined);
}
const manualDiagnostic=page('http://localhost:50241/cb?code=synthetic', '&attempt_id='+attempt);
manualDiagnostic.fields.a.onclick(); manualDiagnostic.flush();
assert.equal(manualDiagnostic.navigations.length,0);
assert.deepEqual(manualDiagnostic.posts.map(p=>JSON.parse(p.options.body).event), ['page_ready','manual_return_clicked']);
console.log('PASS 10 static telemetry scenarios');
