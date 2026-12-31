import { navigationAppIcons } from '@bisheng/ui'
import { Outlined } from 'bisheng-icons'
import { useTranslation } from 'react-i18next'
import {
  ArrowUpRight,
  BarChart3,
  Book,
  BriefcaseBusiness,
  ChevronDown,
  ClipboardList,
  Ellipsis,
  Globe,
  LayoutDashboard,
  Link2,
  MessageSquarePlus,
  PackageOpen,
  PanelLeftClose,
} from 'lucide-react'
import AppAvator from '@/components/bs-comp/cardComponent/avatar'
import { getBrandAssetUrl } from '@/utils/brand'
import { builtinLabels, keyOf, type Entry } from './layout'

export const icons = {
  book: Outlined.Book,
  apps: Outlined.Application,
  bell: Outlined.Rss,
  tool: Outlined.Newspaper,
  compass: Outlined.Binoculars,
  box: PackageOpen,
  file: ClipboardList,
  globe: Globe,
  chart: BarChart3,
  link: Link2,
  folder: BriefcaseBusiness,
  star: Book,
}
const builtins: Record<string, keyof typeof icons> = {
  knowledge_space: 'book',
  subscription: 'bell',
  apps: 'apps',
  capabilities: 'tool',
  square: 'compass',
}
export function useNavText() {
  const { t } = useTranslation()
  const text = (key: string) => t('enterpriseNav.' + key)
  const original = (row: Entry) => row.name || (row.kind === 'builtin' ? t(builtinLabels[row.id]) : text('offline'))
  const name = (row: Entry) => row.label.trim() || original(row)
  return { text, original, name }
}

export function Graphic({
  row,
  size = 18,
  plain = false,
}: {
  row: Pick<Entry, 'id' | 'icon' | 'kind' | 'logo'>
  size?: number
  plain?: boolean
}) {
  if (!row.icon && row.kind !== 'builtin') {
    const url = row.logo && /^\/(?![/\\])/.test(row.logo) ? row.logo : ''
    return (
      <span className="gi plain" style={{ fontSize: size, width: size, height: size }}>
        {url ? (
          <AppAvator className="size-full min-w-0" url={url} />
        ) : (
          <img alt="" className="size-full" src={navigationAppIcons[row.kind]} />
        )}
      </span>
    )
  }
  const Icon = icons[row.icon as keyof typeof icons] ?? icons[builtins[row.id]] ?? Globe
  return (
    <span
      className={
        'gi ' + (plain ? 'plain' : row.kind === 'builtin' ? 'base' : row.kind === 'hosted' ? 'host' : 'url')
      }
      style={{ fontSize: size }}
    >
      <Icon width={size} height={size} />
    </span>
  )
}

interface PreviewProps {
  entries: Entry[]
  desktop: boolean
  compare?: Entry[]
  after?: boolean
  moved?: Set<string>
}
export function Preview({ entries, desktop, compare, after, moved }: PreviewProps) {
  const { text, name } = useNavText()
  const more = entries.filter((row) => row.group === 'more')
  const title = text(after ? 'after' : 'before')
  function renderEntry(row: Entry) {
    const key = keyOf(row)
    const other = compare?.find((item) => keyOf(item) === key)
    let mark = '',
      tone = ''
    if (compare) {
      if (!other || other.group === 'hidden' || other.online === false) {
        mark = after ? (other ? 'restored' : 'added') : other ? 'willHide' : 'willRemove'
        tone = after ? 'added' : 'gone'
      } else {
        if (row.group !== other.group) mark = row.group === 'more' ? 'toMore' : 'toSidebar'
        else if (moved?.has(key)) mark = 'reordered'
        else if (name(row) !== name(other)) mark = 'renamed'
        else if (row.icon !== other.icon) mark = 'iconChanged'
        if (mark) tone = after ? 'revised' : 'source'
      }
    }
    return (
      <div key={key} className={'mi releaseEntry ' + tone} title={name(row)}>
        <Graphic row={row} size={16} plain />
        <span>{name(row)}</span>
        {row.kind === 'external' && !desktop && <ArrowUpRight size={13} />}
        {mark && tone !== 'source' && <span className="editLabel">{text(mark)}</span>}
      </div>
    )
  }
  return (
    <div className={'releasePane ' + (after ? 'after' : 'before')} aria-label={compare ? title : undefined}>
      {compare && (
        <div className="releaseCaption">
          <strong>{title}</strong>
          <span>
            {entries.length} {text('items')}
          </span>
        </div>
      )}
      <div className="mini">
        <div className="minihead">
          <div className="brandmark">
            <img src={getBrandAssetUrl('favicon', '/assets/bisheng/logo-mark.svg')} alt="" />
            <b>BISHENG</b>
          </div>
          <PanelLeftClose size={16} />
        </div>
        <div className="mi new">
          <MessageSquarePlus size={16} />
          {text(desktop ? 'session' : 'newChat')}
        </div>
        {desktop && (
          <div className="mi">
            <LayoutDashboard size={16} />
            {text('bench')}
          </div>
        )}
        <div>{entries.filter((row) => row.group === 'sidebar').map(renderEntry)}</div>
        <div className="mi moreHeading">
          <Ellipsis size={16} />
          {text('more')}
          <ChevronDown size={13} />
        </div>
        <div className="minimore">
          {more.map(renderEntry)}
          {!more.length && <small>{text('noEntries')}</small>}
        </div>
      </div>
    </div>
  )
}
