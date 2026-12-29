import { KnowledgeFileArtwork } from '@bisheng/file-viewers/knowledge-artwork';
import { Button, Dropdown, DropdownItem, EmptyStateIllustration, SearchInput, StateView } from '@bisheng/ui';
import { focusManager, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { format } from 'date-fns';
import { ArrowDown, ArrowRight, ArrowUp, Check, ChevronDown, Cloud, LockKeyhole } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { listLibrary, type LibraryOrder, type LibrarySource } from '~/api/library';
import { getEffectiveQuotaApi } from '~/api/quota';
import { ModuleHomeHeader } from '~/components/ModuleHome';
import { useStartNewChat } from '~/components/Nav/NewChat';
import { useAuthContext, useLocalize } from '~/hooks';
import useDebounce from '~/hooks/Input/useDebounce';
import { useClientLayout } from '~/hooks/useClientEnvironment';
import { EFFECTIVE_QUOTA_QUERY_KEY } from '~/hooks/useEffectiveQuota';
import { hasWorkbenchAccess } from '~/layouts/WorkbenchAccessGuard';
import { formatBytes } from '~/utils/files';
import { derivePersonalStorage } from '~/utils/personalStorage';
import { LibraryActions } from './LibraryActions';
import { libraryError } from './libraryFeedback';

const sources = ['all', 'chat', 'work'] as const;

export function LibraryPage() {
  const { isAuthenticated, user } = useAuthContext();
  const { identity } = useClientLayout();
  if (identity.channel !== 'web' || !hasWorkbenchAccess(user)) return <Navigate replace to="/404" />;
  if (!isAuthenticated || !user) return null;
  const scope = JSON.stringify([user.tenant_id, user.id]);
  return <LibraryContent key={scope} identity={scope} />;
}

function StorageUsage({ identity }: { identity: string }) {
  const t = useLocalize();
  const { data } = useQuery({
    queryKey: [...EFFECTIVE_QUOTA_QUERY_KEY, identity],
    queryFn: getEffectiveQuotaApi,
    refetchOnWindowFocus: true,
    retry: false,
    cacheTime: 0,
  });
  const item = data?.find((quota) => quota.resource_type === 'knowledge_space_file');
  const { status, usedText, totalText } = derivePersonalStorage(item?.user_used, item?.effective);
  return (
    <Link className="flex items-center gap-2 hover:text-blue-500" to="/settings/general">
      <Cloud size={15} />
      {status !== 'unknown' && t('com_library.usage', {
        used: usedText, total: status === 'unlimited' ? t('com_storage_quota.unlimited') : totalText,
      })}
      <span className="text-blue-500">{t('com_library.viewUsage')}</span>
    </Link>
  );
}

interface LibraryEmptyProps {
  source: LibrarySource;
  searching: boolean;
  onClear: () => void;
}

function LibraryEmpty({ source, searching, onClear }: LibraryEmptyProps) {
  const t = useLocalize();
  const startChat = useStartNewChat();
  const intro = !searching && source === 'all';
  const title = searching ? 'noMatch' : source === 'work' ? 'emptyWork' : source === 'chat' ? 'emptyChat' : 'empty';
  const action = intro ? 'com_nav_start_new_chat' : searching ? 'com_library.clear' : 'com_library.viewAll';
  return (
    <StateView className="flex-1" image={<EmptyStateIllustration />}
      title={<span role="status">{t('com_library.' + title)}</span>}
      description={intro ? (
        <>{t('com_library.chatHint')}<br />{t('com_library.workHint')}</>
      ) : !searching && t(source === 'work' ? 'com_library.workHint' : 'com_library.chatHint')}
      action={<Button color="primary" variant="link" onClick={() => intro ? startChat() : onClear()}>
        {t(action)}<ArrowRight size={15} />
      </Button>} />
  );
}

function LibraryContent({ identity }: { identity: string }) {
  const t = useLocalize();
  const [search, setSearch] = useState('');
  const [source, setSource] = useState<LibrarySource>('all');
  const [order, setOrder] = useState<LibraryOrder>('desc');
  const q = useDebounce(search.trim(), 250);
  const filter = { q, source, order };
  // Restart at the first page. Refetching an infinite query would replay every prior cursor.
  const [generation, setGeneration] = useState(0);
  const refresh = () => setGeneration(value => value + 1);
  useEffect(() => focusManager.subscribe(() => {
    if (focusManager.isFocused()) refresh();
  }), []);
  const list = useInfiniteQuery({
    queryKey: ['library', identity, filter, generation],
    queryFn: ({ pageParam, signal }) => listLibrary(filter, pageParam, signal),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    cacheTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const history = list.data?.pages[0]?.history_state;
  const files = Array.from(new Map(list.data?.pages.flatMap((page) =>
    page.items.map((file) => [file.entry_id, file] as const))).values());
  const empty = list.isSuccess && !files.length && !list.hasNextPage && history === 'complete';
  const errorKey = libraryError(list.error);
  const ascending = order === 'asc';
  const sourceLabel = (value: LibrarySource) => t('com_library.' + value);
  return (
    <main className="min-h-0 flex-1 overflow-y-auto px-3 py-5 text-text-1 min-[768px]:p-8">
      <section className="mx-auto flex h-full max-w-[1000px] flex-col">
        <ModuleHomeHeader title={t('com_library.title')}>
          <span className="flex items-center gap-2 text-caption text-text-3">
            <LockKeyhole size={14} />{t('com_library.private')}
          </span>
        </ModuleHomeHeader>
        <div className="mb-3 mt-4">
          <SearchInput maxLength={1024} allowClear clearLabel={t('com_ui_clear')} placeholder={t('com_library.search')}
            aria-label={t('com_library.search')} value={search}
            onChange={(event) => setSearch(event.target.value)} onClear={() => setSearch('')} />
        </div>
        <div className="flex min-h-[120px] flex-1 flex-col overflow-y-auto">
          <table className="w-full shrink-0 table-fixed text-left text-caption text-text-3 sm:text-body-sm [&_th]:font-normal [&_th]:py-2 sm:[&_th]:px-2">
            <thead className="sticky top-0 z-10 bg-white">
              <tr className="border-b border-border-base text-caption">
                <th>{t('com_ui_name')}</th>
                <th className="w-[58px] sm:w-[16%]">
                  <Dropdown align="start" panelClassName="min-w-[122px]" menu={<>
                    {sources.map((value) => (
                      <DropdownItem key={value} onSelect={() => setSource(value)}>
                        <span className="flex w-full items-center justify-between">
                          {sourceLabel(value)}{source === value && <Check size={14} className="text-blue-500" />}
                        </span>
                      </DropdownItem>
                    ))}
                  </>}>
                    <button type="button" aria-label={t('com_library.filter', { source: sourceLabel(source) })}
                      className="flex items-center gap-1 hover:text-blue-500">
                      {source === 'all' ? t('com_library.source') : sourceLabel(source)}<ChevronDown size={13} />
                    </button>
                  </Dropdown>
                </th>
                <th className="hidden w-[12%] lg:table-cell">{t('com_ui_size')}</th>
                <th className="w-[76px] sm:w-[148px] lg:w-[24%]" aria-sort={ascending ? 'ascending' : 'descending'}>
                  <button type="button" className="flex items-center gap-1 hover:text-blue-500"
                    onClick={() => setOrder(ascending ? 'desc' : 'asc')}>
                    {t('com_library.modified')}{ascending ? <ArrowUp size={13} /> : <ArrowDown size={13} />}
                  </button>
                </th>
                <th className="w-[68px] text-center sm:w-[88px]">{t('com_library.actions')}</th>
              </tr>
            </thead>
            <tbody>
              {history && history !== 'complete' && !list.isError && (
                <tr>
                  <td colSpan={5}>
                    <div role="status" className="flex items-center gap-2 text-caption text-text-3">
                      {t(history === 'partial' ? 'com_library.partial' : 'com_library.syncing')}
                      <Button variant="link" onClick={refresh}>
                        {t(history === 'partial' ? 'com_ui_retry' : 'com_library.refresh')}
                      </Button>
                    </div>
                  </td>
                </tr>
              )}
              {!list.isError && files.map((file) => {
                const date = format(new Date(file.modified_at), 'yyyy/MM/dd HH:mm');
                return (
                  <tr key={file.entry_id} className="border-b border-border-base text-text-2 hover:bg-fill-1 [&_td]:py-1.5 sm:[&_td]:px-2">
                    <td>
                      <div className="flex min-w-0 items-center gap-2 text-text-1 sm:text-body">
                        <span className="hidden shrink-0 sm:flex">
                          <KnowledgeFileArtwork name={file.name} parsed isFolder={false} iconClassName="size-5" />
                        </span>
                        <span title={file.name} className="break-all sm:truncate">{file.name}</span>
                      </div>
                    </td>
                    <td>{sourceLabel(file.source)}</td>
                    <td className="hidden lg:table-cell">{file.size_bytes == null ? '—' : formatBytes(file.size_bytes, 1, true)}</td>
                    <td>
                      <time dateTime={file.modified_at} title={date}>
                        <span className="hidden sm:inline">{date}</span>
                        <span className="sm:hidden">{date.slice(5, 10)}<br />{date.slice(11)}</span>
                      </time>
                    </td>
                    <td><LibraryActions key={file.revision} file={file} identity={identity} refresh={refresh} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {list.isLoading ? (
            <p role="status" className="py-12 text-center text-text-3">{t('com_list_loading')}</p>
          ) : list.isError ? (
            <div role="alert" className="py-12 text-center text-text-2">
              <p>{t(errorKey === 'com_library.failed' ? 'com_library.loadFailed' : errorKey)}</p>
              <Button className="mt-3" variant="outlined" color="default" onClick={refresh}>{t('com_ui_retry')}</Button>
            </div>
          ) : empty && (
            <LibraryEmpty source={source} searching={!!q}
              onClear={() => { setSearch(''); setSource('all'); }} />
          )}
        </div>
        <div className="mx-2 mt-4 flex min-h-8 shrink-0 flex-wrap items-center justify-end gap-2 text-caption text-text-3">
          {list.isSuccess && (
            <span className="mr-auto">{t(list.hasNextPage ? 'com_library.loaded' : 'com_library.count', { n: files.length })}</span>
          )}
          {list.isSuccess && list.hasNextPage && (
            <Button variant="link" disabled={list.isFetching} loading={list.isFetchingNextPage}
              onClick={() => void list.fetchNextPage()}>{t('com_library.loadMore')}</Button>
          )}
          <StorageUsage identity={identity} />
        </div>
      </section>
    </main>
  );
}
