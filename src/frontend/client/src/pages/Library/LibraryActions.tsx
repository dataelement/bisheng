import { Button, Dropdown, DropdownItem, DropdownSeparator, Modal, Tooltip } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { Outlined } from 'bisheng-icons';
import { useLayoutEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { v4 as uuid } from 'uuid';
import {
  copyLibraryItem, getLibraryDownload, getLibraryTask, removeLibraryItem,
  type CopyTask, type LibraryItem,
} from '~/api/library';
import { listUploadableSpacesApi } from '~/api/messageExport';
import { NotificationSeverity } from '~/common';
import { useLocalize } from '~/hooks';
import { useRefreshEffectiveQuota } from '~/hooks/useEffectiveQuota';
import { AddToKnowledgeModal, type AddToKnowledgeSelection } from '~/pages/Subscription/Article/AddToKnowledgeModal';
import { triggerUrlDownload } from '~/pages/knowledge/knowledgeUtils';
import { useToastContext } from '~/Providers';
import { libraryCopyLabel, libraryError } from './libraryFeedback';

interface LibraryActionsProps {
  file: LibraryItem;
  identity: string;
  refresh: () => void;
}

type Operation = 'download' | 'remove' | 'copy';

export function LibraryActions({ file, identity, refresh }: LibraryActionsProps) {
  const t = useLocalize();
  const navigate = useNavigate();
  const { showToast } = useToastContext();
  const refreshQuota = useRefreshEffectiveQuota();
  const [dialog, setDialog] = useState<'remove' | 'copy' | null>(null);
  const [busy, setBusy] = useState<Operation | null>(null);
  const pending = useRef<AbortController | null>(null);
  const requests = useRef(new Map<string, string>());
  const [task, setTask] = useState<CopyTask | null>(null);
  const isChat = file.source === 'chat';
  const canOpen = isChat && !!file.conversation_id && file.actions.includes('open_conversation');
  const canRemove = file.actions.includes(isChat ? 'hide' : 'remove');
  const canCopy = file.actions.includes('copy');
  const removeLabel = t(isChat ? 'com_library.hide' : 'com_library.remove');

  // A row is keyed by identity, entry and revision. Never deliver an old response after unmount.
  useLayoutEffect(() => () => pending.current?.abort(), []);

  const updateTask = (next: CopyTask) => {
    if (next.status === 'committed') void refreshQuota();
    setTask(next);
  };
  const processing = task?.status === 'copying' || task?.status === 'reconcile';
  const waiting = processing || task?.status === 'approving';
  const poll = useQuery({
    queryKey: ['library-task', identity, task?.task_id],
    queryFn: ({ signal }) => getLibraryTask(task!.task_id, signal),
    enabled: waiting,
    retry: false,
    cacheTime: 0,
    refetchInterval: (_, query) => query.state.status === 'error' ? false : processing ? 3000 : 30000,
    onSuccess: updateTask,
  });

  async function run(operation: Operation, selection?: AddToKnowledgeSelection) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    setBusy(operation);
    // Keep the key after uncertain network failures so a retry cannot create a second copy.
    const key = JSON.stringify([operation, selection?.knowledgeSpaceId, selection?.folderId]);
    const requestId = requests.current.get(key) ?? uuid();
    requests.current.set(key, requestId);
    try {
      if (operation === 'download') {
        const url = await getLibraryDownload(file, signal);
        if (!signal.aborted) triggerUrlDownload(url, file.name);
      } else if (operation === 'remove') {
        await removeLibraryItem(file, requestId, signal);
        if (signal.aborted) return;
        setDialog(null);
        if (!isChat) void refreshQuota();
        refresh();
      } else if (selection) {
        const result = await copyLibraryItem(file, {
          request_id: requestId, space_id: Number(selection.knowledgeSpaceId),
          parent_id: selection.folderId == null ? null : Number(selection.folderId),
        }, signal);
        if (!signal.aborted) updateTask(result);
      }
      requests.current.delete(key);
    } catch (error) {
      if (signal.aborted) return;
      const message = libraryError(error);
      showToast({ message: t(message), severity: NotificationSeverity.ERROR });
      if (message !== 'com_library.failed') {
        setDialog(null);
        refresh();
      }
    } finally {
      pending.current = null;
      if (!signal.aborted) setBusy(null);
    }
  }

  return (
    <>
      <div className="flex items-center justify-center gap-0.5">
        {file.actions.includes('download') && (
          <Tooltip content={t('com_ui_download')}>
            <Button variant="text" color="default" iconOnly loading={busy === 'download'}
              disabled={!!busy} aria-label={t('com_library.download', { name: file.name })}
              onClick={() => void run('download')}>
              <Outlined.Download />
            </Button>
          </Tooltip>
        )}
        {(canOpen || canCopy || canRemove) && (
          <Dropdown align="end" menu={<>
            {canOpen && (
              <DropdownItem icon={<Outlined.MessagePlus />} onSelect={() => {
                const route = file.conversation_kind === 'linsight' ? '/linsight/' : '/c/';
                navigate(route + encodeURIComponent(file.conversation_id!));
              }}>{t('com_library.open')}</DropdownItem>
            )}
            {canCopy && (
              <DropdownItem icon={<Outlined.AddToKnowledgeBase />} disabled={waiting}
                onSelect={() => setDialog('copy')}>{t('com_library.copy')}</DropdownItem>
            )}
            {canRemove && (canOpen || canCopy) && <DropdownSeparator />}
            {canRemove && (
              <DropdownItem danger icon={<Outlined.Delete />} onSelect={() => setDialog('remove')}>
                {removeLabel}
              </DropdownItem>
            )}
          </>}>
            <Button variant="text" color="default" iconOnly disabled={!!busy}
              loading={busy === 'copy'} aria-label={t('com_library.more', { name: file.name })}>
              <Outlined.More />
            </Button>
          </Dropdown>
        )}
      </div>
      {task && (
        <div role="status" className="text-center text-caption text-text-3">
          {poll.isError
            ? <button type="button" className="text-blue-500" onClick={() => void poll.refetch()}>{t('com_library.retryTask')}</button>
            : t(libraryCopyLabel(task))}
        </div>
      )}
      {canCopy && dialog === 'copy' && (
        <AddToKnowledgeModal open mode="channel_sync" dataSourceApi={listUploadableSpacesApi}
          onOpenChange={(open) => { if (!open) setDialog(null); }}
          onSyncSelect={(selection) => void run('copy', selection)} />
      )}
      {canRemove && dialog === 'remove' && (
        <Modal open size="small" title={removeLabel} closable={false} submitting={busy === 'remove'}
          onOpenChange={(open) => { if (!open) setDialog(null); }}
          footer={<>
            <Button color="default" variant="outlined" disabled={!!busy} onClick={() => setDialog(null)}>
              {t('com_ui_cancel')}
            </Button>
            <Button color="danger" loading={busy === 'remove'} onClick={() => void run('remove')}>
              {removeLabel}
            </Button>
          </>}>
          <p className="break-all text-body text-text-1">{file.name}</p>
          <p className="mt-2 text-body text-text-2">{t(isChat ? 'com_library.hideHint' : 'com_library.removeHint')}</p>
        </Modal>
      )}
    </>
  );
}
