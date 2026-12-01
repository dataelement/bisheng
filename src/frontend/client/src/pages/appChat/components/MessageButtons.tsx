import type { ReactNode } from 'react';
import { useLocalize } from '~/hooks';
import { useState } from "react";
import { useRecoilValue, useSetRecoilState } from "recoil";
import { copyTrackingApi, disLikeCommentApi, likeChatApi } from "~/api/apps";
import { DshMessageActionIcon } from "~/components/Chat/DshMessageActionIcon";
import { MessageFeedbackButtons } from "~/components/Chat/MessageFeedbackButtons";
import { TextToSpeechButton } from "~/components/Voice/TextToSpeechButton";
import { chatIdState, chatsState } from "../store/atoms";

// Same row as the daily-chat answer (AiMessageBubble): every button is a
// dsh-message-action (one hit area and icon size), 8px apart, in the order
// copy, like, dislike, export, read aloud.
interface MessageButtonsProps {
    id: string | number; text: string; onCopy: () => void; data?: number; hideFeedback?: boolean;
    /** shown before the buttons (the timestamp) */
    leading?: ReactNode;
    /** extra action buttons, placed after feedback (export) */
    children?: ReactNode;
}
export default function MessageButtons({ id, text, onCopy, data, hideFeedback = false, leading = null, children = null }: MessageButtonsProps) {
    const localize = useLocalize();
    const [copied, setCopied] = useState(false)
    const chatId = useRecoilValue(chatIdState)
    const setChats = useSetRecoilState(chatsState)

    // Messages live in the chatsState cache and are NOT refetched when the user
    // switches back to this conversation, so the new verdict must be written back
    // to the cached message or the highlight is lost on conversation switch.
    const handleLike = (liked: number) => {
        // returned so the confirmation toast waits for the request
        const pending = likeChatApi(id, liked)
        if (!chatId) return pending
        setChats((prev) => {
            const chat = prev[chatId]
            if (!chat?.messages) return prev
            return {
                ...prev,
                [chatId]: {
                    ...chat,
                    messages: chat.messages.map((msg) =>
                        String(msg.id) === String(id) ? { ...msg, liked } : msg
                    ),
                },
            }
        })
        return pending
    }

    const handleCopy = (e) => {
        setCopied(true)
        onCopy()
        setTimeout(() => {
            setCopied(false)
        }, 2000);

        copyTrackingApi(id)
    }

    return <div className="dsh-response-actions flex items-center opacity-0 group-hover:opacity-100 transition-opacity">
        {leading}
        <button
            type="button"
            className="dsh-message-action"
            onClick={handleCopy}
            title={copied ? localize('com_ui_copied') : localize('com_ui_copy')}
            aria-label={localize('com_ui_copy')}
        >
            <DshMessageActionIcon kind={copied ? "check" : "copy"} />
        </button>
        {!hideFeedback && (
            <MessageFeedbackButtons
                liked={data}
                onLike={handleLike}
                onDislikeComment={(comment) => disLikeCommentApi(id, comment)}
            />
        )}
        {children}
        <TextToSpeechButton className="dsh-message-action" messageId={String(id)} text={text} />
    </div>
};
