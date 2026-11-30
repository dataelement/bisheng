import { useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useSetRecoilState } from 'recoil';
import { getAppConversationsApi } from '~/api/apps';
import { useLocalize } from '~/hooks';
import { generateUUID } from '~/utils';
import { PROCUREMENT_PATH } from '~/components/zhgyl/procurementPath';
import {
    deriveAppChatOriginFromEntry,
    isAllowedAppChatReturn,
    normalizeAppChatReturn,
    writeAppChatOrigin,
    writeAppChatReturnTo,
} from '~/pages/appChat/appChatOrigin';
import { ChatEmptyState } from './components/ChatEmptyState';
import { appConversationsState } from './store/appSidebarAtoms';
import { advisorEntryScene, AdvisorConversationLoading } from './AdvisorConversationShell';

/**
 * Landing route for `/app/:fid/:type` (no chatId).
 *
 * Entry modes:
 * - Normal entry (from explore card): resolve to the most recent conversation,
 *   or create a fresh one if the user has none yet. Redirects to
 *   `/app/{chatId}/:fid/:type` and this component unmounts.
 * - Post-delete-all (`location.state.fromDelete === true`): stays mounted and
 *   renders the empty-state panel; no auto-create.
 * - Advisor question: always start a new conversation before forwarding the question.
 */
export default function AppChatEntry() {
    const { fid, type } = useParams();
    const navigate = useNavigate();
    const location = useLocation();
    const newChatTitle = useLocalize()('com_ui_new_chat');
    const setConversations = useSetRecoilState(appConversationsState);
    const startedAdvisorEntry = useRef<string>();
    const fromDelete = (location.state as { fromDelete?: boolean } | null)?.fromDelete === true;

    // Flow-level info (name / logo / description) is loaded by SideNav's useAppSidebar
    // hook into currentAppInfoState, so the sidebar card is populated here too.

    const buildQs = useCallback(() => {
        const qs = new URLSearchParams(location.search || '');
        qs.delete('from');
        qs.delete('entry');
        const normalized = qs.toString();
        return normalized ? `?${normalized}` : '';
    }, [location.search]);

    const deriveReturnTo = useCallback(() => {
        const qs = new URLSearchParams(location.search || '');
        const returnTo = qs.get('returnTo');
        if (isAllowedAppChatReturn(returnTo)) return returnTo;
        const sr = (location.state as { appSurfaceReturn?: string } | null)?.appSurfaceReturn;
        if (isAllowedAppChatReturn(sr)) return sr;
        return null;
    }, [location.search, location.state]);

    const question = (location.state as { advisorQuestion?: unknown } | null)?.advisorQuestion;
    const advisorEntry = type === '5' && normalizeAppChatReturn(deriveReturnTo()) === PROCUREMENT_PATH;
    const advisorQuestion = advisorEntry && typeof question === 'string' ? question.trim() : '';

    const navigateToNewChat = useCallback(() => {
        if (!fid || !type) return;
        const chatId = generateUUID(32);
        const origin = deriveAppChatOriginFromEntry(location.search, location.state);
        if (origin) writeAppChatOrigin(chatId, origin);
        const returnTo = deriveReturnTo();
        if (returnTo) writeAppChatReturnTo(chatId, returnTo);
        // Seed sidebar placeholder so the new chat shows up immediately.
        setConversations((prev) => [
            {
                id: chatId,
                title: newChatTitle,
                flowId: fid,
                flowType: Number(type),
                updatedAt: new Date().toISOString(),
                createdAt: new Date().toISOString(),
            },
            ...prev,
        ]);
        navigate(`/app/${chatId}/${fid}/${type}${buildQs()}`, {
            replace: true,
            state: advisorQuestion ? { advisorScene: advisorEntryScene(location.state), advisorInitialMessage: { chatId, text: advisorQuestion } } : location.state,
        });
    }, [fid, type, newChatTitle, setConversations, navigate, buildQs, location.search, location.state, deriveReturnTo, advisorQuestion]);

    useEffect(() => {
        if (fromDelete || !fid || !type) return;
        if (advisorEntry) {
            if (startedAdvisorEntry.current === location.key) return;
            startedAdvisorEntry.current = location.key;
            navigateToNewChat();
            return;
        }
        let current = true;
        (async () => {
            try {
                const res = await getAppConversationsApi(fid, 1, 100) as { data?: { list?: Array<{ chat_id: string }> } };
                if (!current) return;
                const list = res.data?.list ?? [];
                if (list.length > 0) {
                    const chatId = list[0].chat_id;
                    const origin = deriveAppChatOriginFromEntry(location.search, location.state);
                    if (origin) writeAppChatOrigin(chatId, origin);
                    const returnTo = deriveReturnTo();
                    if (returnTo) writeAppChatReturnTo(chatId, returnTo);
                    navigate(`/app/${chatId}/${fid}/${type}${buildQs()}`, {
                        replace: true,
                        state: location.state,
                    });
                } else {
                    navigateToNewChat();
                }
            } catch {
                if (current) navigateToNewChat();
            }
        })();
        return () => { current = false; };
    }, [fromDelete, fid, type, navigate, navigateToNewChat, buildQs, deriveReturnTo, location.key, location.search, location.state, advisorEntry]);

    if (fromDelete) {
        return (
            <div className="relative h-full flex flex-col">
                <div className="min-h-0 flex-1 flex flex-col">
                    <ChatEmptyState onNewChat={navigateToNewChat} />
                </div>
            </div>
        );
    }

    const scene = advisorEntry && advisorEntryScene(location.state);
    return scene ? <AdvisorConversationLoading scene={scene} question={advisorQuestion} /> : null;
}
