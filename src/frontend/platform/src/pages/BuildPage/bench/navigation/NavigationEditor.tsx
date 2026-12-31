import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowUpRight, Building2, Check, GripVertical, Info, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { Button, Modal, Segmented } from '@bisheng/ui'
import { PermissionDialog } from '@/components/bs-comp/permission/PermissionDialog'
import { useResourceActions } from '@/components/bs-comp/permission/useResourceActions'
import {
  defaults,
  groups,
  keyOf,
  layoutKey,
  move,
  reordered,
  visible,
  type Entry,
  type Group,
  type Snapshot,
} from './layout'
import { candidates, changeLayout, readLayout, type Candidate, type Change } from './data'
import { Graphic, icons, Preview, useNavText } from './NavigationPreview'
import './navigation.css'

const permissionActions = ['manage_permission']
function belowCenter(event: React.DragEvent) {
  const { top, height } = event.currentTarget.getBoundingClientRect()
  return event.clientY >= top + height / 2
}

function Picker({
  rows,
  onAdd,
  disabled,
  close,
}: {
  rows: Entry[]
  onAdd: (rows: Entry[]) => void
  disabled: boolean
  close: () => void
}) {
  const { text } = useNavText()
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [page, setPage] = useState(1)
  const [picks, setPicks] = useState<Candidate[]>([])
  const [result, setResult] = useState<{ list: Candidate[]; total: number }>()
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let active = true
    setFailed(false)
    setResult(undefined)
    const timer = setTimeout(() => {
      void candidates(query, kind, page)
        .then((res) => {
          if (active) setResult(res)
        })
        .catch(() => {
          if (active) setFailed(true)
        })
    }, 200)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [query, kind, page, retry])

  return (
    <Modal
      open
      title={text('add')}
      closeLabel={text('close')}
      className="bsNav appChooser"
      submitting={disabled}
      onOpenChange={(open) => !open && close()}
      footer={
        <>
          <Button color="default" variant="outlined" onClick={close}>
            {text('cancel')}
          </Button>
          <Button
            disabled={disabled || !picks.length}
            onClick={() =>
              onAdd([
                ...rows,
                ...picks.map((app): Entry => ({
                  kind: app.kind,
                  id: app.id,
                  group: 'sidebar',
                  label: '',
                  icon: '',
                })),
              ])
            }
          >
            {text('addDraft')}
            {picks.length ? '（' + picks.length + '）' : ''}
          </Button>
        </>
      }
    >
      <div className="innerbody">
        <p className="muted">{text('chooseHint')}</p>
        <div className="filterBox">
          <Segmented
            aria-label={text('kind')}
            options={['all', 'hosted', 'external'].map((key) => ({ value: key, label: text(key) }))}
            value={kind || 'all'}
            onChange={(value) => {
              if (value) {
                setKind(value === 'all' ? '' : value)
                setPage(1)
              }
            }}
          />
          <input
            className="input"
            value={query}
            aria-label={text('search')}
            placeholder={text('search')}
            onChange={(e) => {
              setQuery(e.target.value)
              setPage(1)
            }}
          />
        </div>
        {failed ? (
          <Button onClick={() => setRetry((v) => v + 1)}>{text('refresh')}</Button>
        ) : !result ? (
          text('loading')
        ) : !result.total ? (
          <p className="muted">{text('none')}</p>
        ) : (
          result.list.map((app) => {
            const added = rows.some((row) => row.kind !== 'builtin' && row.id === app.id)
            const selected = picks.some((p) => p.id === app.id)
            return (
              <button
                key={app.id}
                type="button"
                className={'pickApp ' + (selected ? 'selected' : '')}
                disabled={added}
                aria-pressed={selected}
                onClick={() => setPicks(selected ? picks.filter((p) => p.id !== app.id) : [...picks, app])}
              >
                <Graphic row={{ ...app, icon: '', logo: app.icon }} size={25} />
                <div>
                  <b>{app.name}</b>
                  <p className="muted">{text(app.kind)}</p>
                </div>
                {added ? text('selected') : selected ? <Check size={18} /> : <Plus size={17} />}
              </button>
            )
          })
        )}
        {result && result.total > 20 && (
          <div className="spread">
            <Button variant="text" disabled={page === 1} onClick={() => setPage(page - 1)}>
              {text('prev')}
            </Button>
            <Button variant="text" disabled={page * 20 >= result.total} onClick={() => setPage(page + 1)}>
              {text('next')}
            </Button>
          </div>
        )}
      </div>
    </Modal>
  )
}

