import { useEffect, useRef, useState } from 'react';
import { createAssistantRuntimeContext, touchAssistantRuntimeContext, closeAssistantRuntimeContext } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';

interface DebugFlow {
    id: string;
    nodes: { id: string; data: { type: string } }[];
}

/** The canvas owns one debugger-only context per assistant node. */
export function useAssistantDebugContexts(flow: DebugFlow, windowId: string) {
    const nodeIds = flow.nodes.filter(node => node.data.type === 'agent').map(node => node.id);
    const enabled = windowId.startsWith('test');
    const identity = JSON.stringify([enabled, flow.id, windowId, nodeIds]);
    const current = useRef({ flowId: flow.id, nodeIds });
    current.current = { flowId: flow.id, nodeIds };
    const [state, setState] = useState<{ identity: string; contexts: Record<string, string>; error?: unknown } | null>(null);
    const [attempt, setAttempt] = useState(0);
    useEffect(() => {
        if (!enabled || current.current.nodeIds.length === 0) return;
        setState(null);
        let active = true;
        const contexts: Record<string, string> = {};
        const closed = new Set<string>();
        const close = (id: string) => {
            if (closed.has(id)) return;
            closed.add(id);
            void closeAssistantRuntimeContext(id).catch(showApiError);
        };
        const handleClose = () => { active = false; Object.values(contexts).forEach(close); };
        void Promise.all(current.current.nodeIds.map(async nodeId => {
            const receipt = await createAssistantRuntimeContext({ workflow_id: current.current.flowId, node_id: nodeId, debug: true });
            contexts[nodeId] = receipt.context_id;
            if (!active) close(receipt.context_id);
        })).then(() => {
            if (active) setState({ identity, contexts: { ...contexts } });
        }).catch(error => {
            if (active) { setState({ identity, contexts: {}, error }); showApiError(error); }
            handleClose();
        });
        const timer = window.setInterval(() => {
            if (active) Object.values(contexts).forEach(id => { void touchAssistantRuntimeContext(id).catch(showApiError); });
        }, 30_000);
        window.addEventListener('pagehide', handleClose);
        return () => { window.removeEventListener('pagehide', handleClose); window.clearInterval(timer); handleClose(); };
    }, [identity, enabled, attempt]);
    if (!enabled || nodeIds.length === 0) return { contexts: {}, loading: false, error: null, retry: () => setAttempt(value => value + 1) };
    const ready = state?.identity === identity;
    return { contexts: ready ? state.contexts : {}, loading: !ready, error: ready ? state.error : null, retry: () => setAttempt(value => value + 1) };
}
