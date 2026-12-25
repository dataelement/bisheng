import { z } from 'zod';
import type { WelcomeExamplesSettings } from '@bisheng/chat/welcome-examples';
import { TSpecsConfig } from './models';

const termsOfServiceSchema = z.object({
  externalUrl: z.string().optional(),
  openNewTab: z.boolean().optional(),
  modalAcceptance: z.boolean().optional(),
  modalTitle: z.string().optional(),
  modalContent: z.string().or(z.array(z.string())).optional(),
});

export const intefaceSchema = z
  .object({
    privacyPolicy: z
      .object({
        externalUrl: z.string().optional(),
        openNewTab: z.boolean().optional(),
      })
      .optional(),
    termsOfService: termsOfServiceSchema.optional(),
    customWelcome: z.string().optional(),
    endpointsMenu: z.boolean().optional(),
    modelSelect: z.boolean().optional(),
    parameters: z.boolean().optional(),
    sidePanel: z.boolean().optional(),
    multiConvo: z.boolean().optional(),
    bookmarks: z.boolean().optional(),
    presets: z.boolean().optional(),
    prompts: z.boolean().optional(),
    agents: z.boolean().optional(),
    temporaryChat: z.boolean().optional(),
    runCode: z.boolean().optional(),
  })
  .default({
    endpointsMenu: true,
    modelSelect: true,
    parameters: true,
    sidePanel: true,
    presets: true,
    multiConvo: true,
    bookmarks: true,
    prompts: true,
    agents: true,
    temporaryChat: true,
    runCode: true,
  });

export type TInterfaceConfig = z.infer<typeof intefaceSchema>;

export type TStartupConfig = {
  appTitle: string;
  socialLogins?: string[];
  interface?: TInterfaceConfig;
  discordLoginEnabled: boolean;
  facebookLoginEnabled: boolean;
  githubLoginEnabled: boolean;
  googleLoginEnabled: boolean;
  openidLoginEnabled: boolean;
  appleLoginEnabled: boolean;
  openidLabel: string;
  openidImageUrl: string;
  /** LDAP Auth Configuration */
  ldap?: {
    /** LDAP enabled */
    enabled: boolean;
    /** Whether LDAP uses username vs. email */
    username?: boolean;
  };
  serverDomain: string;
  emailLoginEnabled: boolean;
  registrationEnabled: boolean;
  socialLoginEnabled: boolean;
  passwordResetEnabled: boolean;
  emailEnabled: boolean;
  checkBalance: boolean;
  showBirthdayIcon: boolean;
  helpAndFaqURL: string;
  customFooter?: string;
  modelSpecs?: TSpecsConfig;
  sharedLinksEnabled: boolean;
  publicSharedLinksEnabled: boolean;
  analyticsGtmId?: string;
  instanceProjectId: string;
};

/** Display-only credit ratio computed by the server (input:output estimated at 3:1). */
export type ModelPricingHint = {
  /** Two decimals such as "3.00", "<0.01", or null when no ratio can be shown. */
  ratio: string | null;
  base: boolean;
  free: boolean;
};

export type BsConfig = {
  /** Admin-curated tool groups and their initial checked state. */
  tools?: Array<{
    id: number;
    name: string;
    description?: string;
    is_preset?: number;
    default_checked?: boolean;
    children?: Array<{
      id: number;
      tool_key: string;
      name?: string;
      desc?: string;
      description?: string;
      enabled?: boolean;
    }>;
  }>;
  /**
   * Configured knowledge bases the user can see. Every one starts selected in a new chat;
   * `show_in_composer: false` hides its composer tag but it is still sent (F005).
   */
  orgKbs?: Array<{ id: string | number; name: string; show_in_composer?: boolean; sort_order?: number }>;
  /** Ordered IDs configured for the chat landing page. */
  recommendedApps?: string[] | null;
  /** Examples on the chat landing page; absent = shown with the built-in list. */
  welcomeExamples?: WelcomeExamplesSettings | null;
  applicationCenterWelcomeMessage: string;
  applicationCenterDescription: string;
  /**
   * Admin-configured names for the workbench sidebar entries.
   * Empty/absent → fall back to the localized defaults ("首页" / "应用").
   */
  homeMenuDisplayName?: string;
  appCenterMenuDisplayName?: string;
  enable_etl4lm: boolean;
  sidebarIcon: {
    enabled: boolean;
    image: string;
  };
  assistantIcon: {
    enabled: boolean;
    image: string;
  };
  welcomeMessage: string;
  functionDescription: string;
  inputPlaceholder: string;
  models: Array<{
    key: string;
    id: string;
    name: string;
    displayName: string;
    /** Optional admin-configured intro shown under the name in model pickers. */
    description?: string;
    provider_id?: string | null;
    provider_name?: string | null;
    visual?: boolean;
    /** Credit ratio against the tenant base model; only present while the enterprise client is enabled. */
    pricing_hint?: ModelPricingHint | null;
  }>;
  voiceInput: {
    enabled: boolean;
    model: string;
  };
  webSearch: {
    enabled: boolean;
    tool: string;
    bingKey: string;
    bingUrl: string;
    prompt: string;
  };
  knowledgeBase: {
    enabled: boolean;
    prompt: string;
  };
  fileUpload: {
    enabled: boolean;
    prompt: string;
  };
  /** F035 (v2.6): gate for the task-mode 添加技能 entry. Absent on legacy
   * deployments → treated as disabled (entry hidden). */
  skillEntry?: {
    enabled: boolean;
  };
  host: '',
  linsight_invitation_code: boolean
  linsight_cache_dir: string
  waiting_list_url: string
  /** 首钢部署专属命名空间；非首钢部署不出现该字段 */
  shougang?: {
    /** 派生自 prefix 是否非空；前端用于功能门控 (例如文件编码列) */
    enabled?: boolean;
    /** 文件编码前缀，例如 GF；为空则文件编码功能视为未启用 */
    prefix?: string;
    /** 部署标识，仅供 admin 阅读 YAML 时识别 */
    deployment_label?: string;
  };
  /**
   * Knowledge-space feature flags forwarded from the YAML `knowledge_space` section.
   * When absent from the server response (legacy deployments), defaults apply.
   */
  knowledge_space?: {
    /**
     * Show the left-side directory tree inside the global space list sidebar.
     * Default: true. Set to false in deployments that prefer the original flat layout.
     */
    tree_structured_directory_display?: boolean;
    /**
     * Custom display name for the knowledge-space AI assistant panel header.
     * Empty/absent → fall back to the localized default ("AI 助手").
     */
    assistant_name?: string;
    /** Sidebar entry name; empty/absent → localized default ("知识空间"). */
    menu_display_name?: string;
  };
  /**
   * Subscription/channel AI assistant config forwarded from the workbench config.
   * Absent on legacy deployments → name falls back to the localized default.
   */
  subscription?: {
    /** Custom display name for the subscription AI assistant panel header. */
    assistant_name?: string;
    /** Sidebar entry name; empty/absent → localized default ("订阅"). */
    menu_display_name?: string;
    /** Setup guide link; non-empty only for system admins while the subscription key is missing. */
    setup_guide_url?: string;
  };
};



