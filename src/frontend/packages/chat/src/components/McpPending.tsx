import { Button } from '@bisheng/ui';
import { useCallback, useEffect, useRef, useState } from 'react';

export type McpRequest = {
  id: string;
  chat_id: string;
  service_name: string;
  tool_name: string;
  purpose: string;
  scopes: string[];
  additional_scopes?: string[];
  status: 'connect' | 'connected' | 'confirm' | 'running' | 'completed' | 'unknown' | 'failed' | 'cancelled' | 'expired';
  company?: string;
  account?: string;
  arguments?: Record<string, unknown>;
  message?: string;
  result?: string;
};

export type McpActions = {
  list: (chatId: string, signal: AbortSignal) => Promise<McpRequest[]>;
  authorize: (id: string) => Promise<{ authorization_url: string }>;
  resume: (id: string, confirmWrite: boolean) => Promise<McpRequest>;
  cancel: (id: string) => Promise<McpRequest>;
};

interface McpPendingProps {
  actions: McpActions;
  chatId: string;
  active: boolean;
  translate: (key: string) => string;
}

// Open on the click so popup blockers won't intercept a delayed redirect.
// Never put the signed redirect into the originating page's DOM or history.
export async function openMcpAuthorization(start: () => Promise<{ authorization_url: string }>, signal?: AbortSignal) {
  if (signal?.aborted) return false;
  const tab = window.open('about:blank', '_blank');
  if (!tab) return false;
  const close = () => tab.close();
  signal?.addEventListener('abort', close, { once: true });
  try {
    tab.opener = null;
    const url = new URL((await start()).authorization_url);
    if (signal?.aborted) return false;
    if (tab.closed || url.protocol !== 'https:' || url.username || url.password) {
      tab.close();
      return false;
    }
    tab.location.replace(url.href);
    return true;
  } catch (error) {
    tab.close();
    throw error;
  } finally {
    signal?.removeEventListener('abort', close);
  }
}

export function McpPending(props: McpPendingProps) {
  if (!props.chatId || props.chatId === 'new') return null;
  return <ConversationRequests key={props.chatId} {...props} />;
}

function ConversationRequests({ actions, chatId, active, translate: t }: McpPendingProps) {
  const [requests, setRequests] = useState<McpRequest[]>([]);
  const [busy, setBusy] = useState('');
  const [warning, setWarning] = useState('');
  const actionLock = useRef(false);
  const authorization = useRef<AbortController>();
  useEffect(() => () => authorization.current?.abort(), []);
  const reading = useRef<AbortController>();
  const [refresh, setRefresh] = useState(0);
  const reload = useCallback(() => setRefresh(value => value + 1), []);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let hadRequests = false;
    const controller = new AbortController();
    reading.current = controller;
    const read = async () => {
      if (actionLock.current || document.hidden) return;
      let polling = active;
      try {
        const data = await actions.list(chatId, controller.signal);
        if (controller.signal.aborted) return;
        // The backend lists oldest first. New actions must stay visible above finished cards.
        const mine = data.filter(item => item.chat_id === chatId).reverse();
        hadRequests = mine.length > 0;
        setWarning(value => value === 'shared:mcpPending.unavailable' ? '' : value);
        setRequests(mine);
        polling ||= mine.some(item => ['connect', 'connected', 'confirm', 'running'].includes(item.status));
      } catch {
        if (controller.signal.aborted) return;
        // No stale results or actions while the current session cannot be checked.
        setRequests([]);
        if (refresh || active || hadRequests) setWarning('shared:mcpPending.unavailable');
      }
      if (polling) timer = setTimeout(read, 3500);
    };
    void read();
    window.addEventListener('focus', reload);
    document.addEventListener('visibilitychange', reload);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener('focus', reload);
      document.removeEventListener('visibilitychange', reload);
    };
  }, [actions, active, chatId, refresh, reload]);

  const act = async (item: McpRequest, cancel = false) => {
    if (actionLock.current) return;
    actionLock.current = true;
    reading.current?.abort();
    setBusy(item.id);
    setWarning('');
    try {
      if (!cancel && item.status === 'connect') {
        authorization.current = new AbortController();
        if (!await openMcpAuthorization(() => actions.authorize(item.id), authorization.current.signal)) {
          setWarning('shared:mcpPending.popup');
        }
        return;
      }
      const updated = cancel ? await actions.cancel(item.id) : await actions.resume(item.id, item.status === 'confirm');
      if (updated.chat_id === chatId && updated.id === item.id) {
        setRequests(previous => previous.map(row => row.id === item.id ? updated : row));
      }
    } catch {
      setWarning(!cancel && item.status !== 'connect' ? 'shared:mcpPending.checkResult' : 'shared:mcpPending.unavailable');
    } finally {
      actionLock.current = false;
      setBusy('');
      reload();
    }
  };

  if (!requests.length && !warning) return null;
  return <div className="mx-auto max-h-[36vh] w-full space-y-2 overflow-y-auto px-3 py-2 text-body-sm text-text-2">
    {warning && <div role="alert" className="flex items-center justify-between gap-2">
      {t(warning)}
      <Button size="small" color="default" variant="outlined" onClick={() => { setWarning(''); reload(); }}>
        {t('shared:mcpPending.refresh')}
      </Button>
    </div>}
    {requests.map(item => {
      const connect = item.status === 'connect';
      const confirm = item.status === 'confirm';
      const connected = item.status === 'connected';
      return <section key={item.id} className="space-y-2 break-words rounded-xl border border-border-base bg-bg-page p-3">
        <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-text-1">
          <span>{item.service_name} · {item.tool_name}</span>
          <span role="status">{t('shared:mcpPending.' + item.status)}</span>
        </div>
        {item.purpose && <p>{item.purpose}</p>}
        {!!item.scopes?.length && <p>{t('shared:mcpPending.scopes')} · {item.scopes.join(', ')}</p>}
        {connect && !!item.additional_scopes?.length &&
          <p className="font-medium">{t('shared:mcpPending.additionalScopes')} · {item.additional_scopes.join(', ')}</p>}
        {item.account && <p>{[item.company, item.account].filter(Boolean).join(' · ')}</p>}
        {connect && <p>{t('shared:mcpPending.personal')}</p>}
        {confirm && <pre className="whitespace-pre-wrap break-all rounded-lg bg-fill-1 p-2">{JSON.stringify(item.arguments, null, 2)}</pre>}
        {item.message && <p>{item.message}</p>}
        {item.result && <div className="whitespace-pre-wrap">{item.result}</div>}
        {(connect || connected || confirm) && <div className="flex flex-wrap gap-2">
          <Button size="small" disabled={!!busy || (confirm && !item.arguments)} loading={busy === item.id}
            onClick={() => void act(item)}>
            {t(connect ? 'shared:mcpPending.authorize' : confirm ? 'shared:mcpPending.submit' : 'shared:mcpPending.continue')}
          </Button>
          <Button size="small" disabled={!!busy} variant="outlined" color="default" onClick={() => void act(item, true)}>
            {t(connected ? 'shared:mcpPending.later' : 'shared:mcpPending.cancel')}
          </Button>
        </div>}
      </section>;
    })}
  </div>;
}
