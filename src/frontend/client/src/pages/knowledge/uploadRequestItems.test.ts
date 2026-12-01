import { sha256HexOfBytes } from '~/utils/sha256';
import { declareItems, newBatchKey, relativePathOf } from './uploadRequestItems';

const fileOf = (name: string, body: string, relativePath?: string): File => {
  const file = new File([body], name, { type: 'text/plain' });
  if (relativePath) Object.defineProperty(file, 'webkitRelativePath', { value: relativePath });
  return file;
};

describe('upload request batch key', () => {
  test('is hex-only so it survives a query string or a log line', () => {
    for (let index = 0; index < 20; index += 1) {
      expect(newBatchKey()).toMatch(/^up-[0-9a-f]{32}$/);
    }
  });

  test('is unique per call', () => {
    const keys = new Set(Array.from({ length: 50 }, () => newBatchKey()));
    expect(keys.size).toBe(50);
  });
});

describe('relative path', () => {
  test('uses the folder picker path when present', () => {
    expect(relativePathOf(fileOf('a.md', 'a', 'demo/sub/a.md'))).toBe('demo/sub/a.md');
  });

  test('falls back to the bare name for a flat selection', () => {
    expect(relativePathOf(fileOf('a.md', 'a'))).toBe('a.md');
  });

  test('strips traversal and duplicate separators', () => {
    expect(relativePathOf(fileOf('a.md', 'a', 'demo//./../x/a.md'))).toBe('demo/x/a.md');
    expect(relativePathOf(fileOf('a.md', 'a', '..\\..\\a.md'))).toBe('a.md');
  });
});

describe('declared items', () => {
  test('carries index, size, digest and drop-point path', async () => {
    const body = 'hello';
    const items = await declareItems([
      { file: fileOf('a.md', body), relativePath: 'a.md' },
      { file: fileOf('b.md', body, 'demo/b.md'), relativePath: 'demo/b.md' },
    ]);

    expect(items.map((item) => item.index)).toEqual([0, 1]);
    expect(items.map((item) => item.name)).toEqual(['a.md', 'b.md']);
    expect(items.map((item) => item.size)).toEqual([body.length, body.length]);
    expect(items[1].relative_path).toBe('demo/b.md');
    const expected = sha256HexOfBytes(new TextEncoder().encode(body));
    expect(items.every((item) => item.sha256 === expected)).toBe(true);
  });
});
