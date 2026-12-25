export const user = () => '/api/v1/user/info';

export const conversations = (pageNumber: string, isArchived?: boolean, tags?: string[]) =>
  `/api/v1/chat/list?page=${pageNumber}&limit=40${tags?.map((tag) => `&tags=${tag}`).join('')}`;

export const genTitle = (version: 'v1' | 'v2' | 'v3' = 'v1') =>
  version === 'v1' ? `/api/v1/workstation/gen_title` : `/api/${version}/chat/gen_title`;

export const updateConversation = () => `/api/v1/chat/conversation/rename`;

export const deleteConversation = () => `/api/v1/chat/`;

export const resendVerificationEmail = () => '/api/user/verify/resend';
export const bsConfig = () => '/api/v1/workstation/config';

export const files = () => '/api/files';
export const verifyTwoFactorTemp = () => '/api/auth/2fa/verify-temp';
