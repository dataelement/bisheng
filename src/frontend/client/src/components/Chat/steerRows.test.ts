import type { ChatMessage } from '~/api/chatApi';
import { splitSteerRows, steerIdOfCallId } from './steerRows';

const user = (messageId: string, extra: Partial<ChatMessage> = {}): ChatMessage =>
    ({ messageId, text: messageId, isCreatedByUser: true, ...extra }) as ChatMessage;
const task = (extra: Partial<ChatMessage> = {}): ChatMessage =>
    ({ messageId: 'a1', text: '', isCreatedByUser: false, category: 'task', linsightSessionVersionId: 'sv1', ...extra }) as ChatMessage;
const sentStep = (id: string) =>
    ({ type: 'tool_call', tool_call_id: `steer-${id}`, tool_name: 'user_message', tool_type: 'user_message' }) as const;
const noSteps = () => null;

describe('steerIdOfCallId', () => {
    it('reads the inbox id only from a user_message call id', () => {
        expect(steerIdOfCallId('steer-abc')).toBe('abc');
        expect(steerIdOfCallId('call_1')).toBeNull();
        expect(steerIdOfCallId(undefined)).toBeNull();
    });
});

describe('splitSteerRows', () => {
    it('drops a row whose message is on the live timeline (run events)', () => {
        const rows = [user('q'), task({ liveRunId: 'r1', events: [sentStep('m1')] }), user('m1')];
        const { messages, pending } = splitSteerRows(rows, noSteps, {});
        expect(messages.map((m) => m.messageId)).toEqual(['q', 'a1']);
        expect(pending).toEqual([]);
    });

    it('drops a row whose message is on a stored timeline (reloaded turn, steps in the pseudo task)', () => {
        const rows = [user('q'), task(), user('x', { steerMessageId: 'm1' })];
        const steps = [{ call_id: 'steer-m1', step_type: 'user_message' }];
        const { messages } = splitSteerRows(rows, (vid) => (vid === 'sv1' ? steps : null), {});
        expect(messages.map((m) => m.messageId)).toEqual(['q', 'a1']);
    });

    it('moves a message the live deep-research run has not read yet out of the list', () => {
        const rows = [user('q'), task({ liveRunId: 'r1' }), user('m2')];
        const { messages, pending } = splitSteerRows(rows, noSteps, { m2: true });
        expect(messages.map((m) => m.messageId)).toEqual(['q', 'a1']);
        expect(pending.map((m) => m.messageId)).toEqual(['m2']);
    });

    it('keeps a read message that is not on the timeline yet (no flash between the two events)', () => {
        const rows = [user('q'), task({ liveRunId: 'r1' }), user('m3')];
        const { messages, pending } = splitSteerRows(rows, noSteps, {});
        expect(messages).toBe(rows);
        expect(pending).toEqual([]);
    });

    it('keeps a message a relay run read: it is the next turn\'s question, on no timeline', () => {
        const rows = [user('q'), task(), user('x', { steerMessageId: 'm4' }), task({ messageId: 'a2', linsightSessionVersionId: 'sv2' })];
        expect(splitSteerRows(rows, () => [], {}).messages).toBe(rows);
    });

    it('treats a daily-mode answer the same way: on its events it leaves, queued it waits', () => {
        const answer = { messageId: 'a1', isCreatedByUser: false, liveRunId: 'r1', events: [sentStep('m5')] } as ChatMessage;
        const { messages, pending } = splitSteerRows([user('q'), answer, user('m5'), user('m6')], noSteps, { m6: true });
        expect(messages.map((m) => m.messageId)).toEqual(['q', 'a1']);
        expect(pending.map((m) => m.messageId)).toEqual(['m6']);
    });

    it('a stored daily answer keeps its messages on its timeline after a reload', () => {
        const answer = { messageId: 'a1', isCreatedByUser: false, category: 'agent_answer', events: [sentStep('m7')] } as ChatMessage;
        const rows = [user('q'), answer, user('x', { steerMessageId: 'm7' })];
        expect(splitSteerRows(rows, noSteps, {}).messages.map((m) => m.messageId)).toEqual(['q', 'a1']);
    });

    it('ignores a tool call that only happens to use the steer- prefix', () => {
        const other = { type: 'tool_call', tool_call_id: 'steer-m8', tool_name: 'x', tool_type: 'tool' } as const;
        const rows = [user('q'), task({ events: [other] }), user('m8')];
        expect(splitSteerRows(rows, noSteps, {}).messages).toBe(rows);
    });
});
