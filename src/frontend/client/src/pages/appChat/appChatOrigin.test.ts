import { copyAppChatReturnTo, normalizeAppChatReturn, readAppChatReturnTo, writeAppChatReturnTo } from './appChatOrigin';

beforeEach(() => sessionStorage.clear());

it.each(['/square?type=apps', '/workspace/square?type=apps'])('accepts the apps square at %s', path => {
  expect(normalizeAppChatReturn(path)).toBe('/square?type=apps');
});

it.each(['/square?type=skills', '/square?type=apps&next=https://example.com', 'https://example.com/square?type=apps', '//example.com/square?type=apps'])('keeps unsupported return targets outside the allowlist: %s', path => {
  expect(normalizeAppChatReturn(path)).toBeNull();
});

it('preserves a return target when copying between app conversations', () => {
  writeAppChatReturnTo('original', '/square?type=apps');
  copyAppChatReturnTo('original', 'next');
  expect(readAppChatReturnTo('next')).toBe('/square?type=apps');
});

it.each(['/apps', '/apps/explore', '/c/new'] as const)('writes and reads the existing %s return contract', path => {
  writeAppChatReturnTo('conversation', path);
  expect(readAppChatReturnTo('conversation')).toBe(path);
});
