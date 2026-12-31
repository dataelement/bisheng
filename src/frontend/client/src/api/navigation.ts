import { isApiError, normalizeApiError } from '@bisheng/api-client';
import type { Navigation } from '~/layouts/navigation/layout';
import request, { translateApiErrorMessage } from './request';

export async function getNavigation(tenant: number, user: string, signal?: AbortSignal) {
  try {
    const response = await request.get<{ status_code: number; data: Navigation }>(
      '/api/v1/workstation/navigation', { signal, skip403Redirect: true, showError: false },
    );
    if (response.status_code !== 200) throw normalizeApiError(response, {message: translateApiErrorMessage(response)});
    const data = response.data;
    if (data?.tenant_id !== tenant || String(data.user_id) !== user || !Array.isArray(data.web_menu)
      || !Array.isArray(data.entries)) throw new Error('Unexpected navigation scope');
    return data;
  } catch (error) {
    // Only a missing endpoint permits legacy menu behaviour.
    if (isApiError(error) && error.httpStatus === 404) return null;
    throw error;
  }
}
