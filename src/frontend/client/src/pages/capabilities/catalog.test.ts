import { createInstance } from 'i18next';
import { resources } from '~/locales/i18n';
import type { CapabilityTool, ToolGroup } from '~/api/capabilities';
import { localizeToolGroup, searchToolGroups } from './catalog';

const english = resources.en.tool;
const chinese = resources['zh-Hans'].tool;
const companyKey = 'tianyancha_get_company_baseinfo';
const holdersKey = 'tianyancha_company_holders';
const categoryKey = Object.entries(english.categories).find(([, value]) => value.name === 'Tianyancha')?.[0] as keyof typeof english.categories;

const tool = (id: number, tool_key: string | null, name: string, description = ''): CapabilityTool =>
  ({ id, tool_key, name, description, opened: true, demo: false, trial: null });
const company: ToolGroup = {
  id: 'tool-group:7', resource_id: 7, kind: 'builtin', name: categoryKey, description: chinese.categories[categoryKey].desc,
  availability_enabled: true, availability_explicit: false, usage_mode: 'optional',
  tools: [
    tool(71, companyKey, chinese.tools[companyKey].name, chinese.tools[companyKey].desc),
    tool(72, holdersKey, chinese.tools[holdersKey].name, chinese.tools[holdersKey].desc),
  ],
};
const mcp: ToolGroup = { ...company, id: 'tool-group:31', resource_id: 31, kind: 'mcp', name: 'CRM', description: '', tools: [tool(311, null, 'find_customer')] };

async function language(lng: string) {
  const instance = createInstance();
  await instance.init({ lng, resources, defaultNS: 'translation', fallbackLng: 'en' });
  return instance;
}

test.each(['en', 'zh-Hans', 'ja'] as const)('a built-in group and its tools use the shared %s tool dictionary', async lng => {
  const i18n = await language(lng);
  const localized = localizeToolGroup(company, i18n.t.bind(i18n));
  const copy = resources[lng].tool;
  expect(localized).toMatchObject({
    name: copy.categories[categoryKey].name, description: copy.categories[categoryKey].desc, resource_id: 7,
    tools: [{ id: 71, name: copy.tools[companyKey].name, description: copy.tools[companyKey].desc }, { id: 72 }],
  });
});

test('search matches the group first, then names the tools that matched (F030 AC-07)', async () => {
  const i18n = await language('en');
  const groups = [company, mcp].map(group => localizeToolGroup(group, i18n.t.bind(i18n)));
  const found = (query: string) => searchToolGroups(groups, query).map(({ group, matchedTools }) => [group.resource_id, matchedTools]);
  expect(found('')).toEqual([[7, undefined], [31, undefined]]);
  for (const query of ['TIANYANCHA', ' tianyancha ', categoryKey]) expect(found(query)[0]).toEqual([7, undefined]);
  expect(found(holdersKey)).toEqual([[7, [english.tools[holdersKey].name]]]);
  expect(found(chinese.tools[holdersKey].name)).toEqual([[7, [english.tools[holdersKey].name]]]);
  expect(found('find_cust')).toEqual([[31, ['find_customer']]]);
  expect(found('unrelated')).toEqual([]);
});

test('API and MCP groups keep the configured copy even when a key matches a built-in', async () => {
  const i18n = await language('en');
  const custom: ToolGroup = { ...company, kind: 'mcp', description: 'Custom instructions', tools: [tool(1, companyKey, 'Custom lookup', 'Custom')] };
  expect(localizeToolGroup(custom, i18n.t.bind(i18n))).toMatchObject(custom);
});

test('an unknown built-in keeps readable server copy', async () => {
  const i18n = await language('en');
  const unknown: ToolGroup = { ...company, name: 'Future group', description: 'Later', tools: [tool(1, 'future_tool', 'Future tool', 'Later')] };
  expect(localizeToolGroup(unknown, i18n.t.bind(i18n))).toMatchObject(unknown);
});
