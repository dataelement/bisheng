import type { MergedStep } from './stepUtils';

const FILE_TITLE_RE = /<file_title>([^<]*)<\/file_title>/g;

/**
 * Hit list, in order and without repeats. Sources, best first:
 * extra_info.hits (the backend reads them from the complete tool output, so they
 * survive the 8000-character cut of `output`); the `<file_title>` tags in
 * `output` (rows saved before extra_info.hits existed, cut or not); a JSON array
 * of objects carrying title / file_name / name; extra_info.file_info.
 */
export function knowledgeHits(step: Pick<MergedStep, 'output' | 'extraInfo'>): { title: string }[] {
    const titles: string[] = [];
    const add = (value: unknown) => {
        const title = value == null ? '' : String(value).trim();
        if (title && !titles.includes(title)) titles.push(title);
    };
    const fileInfo = step.extraInfo?.file_info;
    if (fileInfo?.file_name) add(fileInfo.file_name);
    const hits = step.extraInfo?.hits;
    if (Array.isArray(hits)) {
        hits.forEach(add);
    } else if (step.output) {
        for (const match of step.output.matchAll(FILE_TITLE_RE)) add(match[1]);
        try {
            const parsed = JSON.parse(step.output);
            if (Array.isArray(parsed)) {
                parsed.forEach((item: { title?: unknown; file_name?: unknown; name?: unknown } | null) =>
                    add(item?.title || item?.file_name || item?.name),
                );
            }
        } catch {
            // Not JSON, or cut at 8000 characters: the tag scan above already ran.
        }
    }
    return titles.map((title) => ({ title }));
}
