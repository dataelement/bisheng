/**
 * A granted channel's refusal is user-facing copy, not a backend sentence.
 *
 * Unsubscribing a channel the viewer holds through a Grant answers 19015, whose
 * copy lives in `api_errors` in all three languages. This hook used to read the
 * raw `status_message` off the rejected envelope, so the toast showed the
 * backend's English sentence ("This channel is open to you through a permission
 * grant and cannot be unsubscribed") while every sibling surface already
 * translated the code.
 */

import React from 'react';
import { act, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { normalizeApiError } from '@bisheng/api-client';
import i18n from '~/locales/i18n';
import type { Channel } from '~/api/channels';
import { unsubscribeChannelApi, SortType } from '~/api/channels';
import { resources } from '~/locales/i18n';
import { useChannelActions } from './useChannelActions';

const GRANTED_CHANNEL_ENGLISH =
    'This channel is open to you through a permission grant and cannot be unsubscribed';

const mockShowToast = jest.fn();

jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/api/channels', () => ({
    SortType: { RECENT_UPDATE: 'latest_update', RECENT_ADDED: 'latest_added', NAME: 'channel_name' },
    unsubscribeChannelApi: jest.fn(),
    pinChannelApi: jest.fn(),
    updateChannelApi: jest.fn(),
    deleteChannelApi: jest.fn(),
}));

/** What the response interceptor hands the caller for a business refusal. */
function businessFailure(statusCode: number, englishMessage: string) {
    const envelope = { status_code: statusCode, status_message: englishMessage };
    return normalizeApiError(envelope, {
        message: englishMessage,
        envelope,
        response: { status: 200, data: envelope },
    });
}

function channel(id: string): Channel {
    return {
        id,
        name: 'Channel ' + id,
        creator: 'creator',
        creatorId: '1',
        subscriberCount: 1,
        articleCount: 1,
        unreadCount: 0,
        role: 'member' as Channel['role'],
        isPinned: false,
        createdAt: '',
        updatedAt: '',
        subChannels: [],
    };
}

const subscribed = [channel('c1')];

function renderActions(client: QueryClient) {
    const wrapper = ({ children }: React.PropsWithChildren) =>
        React.createElement(QueryClientProvider, { client }, children);
    return renderHook(
        () => useChannelActions({
            activeChannelId: 'c1',
            createdSortBy: SortType.RECENT_UPDATE,
            subscribedSortBy: SortType.RECENT_UPDATE,
            createdChannels: [],
            subscribedChannels: subscribed,
            onChannelSelect: jest.fn(),
        }),
        { wrapper },
    );
}

beforeAll(async () => {
    await i18n.changeLanguage('zh-Hans');
});

afterAll(async () => {
    await i18n.changeLanguage('en');
});

it('shows the api_errors copy when a granted channel refuses an unsubscribe', async () => {
    const client = new QueryClient();
    client.setQueryData(['channels', 'subscribed', SortType.RECENT_UPDATE], subscribed);
    jest.mocked(unsubscribeChannelApi).mockRejectedValue(
        businessFailure(19015, GRANTED_CHANNEL_ENGLISH),
    );

    const { result } = renderActions(client);
    await act(async () => {
        await result.current.handleUnsubscribeChannel('c1');
    });

    expect(mockShowToast).toHaveBeenCalledTimes(1);
    expect(mockShowToast).toHaveBeenCalledWith({
        message: resources['zh-Hans'].translation.api_errors['19015'],
        severity: 'warning',
    });
    client.clear();
});

it('keeps the dedicated department/user-group copy for 19055', async () => {
    const client = new QueryClient();
    client.setQueryData(['channels', 'subscribed', SortType.RECENT_UPDATE], subscribed);
    jest.mocked(unsubscribeChannelApi).mockRejectedValue(
        businessFailure(19055, 'This channel is granted to you through a department or user group'),
    );

    const { result } = renderActions(client);
    await act(async () => {
        await result.current.handleUnsubscribeChannel('c1');
    });

    expect(mockShowToast).toHaveBeenCalledWith({
        message: 'com_subscription.organization_grant_unsubscribe_blocked',
        severity: 'warning',
    });
    client.clear();
});
