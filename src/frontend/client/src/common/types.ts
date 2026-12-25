import { RefObject } from 'react';
import { FileSources } from '~/types/chat';
import type * as t from '~/types/chat';

export type CodeBarProps = {
  lang: string;
  codeRef: RefObject<HTMLElement>;
};

export const mainTextareaId = 'prompt-textarea';

export enum NotificationSeverity {
  INFO = 'info',
  SUCCESS = 'success',
  WARNING = 'warning',
  ERROR = 'error',
}

export type TShowToast = {
  message: string;
  severity?: NotificationSeverity;
  showIcon?: boolean;
  duration?: number;
  status?: 'error' | 'success' | 'warning' | 'info';
};

export type TAuthContext = {
  user: t.TUser | undefined;
  token: string | undefined;
  isAuthenticated: boolean;
  isUserLoading: boolean;
  error: string | undefined;
  logout: () => void;
  setError: React.Dispatch<React.SetStateAction<string | undefined>>;
};

export type TUserContext = {
  user?: t.TUser | undefined;
  token: string | undefined;
  isAuthenticated: boolean;
  redirect?: string;
};

export type TAuthConfig = {
  loginRedirect: string;
  test?: boolean;
};

export interface ExtendedFile {
  file?: File;
  file_id: string;
  temp_file_id?: string;
  type?: string;
  filepath?: string;
  filename?: string;
  width?: number;
  height?: number;
  size: number;
  preview?: string;
  progress: number;
  source?: FileSources;
  attached?: boolean;
  embedded?: boolean;
  tool_resource?: string;
  abortController?: AbortController;
  // Task-mode ingestion result (see TFile): 'failed' when the attachment could
  // not be parsed into the workspace, so the chip can render a failed state.
  parsing_status?: string;
  valid?: boolean;
  error_message?: string;
}

export type ContextType = { navVisible: boolean; setNavVisible: (visible: boolean) => void };

declare global {
  interface Window {
    google_tag_manager?: unknown;
  }
}
