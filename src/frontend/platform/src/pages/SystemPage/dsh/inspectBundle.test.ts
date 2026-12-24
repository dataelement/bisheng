import { Uint8ArrayWriter, TextReader, ZipWriter } from '@zip.js/zip.js';
import { Blob as NativeBlob, File as NativeFile } from 'node:buffer';
import { expect, it, beforeAll, afterAll, vi } from 'vitest';
import { inspectBundle } from './inspectBundle';

beforeAll(() => {
  vi.stubGlobal('Blob', NativeBlob);
  vi.stubGlobal('File', NativeFile);
});
afterAll(() => vi.unstubAllGlobals());

async function pack(mac: boolean, incomplete = false) {
  const writer = new ZipWriter(new Uint8ArrayWriter(), { useWebWorkers: false, level: 0 });
  const identity = { edition: 'test', platform: mac ? 'macos' : 'windows', arch: 'x64', version: '1.0.1' };
  const upgrade = mac ? 'bisheng-mac-x64.zip' : 'bisheng-windows-x64-setup.exe';
  await writer.add('release.json', new TextReader(JSON.stringify(identity)));
  await writer.add('release.sig', new TextReader('not-verified-until-upload'));
  if (mac) await writer.add('bisheng-mac-x64.dmg', new TextReader('installer'));
  if (!incomplete) await writer.add(upgrade, new TextReader('a'.repeat(2 * 1024 * 1024)));
  await writer.add(mac ? 'latest-mac.yml' : 'latest.yml',
    new TextReader('version: 1.0.1\npath: ' + upgrade + '\nreleaseNotes: change'));
  const data = await writer.close();
  return new File([new Uint8Array(data)], 'release.zip');
}
it.each([true, false])('previews real ZIP metadata without loading the whole file, mac=%s', async (mac) => {
  const file = await pack(mac);
  file.arrayBuffer = () => Promise.reject(new Error('unexpected whole file read'));
  await expect(inspectBundle(file, 'test', new AbortController().signal)).resolves.toMatchObject({
    version: '1.0.1', arch: 'x64', platform: mac ? 'macos' : 'windows', note: 'change',
  });
});
it('identifies the missing mac upgrade ZIP before upload', async () => {
  await expect(inspectBundle(await pack(true, true), 'test', new AbortController().signal))
    .rejects.toMatchObject({ key: 'missingFile', file: 'bisheng-mac-x64.zip' });
});
