import { Book, PackageOpen, BarChart3, ClipboardList, BriefcaseBusiness, Globe, Link2 } from 'lucide-react';
import { navigationAppIcons } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import AppAvator from '~/components/Avator';
import type { Entry } from './layout';

const icons = {
  book: Outlined.Book, apps: Outlined.Application, bell: Outlined.Rss, tool: Outlined.Newspaper,
  compass: Outlined.Binoculars, box: PackageOpen, file: ClipboardList, globe: Globe, chart: BarChart3,
  link: Link2, folder: BriefcaseBusiness, star: Book,
};

export function navigationIcon(key: string) {
  return Object.prototype.hasOwnProperty.call(icons, key) ? icons[key as keyof typeof icons] : null;
}

export function NavigationIcon({ entry, className = 'size-[18px] shrink-0' }: { entry: Entry; className?: string }) {
  const Icon = navigationIcon(entry.icon);
  if (Icon) return <Icon className={className} />;
  const url = /^\/(?![\\/])/.test(entry.icon) ? entry.icon : '';
  if (!url && (entry.kind === 'hosted' || entry.kind === 'external')) {
    return <img alt="" className={className} src={navigationAppIcons[entry.kind]} />;
  }
  return <AppAvator className={className} flowType={entry.kind === 'external' ? 40 : 35} url={url} />;
}