interface Props {
  tenantId: number
  multiTenant: boolean
}
export function NavigationEditor({ tenantId, multiTenant }: Props) {
  const { text, name, original } = useNavText()
  const [state, setState] = useState<Snapshot>()
  const [failed, setFailed] = useState(false)
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState(false)
  const [desktop, setDesktop] = useState(false)
  const [modal, setModal] = useState<
    'add' | 'edit' | 'publish' | 'inherit' | 'remove' | 'preview' | 'reset' | 'discard'
  >()
  const [editing, setEditing] = useState<Entry>()
  const [permission, setPermission] = useState<Entry>()
  const dragged = useRef<Entry>()
  const [target, setTarget] = useState<string>()
  const rows = state?.draft ?? state?.published
  const appIds = useMemo(() => (rows || []).filter((r) => r.kind !== 'builtin').map((e) => e.id), [rows])
  const { actions } = useResourceActions('app', appIds, permissionActions)
  useEffect(() => {
    let active = true
    setFailed(false)
    setState(undefined)
    void readLayout()
      .then((data) => {
        if (data.tenant_id !== tenantId) throw new Error('Tenant mismatch')
        if (active) setState(data)
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [tenantId, reload])
  const change = async (action: Change, next: Entry[] = []) => {
    if (!state || busy || failed) return
    setBusy(true)
    try {
      const data = await changeLayout(action, state.revision, next)
      if (data.tenant_id !== tenantId) throw new Error('Tenant mismatch')
      setState(data)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
      setModal(undefined)
    }
  }
  if (failed)
    return (
      <div role="alert" className="flex items-center gap-4 p-6">
        {text('failure')}
        <Button variant="outlined" onClick={() => setReload((v) => v + 1)}>
          {text('refresh')}
        </Button>
      </div>
    )
  if (!rows || !state || state.tenant_id !== tenantId)
    return (
      <div className="p-6" role="status">
        {text('loading')}
      </div>
    )
  const close = () => {
    if (!busy) setModal(undefined)
  }
  const save = (next: Entry[]) => {
    if (layoutKey(next) === layoutKey(rows)) return close()
    if (layoutKey(next) === layoutKey(state.published)) return void change('discard')
    void change('draft', next)
  }
  const drop = (group: Group, row?: Entry) => (e: React.DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    const source = dragged.current
    dragged.current = undefined
    setTarget(undefined)
    if (source && rows.includes(source) && source !== row)
      save(move(rows, source, group, row ?? rows.find((r) => r.group === group), !!row && belowCenter(e)))
  }
  const tabs = (
    <Segmented
      aria-label={text('platform')}
      options={['web', 'desktop'].map((key) => ({ value: key, label: text(key) }))}
      value={desktop ? 'desktop' : 'web'}
      onChange={(key) => {
        if (key) setDesktop(key === 'desktop')
      }}
    />
  )
  const list = visible(rows)
  const tenant = state.tenant_name || text('target') + ' · ' + tenantId
  const compare = modal === 'preview' || modal === 'publish' || modal === 'inherit'
  const proposed = modal === 'inherit' ? state.inherit_preview : rows
  const current = visible(state.published)
  const after = visible(proposed ?? [])
  const moved = compare ? reordered(current, after) : undefined
  const duplicate = editing && rows.some((r) => keyOf(r) !== keyOf(editing) && name(r) === name(editing))
  const confirm = () => {
    if (modal === 'publish' || modal === 'inherit' || modal === 'discard') void change(modal)
    else if (modal === 'reset') save(defaults(rows))
    else if (editing && modal === 'edit')
      save(rows.map((r) => (keyOf(r) === keyOf(editing) ? { ...editing, label: editing.label.trim() } : r)))
    else if (editing && modal === 'remove') save(rows.filter((r) => keyOf(r) !== keyOf(editing)))
  }
  return (
    <div className="bsNav navWork h-full overflow-auto">
      <header className="pagehead">
        <div>
          <div className="row">
            <h2>{text('title')}</h2>
            <span className={'navStatus ' + (state.draft ? 'draft' : '')}>{text(state.draft ? 'draft' : 'live')}</span>
          </div>
          <p>{text('hint')}</p>
        </div>
        <div className="row controls">
          <Button color="default" variant="outlined" disabled={busy} onClick={() => setModal('reset')}>
            <RotateCcw size={16} />
            {text('reset')}
          </Button>
          <Button color="default" variant="outlined" disabled={busy} onClick={() => setModal('add')}>
            <Plus size={16} />
            {text('add')}
          </Button>
          <Button disabled={busy || !state.draft} onClick={() => setModal('publish')}>
            {text('publish')}
          </Button>
        </div>
      </header>
      {multiTenant && (
        <div className="tenantInfo">
          <Building2 size={16} />
          <b>{tenant}</b>
          <span>{text(state.inherited ? 'inherited' : 'local')}</span>
          {tenantId !== 1 && !state.inherited && (
            <button className="link" disabled={busy} onClick={() => setModal('inherit')}>
              {text('inherit')}
            </button>
          )}
        </div>
      )}
      <div className="split">
        <main className="tablearea">
          {groups.map((group, pos) => {
            const entries = rows.filter((e) => e.group === group)
            return (
              <section
                key={group}
                aria-label={text(group)}
                className={
                  'gridtab ' + (!entries.length ? 'emptyGroup ' : '') + (target === group ? 'groupHover' : '')
                }
                onDragOver={(e) => {
                  if (dragged.current) {
                    e.preventDefault()
                    setTarget(group)
                  }
                }}
                onDragLeave={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setTarget(undefined)
                }}
                onDrop={drop(group)}
              >
                <div className="groupTitle">
                  <strong>{text(group)}</strong>
                  <small>
                    {entries.length} {text('items')}
                  </small>
                  {!entries.length && (
                    <small className="groupHint">{text(group === 'hidden' ? 'emptyHidden' : 'empty')}</small>
                  )}
                </div>
                {entries.map((row, i) => (
                  <div
                    key={keyOf(row)}
                    draggable={!busy}
                    onDragStart={(e) => {
                      dragged.current = row
                      e.dataTransfer.setData('text/plain', keyOf(row))
                      e.dataTransfer.effectAllowed = 'move'
                    }}
                    onDragEnd={() => {
                      dragged.current = undefined
                      setTarget(undefined)
                    }}
                    onDragOver={(e) => {
                      if (!dragged.current) return
                      e.preventDefault()
                      e.stopPropagation()
                      setTarget(keyOf(row) + (belowCenter(e) ? ':after' : ':before'))
                    }}
                    onDrop={drop(group, row)}
                    className={
                      'gridrow ' +
                      (group === 'hidden' || row.online === false ? 'isoff ' : '') +
                      (target === keyOf(row) + ':before'
                        ? 'over'
                        : target === keyOf(row) + ':after'
                          ? 'dropAfter'
                          : '')
                    }
                  >
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={text('drag') + ' ' + name(row)}
                      title={text('hint')}
                      className="handle"
                      onKeyDown={(e) => {
                        if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return
                        e.preventDefault()
                        const dir = e.key === 'ArrowUp' ? -1 : 1
                        const adjacent = groups[pos + dir]
                        if (entries[i + dir]) save(move(rows, row, group, entries[i + dir], dir > 0))
                        else if (adjacent)
                          save(
                            move(rows, row, adjacent, dir > 0 ? rows.find((r) => r.group === adjacent) : undefined),
                          )
                      }}
                    >
                      <GripVertical size={17} />
                    </button>
                    <div className="row labelcol">
                      <Graphic row={row} />
                      <div>
                        <b title={name(row)}>{name(row)}</b>
                        <small>
                          {text(row.kind)}
                          {name(row) !== original(row) && ' · ' + original(row)}
                          {row.online === false && <span className="downTag">{text('offline')}</span>}
                        </small>
                      </div>
                    </div>
                    {row.kind !== 'builtin' && actions[row.id]?.includes('manage_permission') && (
                      <button className="scope" disabled={busy} onClick={() => setPermission(row)}>
                        {text('permission')}
                        <ArrowUpRight size={13} />
                      </button>
                    )}
                    <div className="row actions">
                      <button
                        className="link"
                        disabled={busy}
                        aria-label={text('edit') + name(row)}
                        onClick={() => {
                          setEditing(row)
                          setModal('edit')
                        }}
                      >
                        {text('edit')}
                      </button>
                      {row.kind !== 'builtin' && (
                        <button
                          className="btn-icon"
                          disabled={busy}
                          aria-label={text('remove') + name(row)}
                          onClick={() => {
                            setEditing(row)
                            setModal('remove')
                          }}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </section>
            )
          })}
          <div className="under">
            <span>{text('total').replace('{n}', String(rows.length)).replace('{m}', String(list.length))}</span>
            {state.draft && (
              <button className="link" disabled={busy} onClick={() => setModal('discard')}>
                {text('undo')}
              </button>
            )}
          </div>
          <div className="hintline">
            <Info size={15} />
            <div>{text('note')}</div>
          </div>
        </main>
        <aside className="preview">
          <div className="previewtitle">
            <strong>{text('preview')}</strong>
            {tabs}
          </div>
          <p className="previewDescription">{text('compare')}</p>
          <Preview entries={list} desktop={desktop} />
          <button className="link fullLink" onClick={() => setModal('preview')}>
            {text('previewTitle')}
            <ArrowUpRight size={14} />
          </button>
        </aside>
      </div>
      {permission && (
        <PermissionDialog
          open
          onOpenChange={(open) => {
            if (!open) setPermission(undefined)
          }}
          resourceType="app"
          resourceId={permission.id}
          resourceName={permission.name || permission.label}
        />
      )}
      {modal === 'add' && <Picker rows={rows} onAdd={save} disabled={busy} close={close} />}
      {modal && modal !== 'add' && (
        <Modal
          open
          size={compare ? 'large' : 'medium'}
          submitting={busy}
          className={'bsNav ' + (compare ? 'publishDialog' : '')}
          title={text(modal + 'Title').replace('{name}', editing ? name(editing) : '')}
          closeLabel={text('close')}
          onOpenChange={(open) => !open && close()}
          footer={
            <>
              <Button color="default" variant="outlined" disabled={busy} onClick={close}>
                {text(modal === 'preview' ? 'closePreview' : 'cancel')}
              </Button>
              {modal !== 'preview' && (
                <Button disabled={busy || (modal === 'edit' && duplicate) || !proposed} onClick={confirm}>
                  {text(modal === 'edit' ? 'save' : modal === 'publish' ? 'confirm' : modal + 'Action')}
                </Button>
              )}
            </>
          }
        >
          <div className="innerbody">
            {compare && proposed && (
              <div className="releasePreview">
                <div className="spread previewTools">
                  <strong>{multiTenant ? tenant : text('enterprise')}</strong>
                  {tabs}
                </div>
                <div className="releaseColumns">
                  <Preview entries={current} compare={proposed} desktop={desktop} moved={moved} />
                  <Preview entries={after} compare={state.published} desktop={desktop} moved={moved} after />
                </div>
                <p className="muted releaseNote">{text(modal === 'publish' ? 'publishNote' : 'compare')}</p>
                {multiTenant && (
                  <p className="muted">
                    {text(modal === 'inherit' ? 'warning' : tenantId === 1 ? 'rootNote' : 'childNote')}
                  </p>
                )}
              </div>
            )}
            {compare && !proposed && <p role="alert">{text('failure')}</p>}
            {modal === 'edit' && editing && (
              <>
                <div className="row navRef">
                  <Graphic row={editing} />
                  <div>
                    <b>{name(editing)}</b>
                    <p className="muted">
                      {text(editing.kind)} · {original(editing)}
                    </p>
                  </div>
                </div>
                <label className="field" htmlFor="entryname">
                  {text('alias')}
                </label>
                <input
                  id="entryname"
                  className="input"
                  maxLength={10}
                  placeholder={original(editing)}
                  value={editing.label}
                  onChange={(e) => setEditing({ ...editing, label: e.target.value })}
                />
                <p className={duplicate ? 'nameError' : 'muted'}>{text(duplicate ? 'duplicate' : 'aliasHint')}</p>
                <div className="spread field">
                  {text('icon')}
                  <button className="link" onClick={() => setEditing({ ...editing, icon: '' })}>
                    {text('original')}
                  </button>
                </div>
                <div className="iconrow">
                  {Object.keys(icons).map((key, index) => (
                    <button
                      key={key}
                      aria-label={text('icon') + ' ' + (index + 1)}
                      aria-pressed={editing.icon === key}
                      className={editing.icon === key ? 'current' : ''}
                      onClick={() => setEditing({ ...editing, icon: key })}
                    >
                      <Graphic plain row={{ ...editing, icon: key }} />
                    </button>
                  ))}
                </div>
                <p className="muted mt-3">
                  {text(
                    editing.kind === 'builtin' && ['knowledge_space', 'subscription', 'apps'].includes(editing.id)
                      ? 'editBuiltIn'
                      : 'editHint',
                  )}
                </p>
              </>
            )}
            {!compare && modal !== 'edit' && <p>{text(modal + 'Hint')}</p>}
          </div>
        </Modal>
      )}
    </div>
  )
}
