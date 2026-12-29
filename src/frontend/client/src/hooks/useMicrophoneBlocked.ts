/**
 * Whether the desktop app refuses the microphone, so a voice button could only
 * fail. A browser is left alone: it shows its own prompt and settings.
 */
import { useCallback, useEffect, useState } from 'react';
import { isDesktopEmbedded } from '~/components/Chat/desktopEmbedding';

// A host that refuses the request may still report "prompt" or "granted", so a
// refusal seen once counts until the page is loaded again.
let refused = false;

export function useMicrophoneBlocked() {
    const [blocked, setBlocked] = useState(refused);

    useEffect(() => {
        if (!isDesktopEmbedded()) return undefined;
        let status: PermissionStatus | null = null;
        let current = true;
        const read = () => setBlocked(refused || status?.state === 'denied');
        void (async () => {
            try {
                const result = await navigator.permissions.query({ name: 'microphone' as PermissionName });
                if (!current) return;
                status = result;
                status.addEventListener('change', read);
                read();
            } catch {
                // The host cannot tell: the button stays and the click decides.
            }
        })();
        return () => {
            current = false;
            status?.removeEventListener('change', read);
        };
    }, []);

    const reportRefused = useCallback(() => {
        if (!isDesktopEmbedded()) return;
        refused = true;
        setBlocked(true);
    }, []);

    return { blocked, reportRefused };
}
