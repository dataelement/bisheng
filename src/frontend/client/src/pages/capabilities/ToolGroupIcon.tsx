import type { ComponentType } from 'react';
import { Outlined } from 'bisheng-icons';
import { Calculator, Image, LineChart, Mail, MessageCircle, SquareTerminal, Wrench } from 'lucide-react';
import type { LocalizedToolGroup } from './catalog';

type Icon = ComponentType<{ className?: string }>;

/** What a built-in group is for, by the key of its first tool; an unknown one gets the wrench. */
const BUILTIN_ICONS: [prefix: string, icon: Icon][] = [
  ['web_search', Outlined.Earth],
  ['web_fetch', Outlined.FileSearch],
  ['fire_search_', Outlined.FileSearch],
  ['jina_', Outlined.FileSearch],
  ['bisheng_code_interpreter', SquareTerminal],
  ['tianyancha_', Outlined.City],
  ['sina_', LineChart],
  ['feishu_', MessageCircle],
  ['ding_', MessageCircle],
  ['wechat_', MessageCircle],
  ['email_', Mail],
  ['arxiv', Outlined.BookOpenText],
  ['image_generation', Image],
  ['dalle_', Image],
  ['silicon_', Image],
  ['calculator', Calculator],
  ['get_current_time', Outlined.Time],
];

function iconOf(group: LocalizedToolGroup): Icon {
  if (group.kind === 'api') return Outlined.ApiApp;
  if (group.kind === 'mcp') return Outlined.BlocksAndArrows;
  const key = group.tools[0]?.tool_key ?? '';
  return BUILTIN_ICONS.find(([prefix]) => key.startsWith(prefix))?.[1] ?? Wrench;
}

export function ToolGroupIcon({ group }: { group: LocalizedToolGroup }) {
  const Icon = iconOf(group);
  return <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border-[0.5px] border-border-base bg-white text-text-2"><Icon className="size-[18px]" /></span>;
}
