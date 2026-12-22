export type DshTarget = { platform: 'windows' | 'macos'; arch: 'x64' | 'arm64' };
export type DshSource = 'local' | 'official';
export type DshDownloadPolicy = {
  update_source?: DshSource | null;
  update_targets?: DshTarget[];
};
const supported: DshTarget[] = [
  { platform: 'windows', arch: 'x64' },
  { platform: 'macos', arch: 'arm64' },
  { platform: 'macos', arch: 'x64' },
];

export function downloadOptions(policy: DshDownloadPolicy, ua: string, architecture?: string, bitness?: string) {
  const { update_source: source, update_targets: targets } = policy;
  if (source !== 'local' && source !== 'official') return [];
  if (/Android|iPhone|iPad|Linux|CrOS/i.test(ua) || bitness === '32') return [];
  const platform = /Windows/i.test(ua) ? 'windows' : /Macintosh/i.test(ua) ? 'macos' : null;
  // Safari reports Intel even on Apple Silicon. Let the user choose when hints are absent.
  const arch =
    architecture === 'arm' || /ARM64|aarch64/i.test(ua)
      ? 'arm64'
      : (architecture === 'x86' && bitness === '64') || /Win64|WOW64/i.test(ua)
        ? 'x64'
        : null;
  return supported
    .filter(
      (t) =>
        (!platform || platform === t.platform) &&
        (!arch || arch === t.arch) &&
        targets?.some((x) => x.platform === t.platform && x.arch === t.arch),
    )
    .map((t) => ({
      label: (t.platform === 'windows' ? 'Windows' : 'macOS') + ' / ' + (t.arch === 'arm64' ? 'ARM64' : 'x64'),
      url:
        source === 'local'
          ? 'api/v1/dsh/updates/latest/' + t.platform + '/' + t.arch + '/download'
          : 'https://dshdesktop.com/work/updates/latest/' +
            (t.platform === 'windows' ? 'bisheng-windows-x64-setup.exe' : 'bisheng-mac-' + t.arch + '.dmg'),
      automatic: !!platform && !!arch,
    }));
}

export async function resolveDshDownloads(policy: DshDownloadPolicy) {
  const hints = (
    navigator as Navigator & {
      userAgentData?: { getHighEntropyValues(keys: string[]): Promise<{ architecture?: string; bitness?: string }> };
    }
  ).userAgentData;
  const device = await hints?.getHighEntropyValues?.(['architecture', 'bitness']).catch(() => undefined);
  if (navigator.maxTouchPoints > 1 && /Macintosh/.test(navigator.userAgent)) return [];
  return downloadOptions(policy, navigator.userAgent, device?.architecture, device?.bitness);
}

export function startDshDownload(path: string, base: string) {
  const anchor = document.createElement('a');
  anchor.href = new URL(path, new URL(base, location.origin)).href;
  anchor.rel = 'noreferrer';
  anchor.referrerPolicy = 'no-referrer';
  anchor.click();
}
