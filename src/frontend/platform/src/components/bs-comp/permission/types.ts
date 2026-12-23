// Permission module shared TypeScript types

export type ResourceType =
  | 'knowledge_space'
  | 'knowledge_library'
  | 'folder'
  | 'knowledge_file'
  | 'workflow'
  | 'assistant'
  | 'tool'
  | 'channel'
  | 'dashboard'
  | 'linsight_skill'
  // F054 hosted applications. Duplicated from
  // controllers/API/permission.ts — keep both in step.
  | 'app'
  // F022 enterprise market plugins and workbenches.
  | 'dsh_market_plugin'
  | 'dsh_market_workbench'
  // F017 data sources; use and manage only.
  | 'data_source'

export type SubjectType = 'user' | 'department' | 'user_group'

export interface SelectedSubject {
  type: SubjectType
  id: number
  name: string
  avatar?: string | null
  externalId?: string | null
  departmentPath?: string
  departmentTreePath?: string
  include_children?: boolean
}
