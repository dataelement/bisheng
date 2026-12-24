import { getAppShareUrl, openExternalApp } from './appUtils';

jest.mock('~/utils/convos', () => ({ dateKeys: {} }));

const previousBase = __APP_ENV__.BASE_URL;
beforeAll(() => { Object.assign(__APP_ENV__, { BASE_URL: '/workspace' }); });
afterAll(() => { Object.assign(__APP_ENV__, { BASE_URL: previousBase }); });

it.each(['0', 'Reports-2026_12', 'a'.repeat(64)])('uses the proxy root for hosted slug %s', (slug) => {
  expect(getAppShareUrl('private-id', 35, slug)).toBe(`${window.location.origin}/apps/${slug}/`);
});

it.each([undefined, '', '-start', '_start', 'a/b', '..', 'x?preview=1', 'x#fragment', 'a%2Fb', 'app ', 'a'.repeat(65)])(
  'does not build a chat or proxy link for invalid hosted slug %j',
  (slug) => { expect(getAppShareUrl('private-id', '35', slug)).toBe(''); },
);

it.each([5, '10'])('preserves the chat share URL for type %s', (flowType) => {
  expect(getAppShareUrl('id1', flowType)).toBe(`${window.location.origin}/workspace/share/app_id1_${flowType}`);
});

it('keeps mobile entry in the current app and never creates a chat share URL', () => {
  const navigate = jest.fn();
  openExternalApp('site', true, navigate);
  expect(navigate).toHaveBeenCalledWith('/external-apps/site/open');
  expect(getAppShareUrl('site', 40)).toBe('');
});
