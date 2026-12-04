import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import i18next from 'i18next';
import messages from '../../public/locales/en-US/api_errors.json';
import { f118 } from '../../public/locales/en-US/knowledge.json';
import request, { showApiError } from './request';
import { ApiError } from '@bisheng/api-client';
const notices = vi.hoisted(() => vi.fn());
vi.mock('@bisheng/ui', () => ({ notification: { open: notices } }));
const adapter = request.defaults.adapter;
beforeAll(async () => { await i18next.init({ lng: 'en', resources: { en: { api_errors: messages, translation: { prompt: 'Notice' } } } }); });
afterEach(() => { notices.mockClear(); request.defaults.adapter = adapter; vi.restoreAllMocks(); });
it.each([new Error('SQL secret'), 'stack at /private', { message: 'secret' }, [{ msg: 'secret' }], { status_code: 49999, status_message: 'secret' }])('never displays arbitrary evidence: %p', cause => {
 const error = showApiError(cause);
 expect(error.message).toBe(messages.fallback);
 expect(error.cause).toBe(cause);
 expect(notices).toHaveBeenCalledWith(expect.objectContaining({ description: messages.fallback }));
});
it('handles cyclic evidence without serialization and retains canonical identity', () => {
 const cause: { self?: unknown } = {}; cause.self = cause;
 const error = new ApiError(cause, { message: 'private stack' });
 expect(showApiError(error)).toBe(error);
 expect(error.cause).toBe(cause);
 expect(error.message).toBe(messages.fallback);
 showApiError(error); expect(notices).toHaveBeenCalledTimes(1);
});
it('retains specific translated business context but excludes technical parameters', async () => {
 for (const [code, data] of [[10019, { exception: 'SECRET /stack' }], [19403, { used_gb: 2, quota_gb: 3 }]] as const) {
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: code, status_message: 'secret', data } });
 const error = await request.get('/test').catch(cause => cause);
 expect(error.message).not.toContain('SECRET');
 expect(error.message).not.toBe(messages.fallback);
 expect(error.data).toEqual(data);
 if (code === 19403) expect(error.message).toContain('2/3');
 }
});
it('shows the offline embedding model and provider when a chunk cannot be saved', async () => {
 const data = { server_name: 'Embedding provider', model_name: 'example-embedding', exception: 'PRIVATE /stack' };
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10012, status_message: 'private diagnostic', data } });
 const error = await request.put('/api/v1/knowledge/chunk', {}).catch(cause => cause);
 expect(error).toMatchObject({ status_code: 10012, data });
 expect(error.message).toContain('Embedding provider');
 expect(error.message).toContain('example-embedding');
 expect(error.message.toLowerCase()).toContain('offline');
 expect(error.message).not.toBe(messages['500']);
 expect(error.message).not.toMatch(/PRIVATE|private diagnostic|\/stack/);
 showApiError(error);
 expect(notices).toHaveBeenCalledTimes(1);
 expect(notices).toHaveBeenCalledWith(expect.objectContaining({ description: error.message }));
});
it.each([['ERR_NETWORK', 'network_error'], ['ECONNABORTED', 'request_timeout']] as const)('localizes %s and keeps canceled failures quiet', (code, key) => {
 expect(showApiError({ code }).message).toBe((messages as Record<string, string>)[key]);
 notices.mockClear(); showApiError({ code: 'ERR_CANCELED' }); expect(notices).not.toHaveBeenCalled();
});
it('does not treat backend parameters as translation settings or inherit message aliases', () => {
 const error = showApiError({ status_code: 26130, data: { defaultValue: 'PRIVATE', lng: 'missing', ns: 'missing' } });
 expect(error.message).toBe(messages['26130']);
 expect(showApiError({ status_code: 49999, status_message: 'constructor' }).message).toBe(messages.fallback);
});
it('sanitizes an already canonical rejection even when automatic display is disabled', async () => {
 const error = new ApiError(new Error('PRIVATE'), { message: 'PRIVATE' });
 request.defaults.adapter = async config => { throw Object.assign(error, { config }); };
 expect(await request.get('/test', { showError: false }).catch(cause => cause)).toBe(error);
 expect(error.message).toBe(messages.fallback); expect(notices).not.toHaveBeenCalled();
});

it('shows the rate-limit copy when model discovery is throttled', async () => {
 i18next.addResource('en', 'model', 'discoveryError_rate_limit', 'The model service rate limit was reached. Retry later.');
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10812, status_message: 'secret', data: { reason: 'rate_limit', exception: 'SECRET' } } });
 const limited = await request.get('/api/v1/llm/models/discover').catch(cause => cause);
 expect(limited.message).toBe('The model service rate limit was reached. Retry later.');
 expect(limited.message).not.toContain('SECRET');
 expect(notices).toHaveBeenCalledWith(expect.objectContaining({ description: limited.message }));
 notices.mockClear();
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10812, status_message: 'secret', data: { reason: 'auth' } } });
 const other = await request.get('/api/v1/llm/models/discover').catch(cause => cause);
 expect(other.message).toBe(messages['10812']);
});

