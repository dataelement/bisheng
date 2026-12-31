import { useState } from 'react';
import { Button, Input, Switch, Tag } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { CheckCircle2, Play } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '~/components/ui/Dialog';
import { useLocalize } from '~/hooks';
import { runCapabilityTrial, type CapabilityResult, type CapabilityTool } from '~/api/capabilities';
import { cn } from '~/utils';
import type { LocalizedToolGroup } from './catalog';

function ToolTrial({ tool, disabled }: { tool: CapabilityTool; disabled: boolean }) {
  const localize = useLocalize();
  const t = (key: string) => localize(`com_capability_center.${key}`);
  const [args, setArgs] = useState(tool.trial?.arguments ?? {});
  const [result, setResult] = useState<CapabilityResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const handleRun = async () => {
    if (busy || disabled) return;
    setBusy(true); setFailed(false); setResult(null);
    try { setResult(await runCapabilityTrial(tool.id, args)); }
    catch { setFailed(true); }
    finally { setBusy(false); }
  };
  return <div className="mt-3 space-y-3">
    <section className="space-y-4 rounded-lg border border-border-base bg-fill-1 p-4">
      <div><h4 className="text-body font-medium text-text-1">{t('try_title')}</h4><p className="mt-1 text-caption text-text-3">{t(tool.demo ? 'demo_explanation' : 'live_explanation')}</p></div>
      {Object.entries(args).map(([name, value]) => <label key={name} className="block space-y-2">
        <span className="text-body-sm text-text-2">{t(`field_${name}`)}</span>
        <Input value={value} onChange={event => setArgs(current => ({ ...current, [name]: event.target.value }))} disabled={busy} />
      </label>)}
      <Button size="medium" loading={busy} disabled={disabled} onClick={handleRun} icon={<Play className="size-4" />}>{t('run')}</Button>
    </section>
    {failed && <p role="alert" className="text-body-sm text-danger">{t('trial_failed')}</p>}
    {result && <section aria-live="polite" className="space-y-3">
      <div className="flex items-center gap-2 text-body-sm text-success"><CheckCircle2 className="size-4" />{t('success')}<span className="ml-auto text-caption text-text-3">{result.elapsed_ms} ms</span></div>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border-base bg-fill-1 p-4 font-mono text-caption leading-relaxed text-text-1">{JSON.stringify(result.result, null, 2)}</pre>
      <p className="text-caption text-text-3">{t('audit_hint')}</p>
    </section>}
  </div>;
}

interface CapabilityDetailProps {
  group: LocalizedToolGroup;
  saving: boolean;
  saveFailed: boolean;
  onToggle: (enabled: boolean) => void;
  onClose: () => void;
}

/** One tool group: its switch, then what it contains. Single tools have no switch (F030). */
export function CapabilityDetail({ group, saving, saveFailed, onToggle, onClose }: CapabilityDetailProps) {
  const localize = useLocalize();
  const t = (key: string) => localize(`com_capability_center.${key}`);
  const enabled = group.availability_enabled;
  // The row that opened this dialog is not a Radix trigger, so focus is returned to it here.
  const [opener] = useState(() => document.activeElement);
  const several = group.tools.length > 1;
  // Only a user who switched single tools before group switches existed can see this.
  const partly = enabled && group.tools.some(tool => !tool.opened);
  const trial = (tool: CapabilityTool) => tool.trial && <ToolTrial tool={tool} disabled={!tool.opened || saving} />;
  const description = group.description || (several ? '' : group.tools[0]?.description);
  return <Dialog open onOpenChange={next => { if (!next) onClose(); }}>
    <DialogContent close={false} onCloseAutoFocus={() => { if (opener instanceof HTMLElement) opener.focus(); }} aria-describedby={description ? undefined : ''}
      className="flex max-h-[min(80dvh,600px)] w-[calc(100%-32px)] max-w-[600px] flex-col gap-0 overflow-hidden rounded-2xl border-border-base bg-white p-0 sm:rounded-2xl max-[575px]:h-dvh max-[575px]:max-h-dvh max-[575px]:w-full max-[575px]:rounded-none">
      <header className="flex h-14 shrink-0 items-center justify-between gap-4 px-4">
        <DialogTitle className="min-w-0 truncate text-h4 font-medium text-text-1" title={group.name}>{group.name}</DialogTitle>
        <button type="button" aria-label={t('close')} onClick={onClose}
          className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-2 outline-none transition-colors hover:bg-fill-2 focus-visible:bg-fill-2">
          <Outlined.Close className="size-4" />
        </button>
      </header>
      <div className="scrollbar-os min-h-0 overflow-y-auto px-4 pb-4">
        {description && <DialogDescription className="whitespace-pre-wrap break-words text-body leading-relaxed text-text-2">{description}</DialogDescription>}
        <div className={cn('flex items-center justify-between gap-4 border-y-[0.5px] border-border-base py-3', description && 'mt-4')}>
          <label htmlFor="capability-availability" className="text-body text-text-1">{t('allow_in_chat')}</label>
          <Switch id="capability-availability" size="small" checked={enabled} loading={saving} disabled={saving} onCheckedChange={onToggle} aria-label={t('allow_in_chat')} />
        </div>
        {saveFailed && <p role="alert" className="mt-3 text-body-sm text-danger">{t('availability_failed')}</p>}
        {several ? <section>
          <h3 className="mt-5 text-body-sm font-medium text-text-1">{t('included_tools')}</h3>
          {partly && <p className="mt-1 text-caption text-text-3">{t('partly_opened_hint')}</p>}
          <ul>{group.tools.map(tool => <li key={tool.id} className="border-b-[0.5px] border-border-base py-2.5 last:border-b-0">
            <div className="flex min-w-0 items-center gap-2">
              <span className={cn('min-w-0 break-words text-body', partly && !tool.opened ? 'text-text-3' : 'text-text-1')}>{tool.name}</span>
              {partly && !tool.opened && <Tag size="small" className="shrink-0">{t('not_opened')}</Tag>}
            </div>
            {tool.description && <p className="break-words text-caption text-text-3">{tool.description}</p>}
            {trial(tool)}
          </li>)}</ul>
        </section> : group.tools.map(tool => <div key={tool.id}>{trial(tool)}</div>)}
      </div>
    </DialogContent>
  </Dialog>;
}
