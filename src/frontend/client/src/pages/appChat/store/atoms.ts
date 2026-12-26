import { atom, selector } from "recoil"
import type { BishengConfig, Chat, RunningStatus, SubmitData } from "~/@types/chat"

// Conversation data keyed by chatId.
/**
 * map
 */
export const chatsState = atom<Record<string, Chat>>({
    key: "chatsMapState",
    default: {},
})

export const chatIdState = atom<string>({
    key: "chatIdState",
    default: '',
})

// Resolve the current conversation.
export const currentChatState = selector<Chat | null>({
    key: "currentChatState",
    get: ({ get }) => {
        const chatsMap = get(chatsState)
        const currentChatId = get(chatIdState)

        if (!currentChatId) return null
        return chatsMap[currentChatId] || null
    },
})

// Per-conversation UI state.
export const runningState = atom<Record<string, RunningStatus>>({
    key: "runningState",
    default: {},
})

// Resolve the current conversation UI state.
export const currentRunningState = selector<RunningStatus | null>({
    key: "currentRunningStateSelector",
    get: ({ get }) => {
        const runningStateMap = get(runningState)
        const currentChatId = get(chatIdState)

        if (!currentChatId) return null
        return runningStateMap[currentChatId] || null
    },
})


// Current submission payload.
export const submitDataState = atom<SubmitData | null>({
    key: "submitDataState",
    default: null,
})

// Uploaded conversation files.
export const chatFileState = atom<{ name: string, path: string }[]>({
    key: "chatFileState",
    default: [],
})

// API version for chat endpoints (v1 = authenticated, v2 = key-authenticated, v3 = public guest).
export const chatApiVersionState = atom<'v1' | 'v2' | 'v3'>({
    key: "chatApiVersionState",
    default: 'v1',
})

// Runtime application configuration.
export const bishengConfState = atom<BishengConfig | null>({
    key: "bishengConfState",
    default: null,
})
