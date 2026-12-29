import type { FileEntry } from '@zip.js/zip.js';
import type { Bundle } from '@/controllers/API/dshUpdates';

export class PreviewError extends Error {
  constructor(readonly key: 'missingFile' | 'wrongEdition' | 'invalidBundle' | 'legacyBundle', readonly file?: string) {
    super(key);
  }
}

// Preview only. The server checks the manifest and all file hashes on upload.
export async function inspectBundle(file: File, edition: string, signal: AbortSignal): Promise<Bundle> {
  const [{ BlobReader, ZipReader, TextWriter }, { load, JSON_SCHEMA }] = await Promise.all([
    import('@zip.js/zip.js'), import('js-yaml'),
  ]);
  const zip = new ZipReader(new BlobReader(file), { useWebWorkers: false });
  const files = new Map<string, FileEntry>();
  function entry(name: string) {
    const item = files.get(name);
    if (!item) throw new PreviewError('missingFile', name);
    return item;
  }
  async function metadata(name: string) {
    const item = entry(name);
    if (item.uncompressedSize > 128 * 1024 || item.compressedSize > 256 * 1024) throw new PreviewError('invalidBundle');
    return item.getData(new TextWriter(), { signal, checkSignature: true });
  }
  try {
    for await (const item of zip.getEntriesGenerator({ signal })) {
      if (item.filename === 'release.sig') throw new PreviewError('legacyBundle');
      if (item.directory || item.encrypted || !item.uncompressedSize || files.has(item.filename) || files.size >= 5) {
        throw new PreviewError('invalidBundle');
      }
      files.set(item.filename, item);
    }
    const { platform, arch, version, edition: target } = JSON.parse(await metadata('release.json'));
    if (target !== edition) throw new PreviewError('wrongEdition');
    const mac = platform === 'macos';
    if (!(mac ? arch === 'arm64' || arch === 'x64' : platform === 'windows' && arch === 'x64') ||
        typeof version !== 'string' || !/^\d+\.\d+\.\d+$/.test(version)) throw new PreviewError('invalidBundle');
    const installer = mac ? 'bisheng-mac-' + arch + '.dmg' : 'bisheng-windows-x64-setup.exe';
    const upgrade = mac ? 'bisheng-mac-' + arch + '.zip' : installer;
    const manifest = mac ? 'latest-mac.yml' : 'latest.yml';
    entry(installer);
    entry(upgrade);
    const feed = load(await metadata(manifest), { schema: JSON_SCHEMA }) as Record<string, unknown>;
    if (feed?.version !== version || feed.path !== upgrade) throw new PreviewError('invalidBundle');
    return {
      name: file.name, size: file.size, platform, arch, version, installer, upgrade, manifest,
      blockmap: files.has(upgrade + '.blockmap') ? upgrade + '.blockmap' : null,
      note: typeof feed.releaseNotes === 'string' ? feed.releaseNotes.slice(0, 500) : '',
    };
  } finally {
    await zip.close();
  }
}
