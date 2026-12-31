import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { Button, SearchInput, StateView, Tabs } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { getCapabilities, setToolGroupAvailability, type CapabilityCatalog } from '~/api/capabilities';
import { getSkillScope } from '~/api/skillCenter';
import { useAuthContext, useLocalize } from '~/hooks';
import { QueryKeys } from '~/types/chat';
import { MODULE_HOME_BODY, MODULE_HOME_COLUMN, MODULE_HOME_FRAME, MODULE_HOME_SEARCH, MODULE_HOME_TOOLBAR, ModuleHomeHeader } from '~/components/ModuleHome';
import { SkillCenterPane } from '~/pages/skills/SkillCenterPane';
import { useSkillCenter } from '~/components/Skills/useSkillCenter';
import { matchesSkillSearch } from '~/components/Skills/localization';
import { SkillGroup, SkillListSkeleton } from '~/pages/skills/SkillList';
import { CapabilityDetail } from './CapabilityDetail';
import { CapabilityList } from './CapabilityList';
import { CAPABILITY_TABS, localizeToolGroup, searchToolGroups, type CapabilityTab } from './catalog';

export function CapabilityCenterPage() {
  const { user } = useAuthContext();
  const localize = useLocalize();
  const t = (key: string) => localize(`com_capability_center.${key}`);
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [uploadOpen, setUploadOpen] = useState(false);
  const skillCenter = useSkillCenter();
  const requested = params.get('type');
  const active = CAPABILITY_TABS.find(tab => tab === requested) ?? (['builtin', 'api', 'mcp'].includes(requested ?? '') ? 'tool' : 'all');
  const identity = useQuery(['capability-center', 'scope', user?.id], () => getSkillScope(String(user?.id)), { enabled: !!user?.id, staleTime: 0, retry: false });
  const catalogKey = ['capability-center', identity.data];
  const catalog = useQuery(catalogKey, getCapabilities, { enabled: !!identity.data && !identity.isError, staleTime: 0, refetchOnWindowFocus: true });
  const queryClient = useQueryClient();
  const setRowEnabled = (id: number, enabled: boolean) => queryClient.setQueryData<CapabilityCatalog>(catalogKey, data => data && {
    ...data,
    items: data.items.map(item => (item.resource_id === id ? {
      ...item, availability_enabled: enabled, availability_explicit: true,
      tools: item.tools.map(tool => ({ ...tool, opened: enabled })),
    } : item)),
  });
  // The switch moves at once; the composer's tool menu follows from bsConfig (AC-21).
  const availability = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) => setToolGroupAvailability(id, enabled),
    onMutate: async ({ id, enabled }) => {
      await queryClient.cancelQueries(catalogKey);
      const previous = queryClient.getQueryData<CapabilityCatalog>(catalogKey)?.items.find(item => item.resource_id === id);
      setRowEnabled(id, enabled);
      return { previous };
    },
    onError: (_error, { id }, context) => {
      const previous = context?.previous;
      if (previous) queryClient.setQueryData<CapabilityCatalog>(catalogKey, data => data && {
        ...data, items: data.items.map(item => (item.resource_id === id ? previous : item)),
      });
    },
    onSettled: () => {
      void queryClient.invalidateQueries(['capability-center']);
      void queryClient.invalidateQueries([QueryKeys.bishengConfig]);
    },
  });
  // Group ids whose availability is being saved. Only those switches are busy; a single
  // mutation's `isLoading` / `variables` cannot tell rows apart.
  const [pendingIds, setPendingIds] = useState<ReadonlySet<number>>(() => new Set());
  const [availabilityFailed, setAvailabilityFailed] = useState(false);
  const toggleAvailability = (id: number, enabled: boolean) => {
    setAvailabilityFailed(false);
    setPendingIds(prev => new Set(prev).add(id));
    availability.mutateAsync({ id, enabled })
      .catch(() => setAvailabilityFailed(true))
      .finally(() => setPendingIds(prev => { const next = new Set(prev); next.delete(id); return next; }));
  };
  // localize changes identity every render; cache by data and language only.
  const { i18n } = useTranslation();
  const items = useMemo(() => (catalog.data?.items ?? []).map(item => localizeToolGroup(item, localize)),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- localize is unstable; language is the real input
    [catalog.data, i18n.language]);
  const [scroller, setScroller] = useState<HTMLElement | null>(null);
  const skills = [...(skillCenter.platform.data ?? []), ...(skillCenter.personal.data ?? [])];
  const counts: Record<CapabilityTab, number> = { all: skills.length + items.length, skill: skills.length, tool: items.length };
  const keyword = search.trim().toLocaleLowerCase();
  const filtered = useMemo(() => searchToolGroups(items, keyword), [items, keyword]);
  const toolsFailed = identity.isError || catalog.isError;
  const toolsLoading = identity.isLoading || catalog.isLoading;
  // 全部 is one page: a section without a match is left out, and only when nothing matches is that said, once.
  const nothingFound = active === 'all' && keyword !== '' && !toolsFailed && !toolsLoading && !filtered.length
    && !skills.some(skill => matchesSkillSearch(skill, keyword));
  const selected = items.find(item => item.id === params.get('capability'));
  const showTab = (tab: string) => {
    setParams(new URLSearchParams({ type: tab }), { replace: true });
    scroller?.scrollTo?.({ top: 0 });
  };
  const handleSelect = (id?: string) => {
    const next = new URLSearchParams(params);
    setAvailabilityFailed(false);
    if (id) next.set('capability', id); else next.delete('capability');
    setParams(next, { replace: true });
  };
  const tools = toolsFailed ? <StateView title={t('failed')} description={t('retry_hint')} action={<Button color="default" variant="outlined" onClick={() => { void identity.refetch(); void catalog.refetch(); }}>{t('retry')}</Button>} />
    : toolsLoading ? <SkillListSkeleton />
    : filtered.length ? <CapabilityList items={filtered} pendingIds={pendingIds} scrollElement={scroller}
      onSelect={handleSelect} onToggle={toggleAvailability} />
    : <StateView title={t(keyword ? 'no_results' : 'empty')} />;
  return <div className={MODULE_HOME_FRAME}>
    <ModuleHomeHeader title={t('title')} mobileTitleInShell>
      <SearchInput className={`${MODULE_HOME_SEARCH} w-full min-w-0 min-[768px]:w-64`} value={search} onChange={event => setSearch(event.target.value)} onClear={() => setSearch('')} placeholder={t('search')} aria-label={t('search')} />
    </ModuleHomeHeader>
    <div className={`${MODULE_HOME_COLUMN} ${MODULE_HOME_TOOLBAR} mt-4 flex min-w-0 shrink-0 flex-wrap items-center justify-between gap-3`}>
      <Tabs className="dsh-home-tabs min-w-0 flex-1 max-[575px]:basis-full" size="large" variant="neutral" activeKey={active} items={CAPABILITY_TABS.map(tab => ({ key: tab, label: t(tab), badge: counts[tab] }))}
        onChange={showTab} />
      {active !== 'tool' && skillCenter.canUpload && <Button className="max-[575px]:w-full" disabled={!identity.data} onClick={() => setUploadOpen(true)}><Outlined.Plus />{localize('com_skill_center_upload')}</Button>}
    </div>
    <main ref={setScroller} className={`${MODULE_HOME_BODY} scroll-on-scroll flex min-h-0 min-w-0 w-full flex-1 flex-col items-center overflow-y-auto`}>
      <div className={`${MODULE_HOME_COLUMN} flex min-w-0 flex-1 flex-col pb-3 pt-4`}>
        <p className="mb-3 text-body-sm text-text-3">{t(`caption_${active}`)}</p>
        {catalog.data?.usage_modes_migrating && <p role="status" className="mb-3 text-body-sm text-warning">{t('migrating')}</p>}
        {nothingFound ? <StateView className="py-10" title={t('no_results')} description={localize('com_skill_center_search_hint')}
          action={<Button color="default" variant="outlined" onClick={() => setSearch('')}>{localize('com_skill_center_clear')}</Button>} /> : <>
          {active !== 'tool' && <SkillCenterPane onSearchClear={() => setSearch('')} search={search} uploadOpen={uploadOpen} onUploadOpenChange={setUploadOpen}
            onShowAllSkills={active === 'all' ? () => showTab('skill') : undefined} />}
          {availabilityFailed && <p role="alert" className="mt-3 text-body-sm text-danger">{t('availability_failed')}</p>}
          {active === 'tool' && tools}
          {active === 'all' && (toolsFailed || toolsLoading || filtered.length > 0) && <div className="mt-6"><SkillGroup title={t('tool')} count={filtered.length}>{tools}</SkillGroup></div>}
        </>}
      </div>
    </main>
    {selected && <CapabilityDetail key={selected.id} group={selected} onClose={() => handleSelect()}
      saving={pendingIds.has(selected.resource_id)} saveFailed={availabilityFailed}
      onToggle={enabled => toggleAvailability(selected.resource_id, enabled)} />}
  </div>;
}
