import type React from 'react';
import { CheckCircle2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Bundle, Release } from '@/controllers/API/dshUpdates';

export function display(pkg: Bundle) {
  return {
    ...pkg,
    os: pkg.platform === 'windows' ? 'Windows' : 'macOS',
    arch: pkg.arch === 'arm64' ? 'ARM64' : 'x64',
    ver: pkg.version,
    meta: pkg.manifest,
    delta: pkg.blockmap,
    size: (pkg.size / 1024 / 1024).toFixed(1) + ' MB',
  };
}
export type PackageView = ReturnType<typeof display>;
function date(value: string) {
  const d = new Date(value);
  return [
    d.getFullYear(),
    '-',
    String(d.getMonth() + 1).padStart(2, '0'),
    '-',
    String(d.getDate()).padStart(2, '0'),
    ' ',
    d.toTimeString().slice(0, 5),
  ].join('');
}
export function release(r: Release) {
  return { ...r, ...display(r), date: date(r.created_at), released: r.published_at && date(r.published_at) };
}
export type Row = ReturnType<typeof release>;
export function link(row: Row) {
  return new URL((row.download_url || '').replace(/^\//, ''), new URL(import.meta.env.BASE_URL, location.origin)).href;
}
export type Kind = 'upload' | 'switch' | 'remove' | 'detail' | 'success' | 'publish' | 'copy';
export function Action({ danger, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & { danger?: boolean }) {
  return <button type="button" className={danger ? 'act danger' : 'act'} {...props} />;
}
export function Contents({ pkg }: { pkg: PackageView }) {
  const { t } = useTranslation();
  const items = [
    ...(pkg.os === 'Windows'
      ? [[t('desktopUpdate.installUpgrade'), pkg.installer]]
      : [
          [t('desktopUpdate.install'), pkg.installer],
          [t('desktopUpdate.upgrade'), pkg.upgrade],
        ]),
    [t('desktopUpdate.manifest'), pkg.meta],
    ...(pkg.delta ? [[t('desktopUpdate.delta'), pkg.delta]] : []),
  ];
  return (
    <div className="pkg-items">
      {items.map(([role, name]) => (
        <div key={role}>
          <CheckCircle2 size={14} />
          <span>{role}</span>
          <span>{name}</span>
        </div>
      ))}
    </div>
  );
}
export function PlatformMark({ os }: { os: string }) {
  return (
    <span className={'os ' + (os === 'Windows' ? 'win' : 'mac')}>
      <svg viewBox="0 0 24 24" height="18" width="18" fill="currentColor" aria-hidden="true">
        {os === 'Windows' ? (
          <path d="M2 4.5l8.6-1.2v8H2zm10-1.4L22 1.6v9.7H12zM2 12.6h8.6v8.2L2 19.5zm10 0h10v9.8l-10-1.5z" />
        ) : (
          <path d="M17.05 12.5c.03 3.14 2.75 4.19 2.78 4.2-.02.08-.43 1.48-1.43 2.94-.86 1.26-1.77 2.51-3.18 2.54-1.38.03-1.83-.82-3.41-.82s-2.08.79-3.38.85c-1.36.05-2.39-1.36-3.26-2.62C3.4 17 2.05 12.27 3.88 9.08c.91-1.58 2.54-2.58 4.31-2.61 1.34-.03 2.61.9 3.41.9.79 0 2.29-1.11 3.86-.95.65.03 2.5.26 3.69 2.01-.1.06-2.2 1.28-2.1 4.07zM14.55 4.72c.72-.88 1.21-2.11 1.08-3.32-1.05.04-2.33.7-3.08 1.57-.68.77-1.28 2.02-1.12 3.2 1.17.09 2.38-.58 3.12-1.45z" />
        )}
      </svg>
    </span>
  );
}
