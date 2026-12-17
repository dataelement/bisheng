import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkSassUrl } from './previewUrl';

afterEach(() => vi.unstubAllGlobals());

describe.each(['', '/custom'])('preview routing with base %j', base => {
  it.each([
    'blob:http://192.168.106.116:3001/authorized-file',
    'blob:https://example.test/authorized-file',
    'data:text/plain,http://example.test/content',
    '/api/v1/assistant/runtime/files/file-1?source=https://example.test/content',
    '',
  ])('preserves local or opaque URL %s', url => {
    vi.stubGlobal('__APP_ENV__', { BASE_URL: base });
    expect(checkSassUrl(url)).toBe(url);
  });

  it.each(['http', 'https'])('keeps the existing %s object proxy route', protocol => {
    vi.stubGlobal('__APP_ENV__', { BASE_URL: base });
    expect(checkSassUrl(`${protocol}://storage.test:9000/bucket/report.txt?signature=abc#page`))
      .toBe(`${base}/bucket/report.txt?signature=abc#page`);
  });
});
