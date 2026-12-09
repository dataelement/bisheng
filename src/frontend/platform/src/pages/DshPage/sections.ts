const DSH_SECTION_DEFINITIONS = [
    { value: 'credits', labelKey: 'dsh.unified.credits', visible: true },
    { value: 'usage-analysis', labelKey: 'dsh.unified.usageAnalysis', visible: true },
    { value: 'model-audit', labelKey: 'dsh.auditTab', visible: true },
    { value: 'content-safety', labelKey: 'dsh.contentSafety.title', visible: true },
    // Keep the audit implementation available for the upcoming design revision.
    { value: 'operations', labelKey: 'dsh.operations', visible: false },
    { value: 'access', labelKey: 'dsh.accessSettings', visible: true },
    { value: 'problem-logs', labelKey: 'dsh.problemLogs', visible: true },
] as const

/** Former "企业插件" tab; `/dsh?tab=plugins` now redirects to `/build/plugins`. */
export const LEGACY_PLUGINS_SECTION = 'plugins'

export type DshSection = (typeof DSH_SECTION_DEFINITIONS)[number]['value']
export const DSH_SECTIONS = DSH_SECTION_DEFINITIONS.filter(({ visible }) => visible)

export function resolveDshSection(
    search: string,
    availableSections: readonly DshSection[] = DSH_SECTIONS.map(({ value }) => value),
): DshSection {
    const tab = new URLSearchParams(search).get('tab')
    const requestedSection = (tab === 'usage' ? 'usage-analysis' : tab) as DshSection | null
    return requestedSection && availableSections.includes(requestedSection)
        ? requestedSection
        : availableSections[0] ?? 'credits'
}
