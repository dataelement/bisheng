/** 技能 module home: 我的技能 by default, `?view=square` is the 技能广场, `?skill=<id>` opens a detail. */
export const skillCenterPath = "/capabilities?type=skill";

export interface PlatformSkill {
  resourceId?: number;
  id: string;
  name: string;
  displayName: string;
  description: string;
  source: 'platform';
  builtinKey?: string | null;
  searchText?: string;
  enabled: boolean;
}

/** One row from the skill-center or task-candidate API. */
export interface SkillRecord {
  id: number;
  name: string;
  displayName: string;
  description: string;
  source: "personal" | "platform";
  enabled: boolean;
  shadowed?: boolean;
  /** Enterprise skills only; with availabilityExplicit decides the "On by default" tag. */
  usageMode?: 'optional' | 'default' | 'auto';
  availabilityExplicit?: boolean;
  builtinKey?: string | null;
  searchText?: string;
  contentHash: string;
  bundleMissing: boolean;
  /** Last change, or the creation time when a row has never been updated. */
  updatedAt: string;
  preview: string;
  /** Raw SKILL.md, including the YAML header. Present on the detail response. */
  sourceText?: string;
  files: string[];
}
