import request from '~/api/request';
import { isQwenWorkClient, readQwenWorkUserId } from '~/utils/qwenworkBridge';

export async function sendQwenWorkProbe(action: 'binding' | 'check'): Promise<void> {
  if (!isQwenWorkClient()) return;

  try {
    const id = await readQwenWorkUserId();
    if (!id) {
      console.debug('QwenWork SSO probe: no bridge user ID', action);
      return;
    }
    await request.postResponse(`/api/v1/user/qwenwork-probe/${action}`, { qwen_user_id: id }, {
      timeout: 1800,
      showError: false,
      skip401Redirect: true,
      skip403Redirect: true,
      skipServiceMaintenance: true,
    });
  } catch {
    // This temporary probe must not interrupt the existing SSO flow.
    console.warn('QwenWork SSO probe failed', action);
  }
}
