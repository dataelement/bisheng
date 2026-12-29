/** @jest-environment-options {"url":"https://portal.test"} */
import { matchRoutes } from 'react-router-dom';

async function load(path: string, workspacePath?: string) {
  history.replaceState(null, '', path);
  Object.assign(window, { BishengNativeAuth: workspacePath ? { workspacePath } : undefined });
  jest.resetModules();
  return import('./nativeWorkspace');
}

afterEach(() => {
  history.replaceState(null, '', '/');
  Reflect.deleteProperty(window, 'BishengNativeAuth');
});

it('matches the first protected desktop route under its physical deployment path', async () => {
  const root = '/org/workspace/team/workspace';
  const { nativeWorkspacePath, nativePrefix, streamTarget } = await load(root + '/?embed=dsh&bsNativeCookie=1', root);
  const paths = [{ path: '/', children: [{ index: true as const }, { path: 'c/:id' }] }];
  expect(matchRoutes(paths, location, nativeWorkspacePath)).toHaveLength(2);
  expect(matchRoutes(paths, root + '/c/new', nativeWorkspacePath)).toHaveLength(2);
  expect(nativePrefix).toBe('/org/workspace/team');
  expect(streamTarget('/workspace/api/v1/stream?next=1')).toMatchObject({
    path: '/api/v1/stream', url: location.origin + root + '/api/v1/stream?next=1',
  });
});

it('retains mobile root routing without a preload', async () => {
  const { nativeWorkspacePath, nativePrefix } = await load('/workspace/c/new?embed=mobile-app&bsNativeCookie=1');
  expect(nativeWorkspacePath).toBe('/workspace');
  expect(nativePrefix).toBe('');
});

it.each([
  ['/team/workspace/c/new', '/team/workspace'],
  ['/team/workspace/c/new?bsNativeCookie=1', '/other/workspace'],
  ['/team/workspace/c/new?bsNativeCookie=1', '//other.test/workspace'],
  ['/team/workspace-archive/c/new?bsNativeCookie=1', '/team/workspace'],
])('ignores a path without a marked matching document %s', async (path, workspace) => {
  const { nativeWorkspacePath, nativePrefix } = await load(path, workspace);
  expect(nativeWorkspacePath).toBeUndefined();
  expect(nativePrefix).toBe('');
});

it('keeps third-party API clients independent when a logical path matches a platform route', async () => {
  const { prepareNativeUrl } = await load('/team/workspace/?bsNativeCookie=1', '/team/workspace');
  const config = { url: '/api/v1/user/info', baseURL: 'https://third-party.test/' };
  prepareNativeUrl(config);
  expect(config).toEqual({ url: '/api/v1/user/info', baseURL: 'https://third-party.test/' });
});
