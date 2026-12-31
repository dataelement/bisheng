import { describe, expect, it } from 'vitest';
import { downloadOptions } from './dshDownload';

describe('desktop download policy', () => {
  it('never substitutes public links or a different architecture', () => {
    expect(downloadOptions({ update_source: 'local' }, 'Windows Win64')).toEqual([]);
    const policy = { update_source: 'local', update_targets: [{ platform: 'macos', arch: 'arm64' }] } as const;
    const local = { ...policy, update_targets: [...policy.update_targets] };
    expect(downloadOptions(local, 'Macintosh', 'x86', '64')).toEqual([]);
    expect(downloadOptions(local, 'Macintosh', 'arm', '64')).toEqual([
      { automatic: true, label: 'macOS / ARM64', url: 'api/v1/dsh/updates/latest/macos/arm64/download' },
    ]);
    expect(downloadOptions(local, 'Linux')).toEqual([]);
    expect(downloadOptions(local, '')[0].automatic).toBe(false);
  });
  it('does not infer mac architecture from Intel UA', () => {
    const policy = {
      update_source: 'official' as const,
      update_targets: [
        { platform: 'macos', arch: 'arm64' } as const,
        { platform: 'macos', arch: 'x64' } as const,
        { platform: 'windows', arch: 'x64' } as const,
      ],
    };
    expect(downloadOptions({ update_source: 'official', update_targets: [] }, 'Windows Win64')).toEqual([]);
    const options = downloadOptions(policy, 'Macintosh Intel Mac OS X');
    expect(options.map((o) => o.automatic)).toEqual([false, false]);
    expect(downloadOptions(policy, 'Windows Win64')[0].url).toBe(
      'https://dshdesktop.com/work/updates/latest/bisheng-windows-x64-setup.exe',
    );
    expect(downloadOptions({}, 'Windows Win64')).toEqual([]);
  });
});
