/**
 * Normalize the configured trial-request link used by the login page entry.
 *
 * Only absolute http(s) URLs are accepted. An empty, relative, malformed or
 * `javascript:` value hides the entry instead of rendering a broken or unsafe
 * link.
 */
export function normalizeTrialRequestUrl(value?: string | null): string {
  const url = (value ?? "").trim();
  if (!url) return "";
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : "";
  } catch {
    return "";
  }
}
