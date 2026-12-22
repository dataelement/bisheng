import { Segmented } from '@bisheng/ui';
import { lazy, Suspense, useRef } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';
import { MODULE_HOME_COLUMN, MODULE_HOME_PILL } from '~/components/ModuleHome';
import { PageLoading } from "~/components/ui/icon/Loading/PageLoading";
import { useLocalize, usePrefersMobileLayout } from '~/hooks';
import { useElementSize } from '~/hooks/useElementSize';
import { cn } from '~/utils';
import bannerStyles from './SquareBanner.module.css';
import { useSquareTypes, type SquareTypeEntry } from './useSquareTypes';
import type { SquareType } from './squarePaths';

// One chunk per square: opening discovery only loads the tab in view.
/** Stable hooks for UI smoke scripts. */
const TAB_TEST_IDS: Record<SquareType, string> = {
  knowledge: 'square-tab-knowledge',
  channel: 'square-tab-channel',
  apps: 'square-tab-apps',
  skills: 'square-tab-skills',
};

const PANES: Record<SquareType, ReturnType<typeof lazy>> = {
  knowledge: lazy(() => import('~/pages/knowledge/KnowledgeSquarePane').then((module) => ({ default: module.KnowledgeSquarePane }))),
  channel: lazy(() => import('~/pages/Subscription/ChannelSquarePane').then((module) => ({ default: module.ChannelSquarePane }))),
  apps: lazy(() => import('~/pages/apps/explore').then((module) => ({ default: module.ExplorePlaza }))),
  skills: lazy(() => import('~/pages/skills/SkillSquarePane').then((module) => ({ default: module.SkillSquarePane }))),
};

/**
 * The discover side of every workbench module behind one sidebar entry, so the
 * module homes are only ever "mine". The tabs are the modules this account may open;
 * each tab hosts that module's search, cards and preview drawer below a shared banner layout.
 */
export function SquarePage() {
  const types = useSquareTypes();
  const [params, setParams] = useSearchParams();

  if (types.length === 0) return <Navigate to="/" replace />;
  const requested = params.get('type');
  const active = types.find((item) => item.type === requested) ?? types[0];
  const Pane = PANES[active.type];

  return (
    <div className="flex h-full min-h-0 w-full flex-col overflow-hidden bg-white">
      {types.length > 1 && (
        <SquareTabs
          types={types}
          active={active.type}
          onChange={(next) => {
            // A fresh query: the other params (`?skill=`) belong to the tab being left.
            if (next !== active.type) setParams({ type: next }, { replace: true });
          }}
        />
      )}
      <div className={cn('min-h-0 w-full flex-1 overflow-hidden', types.length > 1 && bannerStyles.scatterArtwork)}>
        <Suspense
          fallback={
            <div className="flex h-full w-full items-center justify-center">
              <PageLoading />
            </div>
          }
        >
          <Pane key={active.type} />
        </Suspense>
      </div>
    </div>
  );
}

interface SquareTabsProps {
  types: SquareTypeEntry[];
  active: SquareType;
  onChange: (next: string) => void;
}

function SquareTabs({ types, active, onChange }: SquareTabsProps) {
  const localize = useLocalize();
  const isMobile = usePrefersMobileLayout();
  const containerRef = useRef<HTMLDivElement>(null);
  const { width } = useElementSize(containerRef);
  // Allow 100px per mobile segment (icon, gap, four characters and padding) plus both track insets.
  const iconOnly = isMobile && width < types.length * 100 + 6;

  return (
    <div
      className={cn(
        'flex w-full shrink-0 justify-center bg-blue-500/[0.05] px-3 pb-[14px] pt-[18px]',
        isMobile && 'px-[52px] pt-[calc(env(safe-area-inset-top,0px)+18px)]',
      )}
    >
      <div ref={containerRef} className={cn(MODULE_HOME_COLUMN, 'flex h-9 min-w-0 items-center justify-center')}>
        <Segmented
          block
          size="large"
          className={cn(
            MODULE_HOME_PILL,
            'min-w-0',
            isMobile
              ? '[&>button]:min-w-0 [&>button]:px-2 [&>button>svg]:shrink-0'
              : 'max-w-fit',
          )}
          aria-label={localize('com_workbench_sidebar.square')}
          options={types.map((item) => ({
            value: item.type,
            testId: TAB_TEST_IDS[item.type],
            label: iconOnly ? undefined : item.label,
            tooltip: iconOnly ? item.label : undefined,
            icon: item.icon,
          }))}
          value={active}
          onChange={onChange}
        />
      </div>
    </div>
  );
}
