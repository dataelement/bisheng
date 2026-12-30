import { openMcpAuthorization } from '@bisheng/chat/mcp';
import { Button, Checkbox, Input, PasswordInput, toast } from '@bisheng/ui';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { bsConfirm } from '@/components/bs-ui/alertDialog/useConfirm';
import {
    discoverMcp, getMcpDraft, listMcpDrafts, previewMcp, publishMcp, saveMcpDraft,
    type McpDraft, type McpDraftInput,
} from '@/controllers/API/mcp';
import { showApiError } from '@/controllers/request';

interface McpOAuthEditorProps {
    versionId?: string;
    toolId?: number;
    name: string;
    onPublished: () => void;
}

export function isMcpServiceUrl(value: string) {
    try {
        const target = new URL(value);
        return target.protocol === 'https:' && !target.username && !target.password &&
            value.startsWith('https://') && !/[?#\s\\]/.test(value);
    } catch {
        return false;
    }
}

export function McpImpact({ apps }: { apps: string[] }) {
    const { t } = useTranslation();
    return <span className="block break-words">
        {t('mcpEditor.impact')}
        <span className="mt-2 block">{t('mcpEditor.apps')} · {apps.join(', ') || t('mcpEditor.none')}</span>
    </span>;
}

function toggle(values: string[], value: string) {
    return values.includes(value) ? values.filter(item => item !== value) : [...values, value];
}

const stages = ['discover', 'authorize', 'identity', 'catalog'] as const;
function Verification({ draft }: { draft: McpDraft }) {
    const { t } = useTranslation();
    const failed = draft.status === 'failed';
    return <div className="space-y-2 rounded-lg bg-fill-1 p-3 text-body-sm text-text-2" role="status">
        <div className="flex flex-wrap gap-x-4 gap-y-2">
            {stages.map((stage, index) => {
                const done = ['verified', 'published'].includes(draft.status) ||
                    index < stages.findIndex(key => key === draft.stage) ||
                    (index === 0 && ['discovered', 'authorizing'].includes(draft.status));
                const state = failed && draft.stage === stage ? 'failed' : done ? 'passed' : 'waiting';
                return <span key={stage}>{t('mcpEditor.' + stage)} · {t('mcpEditor.' + state)}</span>;
            })}
        </div>
        {failed && <p>{t('mcpEditor.check.' + draft.stage)}</p>}
        {draft.status === 'authorizing' && <p>{t('mcpEditor.authorizing')}</p>}
        {draft.status === 'published' && <p>{t('mcpEditor.published')}</p>}
        {draft.account && <p>{draft.enterprise} · {draft.account}</p>}
    </div>;
}

export function McpOAuthEditor({ versionId, toolId, name, onPublished }: McpOAuthEditorProps) {
    const { t } = useTranslation();
    const [drafts, setDrafts] = useState<McpDraft[]>([]);
    const [draft, setDraft] = useState<McpDraft>();
    const [form, setForm] = useState<McpDraftInput>({ name, url: '', purpose: '', scopes: [], tool_type_id: toolId });
    const [dirty, setDirty] = useState(false);
    const [tools, setTools] = useState<string[]>([]);
    const [busy, setBusy] = useState(true);
    const [initError, setInitError] = useState(false);
    const [attempt, setAttempt] = useState(0);
    const scope = useRef<AbortController>();
    const guard = useRef(false);
    const validUrl = isMcpServiceUrl(form.url.trim());
    const unchangedUrl = draft?.url === form.url.trim();
    const valid = !!form.name.trim() && validUrl;
    const verified = draft?.status === 'verified' && !dirty;

    function load(value: McpDraft) {
        setDraft(value);
        setForm({
            id: value.id, name: value.name, url: value.url, purpose: value.purpose,
            client_id: value.client_id, scopes: value.scopes, tool_type_id: value.tool_type_id ?? undefined,
        });
        setTools([]);
        setDirty(false);
    }

    useEffect(() => {
        const controller = new AbortController();
        scope.current = controller;
        setBusy(true);
        setInitError(false);
        Promise.all([listMcpDrafts(), versionId ? getMcpDraft(versionId) : undefined]).then(([items, published]) => {
            if (controller.signal.aborted) return;
            setDrafts(items.filter(item => item.status !== 'published' && (item.tool_type_id ?? undefined) === toolId));
            if (published) load(published);
        }).catch(error => {
            if (!controller.signal.aborted) { setInitError(true); showApiError(error); }
        }).finally(() => {
            if (!controller.signal.aborted) setBusy(false);
        });
        return () => controller.abort();
    }, [versionId, toolId, attempt]);

    useEffect(() => {
        if (busy || dirty || draft?.status !== 'authorizing') return;
        let stopped = false;
        let timer: ReturnType<typeof setTimeout>;
        const poll = async () => {
            if (document.hidden) return;
            try {
                const current = await getMcpDraft(draft.id);
                if (stopped) return;
                if (current.status !== 'authorizing') load(current);
                else timer = setTimeout(poll, 3000);
            } catch (error) {
                if (!stopped) showApiError(error);
            }
        };
        const resume = () => { clearTimeout(timer); void poll(); };
        timer = setTimeout(poll, 2500);
        document.addEventListener('visibilitychange', resume);
        return () => { stopped = true; clearTimeout(timer); document.removeEventListener('visibilitychange', resume); };
    }, [busy, dirty, draft]);

    function edit(patch: Partial<McpDraftInput>) {
        setDirty(true);
        setTools([]);
        setForm(previous => ({ ...previous, ...patch }));
    }

    async function run(action: () => Promise<void>) {
        if (guard.current) return;
        guard.current = true;
        setBusy(true);
        try {
            await action();
        } catch (error) {
            if (!scope.current?.signal.aborted) showApiError(error);
        } finally {
            guard.current = false;
            setBusy(false);
        }
    }

    async function save() {
        if (draft && draft.status !== 'published' && !dirty) return draft;
        const saved = await saveMcpDraft({
            ...form, name: form.name.trim(), url: form.url.trim(), purpose: form.purpose.trim(),
            client_id: form.client_id?.trim(), client_secret: form.client_secret || undefined,
        });
        load(saved);
        setDrafts(items => [saved, ...items.filter(item => item.id !== saved.id)]);
        return saved;
    }

    async function discover() {
        const saved = await save();
        if (scope.current?.signal.aborted) return;
        try {
            load(await discoverMcp(saved.id));
        } catch (error) {
            load(await getMcpDraft(saved.id));
            throw error;
        }
    }

    async function preview() {
        const opened = await openMcpAuthorization(async () => {
            const saved = await save();
            if (scope.current?.signal.aborted) throw new Error();
            setDraft({ ...saved, status: 'authorizing', stage: 'authorize', account: '', tools: [] });
            setTools([]);
            try {
                return await previewMcp(saved.id);
            } catch (error) {
                load(await getMcpDraft(saved.id));
                throw error;
            }
        }, scope.current?.signal);
        if (!opened && !scope.current?.signal.aborted) toast.show({ type: 'warning', message: t('shared:mcpPending.popup') });
    }

    function publish() {
        if (!verified || !tools.length) return;
        bsConfirm({
            title: t('mcpEditor.enable'), okTxt: t('mcpEditor.enable'),
            desc: <><span className="mb-2 block break-words">{tools.join(', ')}</span>
                <McpImpact apps={draft.affected_apps} /></>,
            signal: scope.current?.signal,
            onOk: async close => {
                await publishMcp(draft.id, tools, draft.revision);
                close();
                if (!scope.current?.signal.aborted) onPublished();
            },
        });
    }

    if (initError) return <Button onClick={() => setAttempt(value => value + 1)}>{t('shared:mcpPending.refresh')}</Button>;
    return <div className="space-y-4 text-body text-text-1">
        {drafts.length > 0 && <div className="flex flex-wrap items-center gap-2">
            <span className="text-text-2">{t('mcpEditor.drafts')}</span>
            {drafts.map(item => <Button key={item.id} size="small" variant="outlined" color="default"
                disabled={busy} onClick={() => void run(async () => load(await getMcpDraft(item.id)))}>
                {item.name}
            </Button>)}
        </div>}
        <label className="block space-y-2">{t('tools.name')}
            <Input disabled={busy} value={form.name} onChange={event => edit({ name: event.target.value })} />
        </label>
        <label className="block space-y-2">{t('mcpEditor.url')}
            <Input disabled={busy} value={form.url} placeholder="https://example.com/mcp"
                onChange={event => edit({ url: event.target.value, scopes: [], client_id: '', client_secret: '' })} />
        </label>
        <p className="text-body-sm text-text-3">{t('mcpEditor.secureUrl')}</p>
        <div className="flex flex-wrap gap-2">
            <Button variant="outlined" color="default" disabled={busy || !valid}
                onClick={() => void run(async () => { await save(); toast.show({ type: 'success', message: t('skills.saveSuccessful') }); })}>
                {t('mcpEditor.save')}
            </Button>
            <Button variant="outlined" disabled={busy || !valid} onClick={() => void run(discover)}>
                {t('mcpEditor.findIssuer')}
            </Button>
        </div>
        {draft && unchangedUrl && <>
            <label className="block space-y-2">{t('mcpEditor.callback')}
                <div className="flex gap-2">
                    <Input readOnly value={draft.redirect_uri} onFocus={event => event.target.select()} />
                    <Button variant="outlined" color="default" onClick={() => void run(async () => {
                        await navigator.clipboard.writeText(draft.redirect_uri);
                        toast.show({ type: 'success', message: t('mcpEditor.copied') });
                    })}>{t('mcpEditor.copy')}</Button>
                </div>
            </label>
            {draft.issuer && <p className="break-all">{t('mcpEditor.discover')} · {draft.issuer}</p>}
            <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-2">{t('mcpEditor.clientId')}
                    <Input disabled={busy} autoComplete="off" value={form.client_id ?? ''}
                        onChange={event => edit({ client_id: event.target.value, client_secret: '' })} />
                </label>
                <label className="space-y-2">{t('mcpEditor.clientSecret')}
                    <PasswordInput revealLabel={t('mcpEditor.reveal')} hideLabel={t('mcpEditor.hide')}
                        disabled={busy} autoComplete="new-password" value={form.client_secret ?? ''}
                        placeholder={draft.has_secret && draft.client_id === form.client_id ? t('mcpEditor.keepSecret') : ''}
                        onChange={event => edit({ client_secret: event.target.value })} />
                </label>
            </div>
            <label className="block space-y-2">{t('mcpEditor.purpose')}
                <Input disabled={busy} value={form.purpose} onChange={event => edit({ purpose: event.target.value })} />
            </label>
            {draft.supported_scopes.length > 0 && <fieldset className="flex flex-wrap gap-4">
                <legend className="mb-2">{t('shared:mcpPending.scopes')}</legend>
                {draft.supported_scopes.map(value => <Checkbox key={value} label={value} disabled={busy}
                    checked={form.scopes.includes(value)} onCheckedChange={() => edit({ scopes: toggle(form.scopes, value) })} />)}
            </fieldset>}
            {!dirty && <Verification draft={draft} />}
            <p className="text-body-sm text-text-3">{t('mcpEditor.previewHint')}</p>
            <div className="flex flex-wrap gap-2">
                <Button variant="outlined" disabled={busy || !valid || !draft.issuer || !form.client_id?.trim() || !form.purpose.trim()}
                    onClick={() => void run(preview)}>{t('mcpEditor.preview')}</Button>
                {draft.status === 'authorizing' && !dirty && <Button variant="outlined" color="default"
                    disabled={busy} onClick={() => void run(async () => load(await getMcpDraft(draft.id)))}>
                    {t('shared:mcpPending.refresh')}
                </Button>}
            </div>
            {verified && <fieldset className="space-y-3">
                <legend>{t('mcpEditor.selectTools')}</legend>
                {draft.tools.map(tool => <div key={tool.name} className="space-y-2 rounded-lg border border-border-base p-3">
                    <Checkbox label={tool.name} description={tool.description} checked={tools.includes(tool.name)}
                        onCheckedChange={() => setTools(toggle(tools, tool.name))} />
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words text-body-sm text-text-2">
                        {JSON.stringify(tool.inputSchema, null, 2)}
                    </pre>
                </div>)}
                <Button disabled={busy || !tools.length} onClick={publish}>{t('mcpEditor.enable')}</Button>
            </fieldset>}
        </>}
    </div>;
}