it('names the actual blocker behind a knowledge processing conflict', async () => {
 i18next.addResource('en', 'knowledge', 'f118.processing_conflict_file_parsing', 'This file is still being parsed. Wait until this parse finishes.');
 i18next.addResource('en', 'knowledge', 'f118.processing_conflict_file_state', 'The file state has changed. Refresh its status.');
 i18next.addResource('en', 'knowledge', 'f118.processing_conflict_file_busy', 'This file is still being processed.');
 i18next.addResource('en', 'knowledge', 'f118.processing_conflict_rebuild', 'The knowledge space is still being rebuilt.');
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10999, status_message: 'secret', data: { reason: 'file_parse_in_progress', exception: 'SECRET' } } });
 const parsing = await request.post('/api/v1/knowledge/7/processing-jobs/precheck', {}).catch(cause => cause);
 expect(parsing.status_code).toBe(10999);
 expect(parsing.message).toBe('This file is still being parsed. Wait until this parse finishes.');
 expect(parsing.message).not.toContain('SECRET');
 expect(notices).toHaveBeenCalledWith(expect.objectContaining({ description: parsing.message }));
 notices.mockClear();
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10999, status_message: 'secret', data: { reason: 'processing_file_state_not_ready', exception: 'SECRET' } } });
 const busy = await request.post('/api/v1/knowledge/7/processing-jobs/precheck', {}).catch(cause => cause);
 expect(busy.message).toBe('The file state has changed. Refresh its status.');
 notices.mockClear();
 // A scope-suffixed reason resolves through its base name.
 request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10999, status_message: 'secret', data: { reason: 'space_rebuilding:chunk_write' } } });
 const rebuilding = await request.get('/test').catch(cause => cause);
 expect(rebuilding.message).toBe('The knowledge space is still being rebuilt.');
 notices.mockClear();
 // Unmapped or missing reasons keep the generic copy.
 for (const data of [{ reason: 'processing_owner_missing' }, { reason: 'not_a_reason' }, {}]) {
  request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10999, status_message: 'secret', data } });
  const generic = await request.get('/test').catch(cause => cause);
  expect(generic.message).toBe(messages['10999']);
 }
 expect(notices).toHaveBeenCalled();
});

it('keeps a readable fallback before translations have initialized', () => {
 vi.spyOn(i18next, 'exists').mockReturnValue(false);
 vi.spyOn(i18next, 't').mockReturnValue(undefined as never);
 expect(showApiError(new Error('PRIVATE')).message).toBe('Request failed. Please try again.');
});

it.each([200, 422])('displays structured validation messages for HTTP %s without dumping rejected values', async status => {
 const msg = "String should match pattern '^[a-z][a-z0-9_]*$'";
 const envelope = { status_code: 422, status_message: [{ type: 'string_pattern_mismatch', loc: ['body', 'changes', 0, 'field_name'], msg, input: 'PRIVATE', ctx: { pattern: 'PRIVATE' } }] };
 request.defaults.adapter = async config => {
  const response = { config, status, statusText: 'Validation', headers: {}, data: envelope };
  if (status === 422) throw { response, config };
  return response;
 };
 const error = await request.post('/test', {}).catch(cause => cause);
 expect(error.message).toBe(msg);
 expect(error.status_message).toEqual(envelope.status_message);
 expect(notices).toHaveBeenCalledWith(expect.objectContaining({ description: msg }));
 expect(error.message).not.toContain('PRIVATE');
});

it('does not render malformed validation arrays or arbitrary server errors', () => {
 for (const [cause, expected] of [[{ status_code: 422, status_message: [{ msg: 'PRIVATE' }] }, messages.fallback], [{ status_code: 500, status_message: [{ type: 'exception', loc: [], msg: 'PRIVATE' }] }, messages['500']]] as const) {
  expect(showApiError(cause).message).toBe(expected);
 }
});


it.each([
 ['file_waiting', 'file_queue'], ['file_parse', 'file_parsing'],
 ['embedding_rebuild', 'rebuild'],
 ['space_copy', 'copy'], ['space_initialization', 'initializing'],
 ['metadata_schema_change', 'metadata'], ['move_index', 'move'],
 ['file_reprocess', 'reprocess'], ['file_resplit', 'resplit'],
])('prefers the observed %s operation over a broad state reason', (operation, variant) => {
 const message = `Registered action for ${variant}`;
 i18next.addResource('en', 'knowledge', `f118.processing_conflict_${variant}`, message);
 const error = showApiError({ status_code: 10999, data: { reason: 'processing_space_not_ready', blocking_operation: operation, exception: 'PRIVATE' } });
 expect(error.message).toBe(message);
 expect(error.message).not.toContain('PRIVATE');
});

it.each([
 ['source_file_move_input_required', f118.processing_conflict_source_file_input],
 ['source_space_move_input_required', f118.processing_conflict_source_input],
])('shows the localized source dependency for %s', (reason, expected) => {
 i18next.addResourceBundle('en', 'knowledge', { f118 });
 expect(showApiError({ status_code: 10999, data: { reason } }).message).toBe(expected);
});

it('requires safe registered operation keys', () => {
 for (const operation of ['constructor', '__proto__', 'PRIVATE', {}]) {
  expect(showApiError({status_code: 10999, data: {reason: 'unknown', blocking_operation: operation}}).message).toBe(messages['10999']);
 }
});
