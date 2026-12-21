import { useEffect, type ReactNode } from 'react';
import { useLocalize } from '~/hooks';
import { isDeliverableLinkHref } from './artifactUtils';

/**
 * Linsight deliverables: a Markdown link naming a workspace artifact opens it in the
 * preview panel. Returns `undefined` for other links so the shared default link
 * (download of the user's own files, in-page anchors, external tabs) handles them.
 */
export function renderDeliverableLink<T>(href: string, children: ReactNode, resolve: (href: string) => T | undefined, onPreview: (file: T) => void) {
    const matched = resolve(href);
    if (matched) {
        return <button type="button" className="text-blue-600 underline transition-colors hover:text-blue-700" onClick={() => onPreview(matched)}>{children}</button>;
    }
    return isDeliverableLinkHref(href) ? <PhantomDeliverableLink href={href}>{children}</PhantomDeliverableLink> : undefined;
}

// The model named a deliverable this run never produced. Don't navigate (the
// relative output/ path is not a route), and don't keep it blue either — a blue
// span that does nothing reads as a broken app rather than as a model that
// overstated itself. Muted + an explicit badge, the same treatment an
// unresolvable image ref gets.
function PhantomDeliverableLink({ href, children }: { href: string; children: ReactNode }) {
    const localize = useLocalize();
    // Once per link: support needs to tell "the model claimed a file it never
    // wrote" from "our resolver failed to match a real one".
    useEffect(() => { console.warn('[Linsight] deliverable link matches no artifact of this run:', href); }, [href]);
    return (
        <span className="text-gray-400" title={localize('com_linsight_deliverable_not_generated_hint')}>
            {children}
            <span className="ml-1 text-xs">{localize('com_linsight_deliverable_not_generated')}</span>
        </span>
    );
}
