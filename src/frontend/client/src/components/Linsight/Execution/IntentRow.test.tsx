/**
 * IntentRow pairs answer lines with questions; a card with follow-up questions
 * (`when`) answers only the questions that were shown.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { IntentRow } from './IntentRow';
import type { ExecStepEventData } from './stepUtils';

jest.mock('~/hooks', () => ({
    useLocalize: () => (key: string) => key,
}));
jest.mock('bisheng-icons', () => ({
    Outlined: new Proxy({}, { get: () => () => null }),
}));

const frame = (toolCalls: unknown[], answer: string) =>
    ({
        step_type: 'call_user_input',
        is_completed: true,
        user_input: answer,
        params: { tool_calls: toolCalls },
    }) as unknown as ExecStepEventData;

describe('IntentRow', () => {
    it('lists only the questions that were asked on a branching card', () => {
        render(
            <IntentRow
                data={frame(
                    [
                        { id: 'kind', args: { question: 'Kind?', options: ['Report', 'Notice'] } },
                        {
                            id: 'aud',
                            args: { question: 'Audience?', options: ['A'], when: { id: 'kind', option: 'Report' } },
                        },
                        { id: 'fmt', args: { question: 'Format?', options: ['md'] } },
                    ],
                    'Kind?: Notice\nFormat?: md',
                )}
            />,
        );
        fireEvent.click(screen.getByText('com_linsight_intent_confirmed'));
        expect(screen.getByText('1. Kind?')).toBeTruthy();
        expect(screen.getByText('Notice')).toBeTruthy();
        expect(screen.getByText('2. Format?')).toBeTruthy();
        expect(screen.getByText('md')).toBeTruthy();
        expect(screen.queryByText(/Audience\?/)).toBeNull();
    });

    it('keeps index pairing for a card without follow-ups', () => {
        render(
            <IntentRow
                data={frame(
                    [
                        { id: 'q_0', args: { question: 'Q1', options: ['a'] } },
                        { id: 'q_1', args: { question: 'Q2', options: ['b'] } },
                    ],
                    'Q1: a\nQ2: b',
                )}
            />,
        );
        expect(screen.getByText('1. Q1')).toBeTruthy();
        expect(screen.getByText('2. Q2')).toBeTruthy();
        expect(screen.getByText('b')).toBeTruthy();
    });
});
