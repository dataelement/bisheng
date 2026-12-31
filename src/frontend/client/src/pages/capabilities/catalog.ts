import type { CapabilityTool, ToolGroup } from '~/api/capabilities';
type Translate = (key: string, options?: { defaultValue: string }) => string;
interface LocalizedTool extends CapabilityTool { searchText: string }
export interface LocalizedToolGroup extends Omit<ToolGroup, 'tools'> { tools: LocalizedTool[]; searchText: string }

function localizeTool(tool: CapabilityTool, builtin: boolean, translate: Translate): LocalizedTool {
  const trialName = tool.trial
    ? translate(`com_capability_center.scenario_${tool.trial.scenario}`, { defaultValue: tool.name })
    : tool.name;
  const translated = builtin && tool.tool_key;
  const name = translated ? translate(`tool:tools.${tool.tool_key}.name`, { defaultValue: trialName }) : trialName;
  const description = translated
    ? translate(`tool:tools.${tool.tool_key}.desc`, { defaultValue: tool.description })
    : tool.description;
  return { ...tool, name, description, searchText: [name, description, tool.name, tool.description, tool.tool_key].join('\n').toLocaleLowerCase() };
}

/** Resolve display copy once so the list, details and search share the same language. */
export function localizeToolGroup(group: ToolGroup, translate: Translate): LocalizedToolGroup {
  const builtin = group.kind === 'builtin';
  const name = builtin ? translate(`tool:categories.${group.name}.name`, { defaultValue: group.name }) : group.name;
  const description = builtin
    ? translate(`tool:categories.${group.name}.desc`, { defaultValue: group.description })
    : group.description;
  return {
    ...group, name, description,
    tools: group.tools.map(tool => localizeTool(tool, builtin, translate)),
    searchText: [name, description, group.name, group.description].join('\n').toLocaleLowerCase(),
  };
}

export interface ToolGroupMatch {
  group: LocalizedToolGroup;
  /** Names of the tools that matched when the group itself did not; the row shows them. */
  matchedTools?: string[];
}

export function searchToolGroups(groups: LocalizedToolGroup[], query: string): ToolGroupMatch[] {
  const keyword = query.trim().toLocaleLowerCase();
  return groups.flatMap((group): ToolGroupMatch[] => {
    if (group.searchText.includes(keyword)) return [{ group }];
    const matchedTools = group.tools.filter(tool => tool.searchText.includes(keyword)).map(tool => tool.name);
    return matchedTools.length ? [{ group, matchedTools }] : [];
  });
}

export type CapabilityTab = 'all' | 'skill' | 'tool';
export const CAPABILITY_TABS: CapabilityTab[] = ['all', 'skill', 'tool'];
/** "On by default" shows only while the user has not flipped the switch (AC-17). */
export function showsDefaultOn(usageMode: string | undefined, explicit: boolean | undefined) {
  return usageMode === 'default' && !explicit;
}
