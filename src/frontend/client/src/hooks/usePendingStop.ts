/**
 * A stop pressed while the send is still on its way.
 *
 * Until the server answers, the page does not know the run and there is nothing
 * to stop. The request is kept with the send and carried out as soon as the run
 * is named, wherever the user has gone meanwhile.
 */
import { useCallback, useRef, useState } from 'react';

/** The part of a turn this hook needs; `bucketId` follows a draft to its real id. */
interface SendingTurn {
    bucketId: string;
}

interface SendOutcome {
    accepted: boolean;
    conversationId: string | null;
    runId: string | null;
}

export function usePendingStop(
    activeBucketId: string,
    stop: (conversationId: string, runId: string) => Promise<void>,
) {
    const sendingRef = useRef(new Set<SendingTurn>());
    const [stopping, setStopping] = useState<readonly SendingTurn[]>([]);
    const stoppingRef = useRef(new Set<SendingTurn>());

    const beginSend = useCallback((turn: SendingTurn) => {
        sendingRef.current.add(turn);
    }, []);

    /** Keep a stop for the send of the conversation on screen; false when none is on its way. */
    const requestStop = useCallback((): boolean => {
        const turn = [...sendingRef.current].find((t) => t.bucketId === activeBucketId);
        if (!turn) return false;
        stoppingRef.current.add(turn);
        setStopping([...stoppingRef.current]);
        return true;
    }, [activeBucketId]);

    /** The server answered: carry out the stop that was asked for meanwhile. */
    const endSend = useCallback(async (turn: SendingTurn, outcome: SendOutcome): Promise<void> => {
        sendingRef.current.delete(turn);
        if (!stoppingRef.current.has(turn)) return;
        if (outcome.accepted && outcome.conversationId && outcome.runId) {
            await stop(outcome.conversationId, outcome.runId);
        }
        stoppingRef.current.delete(turn);
        setStopping([...stoppingRef.current]);
    }, [stop]);

    return {
        beginSend,
        requestStop,
        endSend,
        isStopping: stopping.some((t) => t.bucketId === activeBucketId),
    };
}