/** Enum for app-wide constants */
export enum Constants {
  /** Key for the app's version. */
  VERSION = 'v0.7.7-rc1',
  /** Key for the Custom Config's version (librechat.yaml). */
  CONFIG_VERSION = '1.2.1',
  /** Standard value for the first message's `parentMessageId` value, to indicate no parent exists. */
  NO_PARENT = '00000000-0000-0000-0000-000000000000',
  /** Standard value for the initial conversationId before a request is sent */
  NEW_CONVO = 'new',
  /** Standard value for the conversationId used for search queries */
  SEARCH = 'search',
  /** Fixed, encoded domain length for Azure OpenAI Assistants Function name parsing. */
  ENCODED_DOMAIN_LENGTH = 10,
  /** Identifier for using current_model in multi-model requests. */
  CURRENT_MODEL = 'current_model',
  /** Common divider for text values */
  COMMON_DIVIDER = '__',
  /** Max length for commands */
  COMMANDS_MAX_LENGTH = 56,
  /** Default Stream Rate (ms) */
  DEFAULT_STREAM_RATE = 1,
  /** Saved Tag */
  SAVED_TAG = 'Saved',
  /** Max number of Conversation starters for Agents/Assistants */
  MAX_CONVO_STARTERS = 4,
  /** Global/instance Project Name */
  GLOBAL_PROJECT_NAME = 'instance',
  /** Delimiter for MCP tools */
  mcp_delimiter = '_mcp_',
}

export enum LocalStorageKeys {
  /** Key for the admin defined App Title */
  APP_TITLE = 'appTitle',
  /** Key for the last conversation setup. */
  LAST_CONVO_SETUP = 'lastConversationSetup',
  /** Key for the last selected model. */
  LAST_MODEL = 'lastSelectedModel',
  /** Key for the last selected tools. */
  LAST_TOOLS = 'lastSelectedTools',
  /** Key for the last selected spec by name*/
  LAST_SPEC = 'lastSelectedSpec',
  /** Key for temporary files to delete */
  FILES_TO_DELETE = 'filesToDelete',
  /** Prefix key for the last selected assistant ID by index */
  ASST_ID_PREFIX = 'assistant_id__',
  /** Prefix key for the last selected agent ID by index */
  AGENT_ID_PREFIX = 'agent_id__',
  /** Key for the last selected fork setting */
  FORK_SETTING = 'forkSetting',
  /** Key for remembering the last selected option, instead of manually selecting */
  REMEMBER_FORK_OPTION = 'rememberDefaultFork',
  /** Key for remembering the split at target fork option modifier */
  FORK_SPLIT_AT_TARGET = 'splitAtTarget',
  /** Key for saving text drafts */
  TEXT_DRAFT = 'textDraft_',
  /** Key for saving file drafts */
  FILES_DRAFT = 'filesDraft_',
  /** Key for last Selected Prompt Category */
  LAST_PROMPT_CATEGORY = 'lastPromptCategory',
  /** Key for rendering User Messages as Markdown */
  ENABLE_USER_MSG_MARKDOWN = 'enableUserMsgMarkdown',
  /** Key for displaying analysis tool code input */
  SHOW_ANALYSIS_CODE = 'showAnalysisCode',
}
