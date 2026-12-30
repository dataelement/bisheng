import { Button } from '@bisheng/ui';
import { useEffect, useState } from 'react';
import { disconnectMcp, listMcpConnections, type McpConnection } from '~/api/mcp';
import useLocalize from '~/hooks/useLocalize';
import { useConfirm } from '~/Providers/ConfirmContext';

export function ConnectionsPane() {
  const t = useLocalize();
  const confirm = useConfirm();
  const [connections, setConnections] = useState<McpConnection[]>();
  const [busy, setBusy] = useState<number>();
  const [refresh, setRefresh] = useState(0);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setNotice('');
    setConnections(undefined);
    listMcpConnections(controller.signal).then(items => {
      if (!controller.signal.aborted) setConnections(items);
    }).catch(() => {
      if (!controller.signal.aborted) setNotice('shared:mcpPending.unavailable');
    });
    return () => controller.abort();
  }, [refresh]);

  const disconnect = async (item: McpConnection, trigger: HTMLButtonElement) => {
    const approved = await confirm({
      title: t('mcpConnections.confirm', { name: item.name }),
      description: t('mcpConnections.impact'),
      variant: 'destructive', trigger,
    });
    if (!approved || !trigger.isConnected) return;
    setBusy(item.tool_type_id);
    setNotice('');
    try {
      const { revoked } = await disconnectMcp(item.tool_type_id);
      setConnections(previous => previous?.map(row =>
        row.tool_type_id === item.tool_type_id ? { ...row, account: '', enterprise: '', status: 'disconnected' } : row));
      setNotice(revoked ? 'mcpConnections.disconnected' : 'mcpConnections.revokeManually');
    } catch {
      setNotice('shared:mcpPending.unavailable');
    } finally {
      setBusy(undefined);
    }
  };

  return <section className="space-y-3 text-body text-text-2">
    <p>{t('mcpConnections.description')}</p>
    {notice && <p role="status">{t(notice)}</p>}
    {!connections && !notice && <p role="status">{t('mcpConnections.loading')}</p>}
    {connections?.length === 0 && <p>{t('mcpConnections.empty')}</p>}
    {connections?.map(item => <div key={item.tool_type_id}
      className="flex flex-wrap items-center gap-3 rounded-xl border border-border-base p-4">
      <div className="min-w-0 flex-1 space-y-1 break-words">
        <h3 className="font-medium text-text-1">{item.name}</h3>
        <p>{[item.enterprise, item.account].filter(Boolean).join(' · ')}</p>
        <p className="text-body-sm">{t('mcpConnections.' + item.status)}</p>
      </div>
      {item.status !== 'disconnected' && <Button color="danger" variant="outlined"
        disabled={busy !== undefined} loading={busy === item.tool_type_id}
        onClick={event => void disconnect(item, event.currentTarget)}>
        {t('mcpConnections.disconnect')}
      </Button>}
    </div>)}
    <Button color="default" variant="outlined" disabled={busy !== undefined}
      onClick={() => setRefresh(value => value + 1)}>{t('shared:mcpPending.refresh')}</Button>
  </section>;
}
