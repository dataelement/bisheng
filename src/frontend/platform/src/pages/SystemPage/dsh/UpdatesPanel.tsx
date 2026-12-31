import { Button, Input, Modal, Segmented, Switch, Textarea, toast } from '@bisheng/ui';
import { notifyDshBrowserConfigChanged, type DshSource } from '@bisheng/api-client';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import React, { useEffect, useRef, useState } from 'react';
import { UploadCloud, Upload, X, CheckCircle2, AlertCircle, Info, Globe2, Server } from 'lucide-react';
import { readUpdates, saveUpdates, uploadBundle, removeBundle, publishBundle } from '@/controllers/API/dshUpdates';
import { display, release, link, Action, Contents, PlatformMark, type PackageView, type Row, type Kind } from './ReleasePackage';
import { inspectBundle, PreviewError } from './inspectBundle';
import './updates.css';

export function UpdatesPanel() {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ['dsh-admin-updates'],
    queryFn: ({ signal }) => readUpdates(signal),
    retry: false, cacheTime: 0, refetchOnWindowFocus: false,
  });
  const [dialog, setDialog] = useState<{ kind: Kind; revision: string; row?: Row; previous?: Row }>();
  const [next, setNext] = useState<DshSource>('local');
  const [form, setForm] = useState<PackageView>();
  const [file, setFile] = useState<File>();
  const [error, setError] = useState('');
  const [drag, setDrag] = useState(false);
  const [reading, setReading] = useState(false);
  const [busy, setBusy] = useState(false);
  const files = useRef<HTMLInputElement>(null);
  const inspection = useRef<AbortController>();
  useEffect(() => () => inspection.current?.abort(), []);
  const kind = dialog?.kind;
  const row = dialog?.row;
  const other = dialog?.previous;
  const state = query.data;
  if (!state)
    return query.isError ? (
      <Button onClick={() => query.refetch()}>
        {t('dsh.unavailable')} {t('desktopUpdate.retry')}
      </Button>
    ) : (
      <p>{t('dsh.loading')}</p>
    );
  const { source, auto_check: auto, revision, update_edition: edition } = state;
  const local = source === 'local';
  const custom = edition !== 'standard';
  const paused = custom && source === 'official';
  const rows = state.releases.map(release);
  const current = (pkg?: PackageView) => rows.find((r) => r.status === 'published' && r.os === pkg?.os && r.arch === pkg.arch);
  const active = current(form);
  const srcOptions = [
    { value: 'official', label: t('desktopUpdate.official'), icon: <Globe2 size={16} /> },
    { value: 'local', label: t('desktopUpdate.local'), icon: <Server size={16} /> },
  ];
  const titles = {
    success: t('desktopUpdate.success'),
    upload: t('desktopUpdate.uploadTitle'),
    publish: t('desktopUpdate.confirmPublish'),
    detail: t('desktopUpdate.detail'),
    remove: t('desktopUpdate.removeTitle'),
    switch: t('desktopUpdate.switchTitle'),
    copy: t('desktopUpdate.copyTitle'),
  };
  const defaultText = {
    switch: t('desktopUpdate.confirmSwitch'),
    upload: t('desktopUpdate.confirmUpload'),
    publish: t('desktopUpdate.confirmPublish'),
    remove: t('desktopUpdate.remove'),
  };
  const say = (message: string) => toast.show({ type: 'success', message });
  function clearFile() {
    setFile(undefined);
    setForm(undefined);
    setError('');
  }
  function close() {
    if (busy) return;
    inspection.current?.abort();
    setReading(false);
    setDrag(false);
    clearFile();
    setDialog(undefined);
  }
  function show(kind: Kind, row?: Row) {
    setError('');
    setDialog({ kind, revision, row, previous: current(row) });
  }
  async function pick(list: FileList | null) {
    if (reading || busy || !list?.length) return;
    clearFile();
    if (list.length !== 1 || !list[0].name.toLowerCase().endsWith('.zip')) return setError(t('desktopUpdate.selectZip'));
    const selected = list[0];
    if (selected.size > 4 * 1024 ** 3) return setError(t('desktopUpdate.tooLarge'));
    const controller = new AbortController();
    inspection.current = controller;
    setReading(true);
    try {
      const data = await inspectBundle(selected, edition, controller.signal);
      if (!controller.signal.aborted) {
        setForm(display(data));
        setFile(selected);
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof PreviewError ? t('desktopUpdate.' + e.key, { file: e.file }) : t('desktopUpdate.invalidBundle'));
    } finally {
      if (!controller.signal.aborted) setReading(false);
    }
  }
  async function confirm(reminder?: boolean) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      if (reminder !== undefined || kind === 'switch') {
        const chosen = reminder === undefined ? next : source;
        if (!chosen) return;
        await saveUpdates(chosen, reminder ?? auto, dialog?.revision ?? revision);
        say(
          reminder === undefined
            ? chosen === 'local'
              ? t('desktopUpdate.savedLocal')
              : t(custom ? 'desktopUpdate.customPaused' : 'desktopUpdate.savedOfficial')
            : reminder
              ? t('desktopUpdate.autoOn')
              : t('desktopUpdate.autoOff'),
        );
      } else if (kind === 'upload' && file && form) {
        await uploadBundle(file, form.note.trim());
        say(t('desktopUpdate.uploaded'));
      } else if (kind === 'remove' && row) {
        await removeBundle(row.id);
        say(t('desktopUpdate.removed'));
      } else if (kind === 'publish' && row && dialog) {
        const published = await publishBundle(row.id, other?.id ?? null, dialog.revision);
        setDialog({ kind: 'success', revision, row: release(published), previous: other });
      }
      if (kind !== 'publish') close();
      notifyDshBrowserConfigChanged();
      await query.refetch();
    } catch (e) {
      const refreshed = await query.refetch();
      if (kind === 'switch' || kind === 'publish') setDialog(undefined);
      setError(refreshed.data?.revision !== revision ? t('desktopUpdate.conflict') : e instanceof Error ? e.message : t('dsh.unavailable'));
    } finally {
      setBusy(false);
    }
  }
  async function copy(r: Row) {
    try {
      await navigator.clipboard.writeText(link(r));
      say(t('desktopUpdate.copied'));
    } catch {
      show('copy', r);
    }
  }
  const fileLabel = row && (
    <div className="fileline">
      <PlatformMark os={row.os} />
      <div className="min-w-0">
        <b className="filetext">{row.name}</b>
        <small>
          {row.os} · {row.arch}  {row.size}
        </small>
      </div>
    </div>
  );
  return (
    <div className="dsh-updates">
      <section className="divider">
        <h2>{t('desktopUpdate.title')}</h2>
        <div className="config">
          <div>
            <label id="source-label">{t('desktopUpdate.source')}</label>
            <Segmented
              block
              id="update-src"
              aria-labelledby="source-label"
              options={srcOptions}
              value={source ?? ''}
              disabled={busy}
              onChange={(v) => {
                if (v !== source && (v === 'local' || v === 'official')) {
                  setNext(v);
                  show('switch');
                }
              }}
            />
            <small>{!source ? t('desktopUpdate.none') : local ? t('desktopUpdate.localHelp') : t(custom ? 'desktopUpdate.customPaused' : 'desktopUpdate.officialHelp')}</small>
          </div>
          <div>
            <label htmlFor="auto">{t('desktopUpdate.auto')}</label>
            <div className="switchline">
              <Switch
                id="auto"
                aria-label={t('desktopUpdate.auto')}
                checked={!paused && auto}
                disabled={!source || paused || busy}
                onCheckedChange={(v) => confirm(v)}
              />
              <span>{!paused && auto ? t('desktopUpdate.enabled') : t('desktopUpdate.disabled')}</span>
            </div>
            {!paused && <small>{auto ? t('desktopUpdate.autoHelp') : t('desktopUpdate.manualHelp')}</small>}
          </div>
        </div>
      </section>
      {local ? (
        <section className="release">
          {' '}
          <div className="listinghead">
            <h2>{t('desktopUpdate.manage')}</h2>
            <Button icon={<Upload size={16} />} onClick={() => show('upload')}>
              {t('desktopUpdate.upload')}
            </Button>
          </div>
          <div className="tablewrap">
            <table>
              <thead>
                <tr>
                  <th>{t('desktopUpdate.name')}</th>
                  <th>{t('desktopUpdate.version')}</th>
                  <th>{t('desktopUpdate.target')}</th>
                  <th>{t('desktopUpdate.created')}</th>
                  <th>{t('desktopUpdate.status')}</th>
                  <th>{t('desktopUpdate.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const draft = r.status === 'draft',
                    online = r.status === 'published';
                  return (
                    <tr key={r.id}>
                      <td>
                        <button className="namecell" onClick={() => show('detail', r)} title={r.name}>
                          <PlatformMark os={r.os} />
                          <span>{r.name}</span>
                        </button>
                      </td>
                      <td>{r.ver}</td>
                      <td title={r.os + ' / ' + r.arch}>
                        {r.os} / {r.arch}
                      </td>
                      <td className="time" title={r.date}>
                        <span>{r.date.slice(0, 5)}</span>
                        {r.date.slice(5)}
                      </td>
                      <td>
                        <span className={'status ' + (draft ? 'draft' : online ? 'online' : 'past')}>
                          {t('desktopUpdate.' + r.status)}
                        </span>
                      </td>
                      <td>
                        <div className="actions">
                          {draft ? (
                            <>
                              <Action onClick={() => show('publish', r)}>{t('desktopUpdate.publish')}</Action>
                              <Action onClick={() => show('remove', r)} danger>
                                {t('desktopUpdate.remove')}
                              </Action>
                            </>
                          ) : (
                            <>
                              {online && <Action onClick={() => copy(r)}>{t('desktopUpdate.copy')}</Action>}
                              <Action onClick={() => show('detail', r)}>{t('desktopUpdate.details')}</Action>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="under">
            <Info size={14} />
            {t('desktopUpdate.visible')}
          </div>
        </section>
      ) : (
        source && (
          <div className="official">
            <Globe2 size={17} />
            <div>
              <b>{t(custom ? 'desktopUpdate.customPaused' : 'desktopUpdate.useOfficial')}</b>
              <p>{t(custom ? 'desktopUpdate.customResume' : 'desktopUpdate.officialNotice')}</p>
            </div>
          </div>
        )
      )}
      {!dialog && error && <p role="alert">{error}</p>}
      {kind && (
        <Modal
          className="dsh-updates"
          open={!!dialog}
          onOpenChange={(v) => {
            if (!v) close();
          }}
          size={['upload', 'detail', 'publish', 'copy', 'success'].includes(kind) ? 'medium' : 'small'}
          title={titles[kind] || t('desktopUpdate.title')}
          closeLabel={t('desktopUpdate.close')}
          maskClosable={kind !== 'upload'}
          footer={
            <>
              {kind === 'success' && row ? (
                <>
                  <Button variant="outlined" color="default" onClick={() => copy(row)}>
                    {t('desktopUpdate.copy')}
                  </Button>
                  <Button onClick={close}>{t('desktopUpdate.done')}</Button>
                </>
              ) : kind === 'detail' || kind === 'copy' ? (
                <>
                  <Button color="default" variant="outlined" onClick={close}>
                    {t('desktopUpdate.close')}
                  </Button>
                  {kind === 'detail' &&
                    row &&
                    (row.status === 'draft' ? (
                      <Button onClick={() => show('publish', row)}>{t('desktopUpdate.publish')}</Button>
                    ) : (
                      row.status === 'published' && <Button onClick={() => copy(row)}>{t('desktopUpdate.copy')}</Button>
                    ))}
                </>
              ) : (
                <>
                  <Button color="default" variant="outlined" onClick={close}>
                    {t('desktopUpdate.cancel')}
                  </Button>
                  <Button
                    loading={busy}
                    onClick={() => confirm()}
                    color={kind === 'remove' ? 'danger' : 'primary'}
                    disabled={kind === 'upload' && (reading || !form?.note.trim() || form.note.length > 500)}
                  >
                    {kind in defaultText && defaultText[kind as keyof typeof defaultText]}
                  </Button>
                </>
              )}
            </>
          }
        >
          {kind === 'switch' && (
            <div className="decision">
              <b>{next === 'official' ? t('desktopUpdate.toOfficial') : t('desktopUpdate.toLocal')}</b>
              <p>{next === 'official' ? t(custom ? 'desktopUpdate.customDecision' : 'desktopUpdate.officialDecision') : t('desktopUpdate.localDecision')}</p>
              <small>
                {custom && next === 'official' ? t('desktopUpdate.customReminder') : (
                  <>{t('desktopUpdate.keep')}{auto ? t('desktopUpdate.on') : t('desktopUpdate.off')}{t('desktopUpdate.effective')}</>
                )}
              </small>
            </div>
          )}
          {kind === 'remove' && (
            <>
              <p>{t('desktopUpdate.deleteNotice')}</p>
              {fileLabel}
            </>
          )}
          {kind === 'upload' && (
            <div className="uploadform">
              <div className="fieldtop">
                <label>
                  {t('desktopUpdate.bundle')}
                  <span className="required">*</span>
                </label>
              </div>
              <input
                type="file"
                accept=".zip"
                hidden
                ref={files}
                onChange={(e) => {
                  pick(e.target.files);
                  e.target.value = '';
                }}
              />
              {!form ? (
                <>
                  <button
                    disabled={reading}
                    className={'drop ' + (drag ? 'drag' : '')}
                    onClick={() => files.current?.click()}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDrag(true);
                    }}
                    onDragLeave={() => setDrag(false)}
                    onDrop={(e) => {
                      e.preventDefault();
                      setDrag(false);
                      pick(e.dataTransfer.files);
                    }}
                  >
                    <UploadCloud size={29} strokeWidth={1.6} />
                    {reading ? (
                      <span>{t('desktopUpdate.reading')}</span>
                    ) : (
                      <>
                        <span>
                          <em>{t('desktopUpdate.click')}</em> {t('desktopUpdate.drag')}
                        </span>
                        <small>{t('desktopUpdate.single')}</small>
                      </>
                    )}
                  </button>
                  <div className="format79">
                    <div>
                      <PlatformMark os="Windows" />
                      <span>Windows</span>
                      <span>{t('desktopUpdate.win')}</span>
                    </div>
                    <div>
                      <PlatformMark os="macOS" />
                      <span>macOS</span>
                      <span>{t('desktopUpdate.mac')}</span>
                    </div>
                  </div>
                  <small className="hint">{t('desktopUpdate.inspect')}</small>
                </>
              ) : (
                <>
                  <div className="fileline picked">
                    <PlatformMark os={form.os} />
                    <div className="min-w-0 flex-1">
                      <b className="filetext" title={form.name}>
                        {form.name}
                      </b>
                      <small>
                        {form.size} · {form.os} / {form.arch} · {form.ver}
                      </small>
                    </div>
                    <Action disabled={busy} onClick={() => files.current?.click()}>
                      {t('desktopUpdate.replace')}
                    </Action>
                    <button title={t('desktopUpdate.clear')} disabled={busy} onClick={clearFile}>
                      <X size={15} />
                    </button>
                  </div>
                  <Contents pkg={form} />
                  <div className="check79">
                      <CheckCircle2 size={15} />
                      {t('desktopUpdate.complete')}
                      <span>
                        {active ? t('desktopUpdate.current') + active.ver + ' → ' + form.ver : t('desktopUpdate.first') + form.ver}
                      </span>
                    </div>
                  <div className="fieldtop">
                    <label htmlFor="note">
                      {t('desktopUpdate.notes')}
                      <span className="required">*</span>
                    </label>
                    <small>{form.note.length} / 500</small>
                  </div>
                  <Textarea
                    rows={2}
                    id="note"
                    value={form.note}
                    disabled={busy}
                    placeholder={t('desktopUpdate.placeholder')}
                    maxLength={500}
                    onChange={(e) => {
                      setForm({ ...form, note: e.target.value });
                      setError('');
                    }}
                  />
                  <small className="hint">{t('desktopUpdate.draftHelp')}</small>
                </>
              )}
            </div>
          )}
          {kind === 'publish' && row && (
            <>
              <div className="version79">
                <PlatformMark os={row.os} />
                <div>
                  <b>
                    {row.os} / {row.arch}
                  </b>
                  <small>{state.update_edition}</small>
                </div>
                <div>
                  {other ? (
                    <>
                      {other.ver} <span>→</span>{' '}
                    </>
                  ) : (
                    <small>{t('desktopUpdate.first')}</small>
                  )}
                  <strong>{row.ver}</strong>
                </div>
              </div>
              <p className="release-note">{row.note}</p>
              <div className="summary">
                <span>{t('desktopUpdate.download')}</span>
                <p>
                  {t('desktopUpdate.offer')}
                  {row.ver}，{other ? t('desktopUpdate.same') : t('desktopUpdate.newLink')}
                </p>
                <span>{t('desktopUpdate.installed')}</span>
                <p>{auto ? t('desktopUpdate.notify') : t('desktopUpdate.manual')}</p>
              </div>
              <div className="notice">
                <Info size={16} />
                {other ? other.ver + t('desktopUpdate.archive') : ''}
                {t('desktopUpdate.other')}
              </div>
            </>
          )}
          {['detail', 'success'].includes(kind) && row && (
            <>
              {kind === 'success' ? (
                <div className="published79">
                  <CheckCircle2 size={22} />
                  <div>
                    <b>
                      {row.os} / {row.arch} {row.ver} {t('desktopUpdate.published')}
                    </b>
                    <small>{other?.ver ? other?.ver + t('desktopUpdate.archived') : t('desktopUpdate.generated')}</small>
                  </div>
                </div>
              ) : (
                fileLabel
              )}
              {kind === 'detail' && (
                <>
                  <div className="summary">
                    <span>{t('desktopUpdate.version')}</span>
                    <b>{row.ver}</b>
                    <span>{t('desktopUpdate.releaseStatus')}</span>
                    <span className={'status ' + (row.status === 'published' ? 'online' : row.status === 'draft' ? 'draft' : 'past')}>
                      {t('desktopUpdate.' + row.status)}
                    </span>
                    <span>{t('desktopUpdate.created')}</span>
                    <span>{row.date}</span>
                    {row.released && (
                      <>
                        <span>{t('desktopUpdate.publishedAt')}</span>
                        <span>{row.released}</span>
                      </>
                    )}
                    <span>{t('desktopUpdate.notes')}</span>
                    <p>{row.note}</p>
                  </div>
                  <Contents pkg={row} />
                </>
              )}
              {row.status === 'published' ? (
                <>
                  <div className="summary distribution79">
                    <span>{t('desktopUpdate.download')}</span>
                    <p>
                      {row.installer}
                      <small>
                        {t('desktopUpdate.both')}
                        {row.ver}。
                      </small>
                    </p>
                    <span>{t('desktopUpdate.link')}</span>
                    <code>
                      {link(row)
                        .split('/')
                        .map((part, i) => (
                          <React.Fragment key={i}>
                            {i > 0 ? '/' : ''}
                            <wbr />
                            {part}
                          </React.Fragment>
                        ))}
                    </code>
                    <span>{t('desktopUpdate.upgrade')}</span>
                    <p>
                      {row.meta} → {row.upgrade}
                      <small>{t('desktopUpdate.match')}</small>
                    </p>
                  </div>
                </>
              ) : (
                <div className="notice">
                  <Info size={16} />
                  {row.status === 'draft' ? t('desktopUpdate.unpublished') : t('desktopUpdate.old')}
                  {other ? t('desktopUpdate.latest') + other.ver + '。' : ''}
                </div>
              )}
            </>
          )}
          {kind === 'copy' && row && (
            <>
              <p>{t('desktopUpdate.select')}</p>
              <div className="mt-3">
                <Input readOnly value={link(row)} onFocus={(e) => e.target.select()} autoFocus />
              </div>
            </>
          )}
          {!!error && (
            <div role="alert" className="err">
              <AlertCircle size={16} />
              {error}
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
