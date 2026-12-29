import { useCallback, useEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { parseCallback } from './callback';
import './success.css';

/**
 * Hand off an allowlisted OAuth callback using top-level navigation.
 * A visible native link allows a user gesture when automatic app opening is blocked.
 * Navigation alone does not acknowledge the client's token exchange.
 */
const HANDOFF_AFTER_MS = 300;
type ConnectionEvent = 'page_ready' | 'auto_navigation_attempted' | 'manual_return_clicked';

export default function McpAuthorized() {
    const { t } = useTranslation();
    const parsed = useMemo(
        () => parseCallback(new URLSearchParams(window.location.search).get('callback')),
        [],
    );
    const callback = parsed?.url ?? null;
    const attemptId = useMemo(() => {
        const values = new URLSearchParams(window.location.search).getAll('attempt_id');
        return values.length === 1 && /^[0-9a-f]{32}$/.test(values[0]) ? values[0] : null;
    }, []);
    const timer = useRef<ReturnType<typeof setTimeout>>();
    const sent = useRef(new Set<ConnectionEvent>());
    const report = useCallback((event: ConnectionEvent) => {
        if (!attemptId || sent.current.has(event)) return;
        sent.current.add(event);
        // No shared authenticated request wrapper: diagnostics never carry credentials.
        try {
            void fetch('/mcp-connection-events', {
                method: 'POST', keepalive: true, credentials: 'omit', referrerPolicy: 'no-referrer',
                mode: 'cors', redirect: 'error', cache: 'no-store',
                headers: { 'Content-Type': 'text/plain' },
                body: JSON.stringify({ attempt_id: attemptId, event, source: 'react_page' }),
            }).catch(() => { /* Best-effort telemetry must not block handoff. */ });
        } catch { /* Missing/blocked fetch must not block handoff. */ }
    }, [attemptId]);

    useEffect(() => {
        report('page_ready');
        if (!callback) return;
        timer.current = setTimeout(() => {
            report('auto_navigation_attempted');
            window.location.href = callback;
        }, HANDOFF_AFTER_MS);
        return () => {
            clearTimeout(timer.current);
        };
    }, [callback, report]);

    return (
        <main className="mcp-success-page">
            <section className="mcp-success-card" aria-labelledby="mcp-success-title">
                <header className="mcp-success-header" role="status" aria-live="polite">
                    <p className="mcp-success-eyebrow">{t('mcpAuthorized.eyebrow')}</p>
                    {callback && <div className="mcp-success-icon" aria-hidden>
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round">
                            <circle cx="12" cy="12" r="9" /><path d="m8 12 2.6 2.6L16 9.2" />
                        </svg>
                    </div>}
                    <h1 id="mcp-success-title">{t(callback ? 'mcpAuthorized.title' : 'mcpAuthorized.invalidTitle')}</h1>
                    <p className="mcp-success-description">
                        {callback ? <><span>{t('mcpAuthorized.desc')}</span><br /><span>{t('mcpAuthorized.continue')}</span></>
                            : t('mcpAuthorized.invalid')}
                    </p>
                </header>
                {callback && <>
                    <a className="mcp-success-return" href={callback} aria-label={t('mcpAuthorized.retry')}
                        onClick={() => {
                            clearTimeout(timer.current);
                            report('manual_return_clicked');
                        }}>
                        {t('mcpAuthorized.retry')}
                    </a>
                    <p className="mcp-success-hint">{t('mcpAuthorized.opening')}</p>
                </>}
                {attemptId && <p className="mcp-success-hint" data-diagnostic-id>
                    {t('mcpAuthorized.diagnosticId')} <code>{attemptId}</code>
                </p>}
                <footer className="mcp-success-footer">{t('mcpAuthorized.footer')}</footer>
            </section>
        </main>
    );
}
