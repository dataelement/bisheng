// @ts-strict-ignore
import { CheckCircle2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { parseCallback } from './callback';

/**
 * 千问办公「连接」授权完成页。
 *
 * 网关在员工登录知源后，把原来的授权标签带到这里，URL 里带 callback=<千问本地回调地址>。
 * 页面显示中文成功提示，并用隐藏 iframe 把授权码交给千问的本地回调；几秒内没确认交付，就露出保底链接（普通跳转）。
 * callback 只接受本机回环地址和千问办公 2.5 的深链 qwenwork-cn://mcp-oauth，见 ./callback.ts。
 * 回环地址用隐藏 iframe 交付；深链浏览器不会在 iframe 里打开，所以整页跳转，页面保留成功提示。
 */
const FALLBACK_AFTER_MS = 4000;
const OPEN_APP_AFTER_MS = 300;

export default function McpAuthorized() {
    const { t } = useTranslation();
    const parsed = useMemo(
        () => parseCallback(new URLSearchParams(window.location.search).get('callback')),
        [],
    );
    const callback = parsed?.url ?? null;
    const isApp = parsed?.kind === 'app';
    const [delivered, setDelivered] = useState(false);
    const [showFallback, setShowFallback] = useState(false);
    const timer = useRef<ReturnType<typeof setTimeout>>();

    useEffect(() => {
        if (!callback) return;
        timer.current = setTimeout(() => setShowFallback(true), FALLBACK_AFTER_MS);
        const open = isApp ? setTimeout(() => { window.location.href = callback; }, OPEN_APP_AFTER_MS) : undefined;
        return () => {
            clearTimeout(timer.current);
            if (open) clearTimeout(open);
        };
    }, [callback, isApp]);

    return (
        <div className="flex h-screen w-full flex-col items-center justify-center bg-background px-6 text-center">
            <img
                src="/assets/bisheng/zhiyuan-logo.png"
                alt=""
                className="mb-8 block h-[72px] w-[72px] rounded-2xl"
            />
            {callback ? (
                <>
                    <CheckCircle2 className="mb-4 h-14 w-14 text-green-500" aria-hidden />
                    <h2 className="mb-3 text-2xl font-semibold">{t('mcpAuthorized.title')}</h2>
                    <p className="text-muted-foreground">
                        {isApp ? t('mcpAuthorized.opening') : delivered ? t('mcpAuthorized.desc') : t('mcpAuthorized.delivering')}
                    </p>
                    {(delivered || showFallback) && (
                        <p className="mt-6 text-sm text-muted-foreground">
                            <a className="text-primary underline" href={callback}>
                                {t('mcpAuthorized.retry')}
                            </a>
                        </p>
                    )}
                    {!isApp && (
                        <iframe
                            title="mcp-callback"
                            src={callback}
                            style={{ display: 'none' }}
                            onLoad={() => setDelivered(true)}
                        />
                    )}
                </>
            ) : (
                <p className="text-muted-foreground">{t('mcpAuthorized.invalid')}</p>
            )}
        </div>
    );
}
