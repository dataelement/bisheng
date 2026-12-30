import { Segmented, Skeleton } from '@bisheng/ui';
import { useSkeletonVisible } from '@bisheng/ui/page-loading';
import { lazy, Suspense, useRef, useState } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';
import { MODULE_HOME_COLUMN, MODULE_HOME_PILL, MODULE_SQUARE_LIST, MODULE_SQUARE_SCROLL, MODULE_SQUARE_TOOLBAR } from '~/components/ModuleHome';
import { ModuleCardSkeletons, SquareCardLoadingContext } from '~/components/ModuleHome/ModuleCardSkeletons';
import { useLocalize, usePrefersMobileLayout } from '~/hooks';
import { useElementSize } from '~/hooks/useElementSize';
import { useGetBsConfig } from '~/hooks/queries/data-provider';
import { cn } from '~/utils';
import { SquareBannerFrame } from './SquareBanner';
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
        <SquarePane key={active.type} type={active.type} />
      </div>
    </div>
  );
}

const CARD_KIND = { knowledge: 'space', channel: 'channel', apps: 'app', skills: 'skill' } as const;

// Keep one delay across Suspense and the first request, reset only on a new tab or result.
function SquarePane({ type }: { type: SquareType }) {
  const [pending, setPending] = useState(false);
  const visible = useSkeletonVisible(pending, true);
  const Pane = PANES[type];
  return (
    <SquareCardLoadingContext.Provider value={{ visible, setPending }}>
      <Suspense fallback={<SquarePaneSkeleton type={type} visible={visible} />}>
        <Pane />
      </Suspense>
    </SquareCardLoadingContext.Provider>
  );
}

function LoadingBanner({ type }: { type: SquareType }) {
  const localize = useLocalize();
  const { data: config } = useGetBsConfig();
  switch (type) {
    case 'knowledge':
      return <SquareBannerFrame title={localize('com_knowledge.explore_square')} description={localize('com_knowledge.explore_more_spaces')} />;
    case 'channel':
      return <SquareBannerFrame title={localize('com_subscription.explore_channel_plaza')} description={localize('com_subscription.explore_more_channel')} />;
    case 'skills':
      return <SquareBannerFrame title={localize('com_skill_center_square_title')} description={localize('com_skill_center_square_description')} />;
    case 'apps':
      return (
        <SquareBannerFrame
          title={config?.applicationCenterWelcomeMessage?.trim() || localize('com_app_center_welcome')}
          description={config?.applicationCenterDescription?.trim() || localize('com_app_center_description')}
        />
      );
  }
}

function SquarePaneSkeleton({ type, visible }: { type: SquareType; visible: boolean }) {
  return (
    <div className="flex h-full min-h-0 w-full flex-col items-center overflow-hidden">
      {visible && (
        <>
          <LoadingBanner type={type} />
          <div className={cn(MODULE_SQUARE_TOOLBAR, type === 'apps' && 'justify-between gap-3 max-[576px]:flex-col-reverse')}>
            {type === 'apps' && <div className="flex h-8 items-center self-start"><Skeleton width={150} height={14} /></div>}
            <div className={type === 'apps' ? 'w-8 max-[576px]:w-full' : 'mx-auto w-full max-w-[480px]'}>
              <Skeleton height={32} radius={6} />
            </div>
          </div>
        </>
      )}
      <div className={MODULE_SQUARE_SCROLL}>
        <div className={MODULE_SQUARE_LIST}>
          <ModuleCardSkeletons kind={CARD_KIND[type]} />
        </div>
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
