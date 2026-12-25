/** Knowledge-page entry: both gates must be on (tenant off hides it). */

/**
 * Settings section: deployment gate only — while the tenant switch is off the
 * section stays and explains the pause instead of vanishing (AC-P30).
 */
export function shouldShowAiAccessSection(deploymentEnabled: boolean): boolean {
  return deploymentEnabled;
}
