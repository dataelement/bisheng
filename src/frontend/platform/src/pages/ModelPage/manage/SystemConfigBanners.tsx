// <ScopeBanner>: top-of-dialog banner driven by useAdminScope + isGlobalSuper.
// 3 mutually exclusive states. Since F005 a child tenant never inherits Root's
// system model settings, so there is no per-tab inheritance banner or badge.

import { useContext } from "react";
import { Alert } from "@bisheng/ui";
import { useTranslation } from "react-i18next";
import { locationContext } from "@/contexts/locationContext";
import { Tenant } from "@/types/api/tenant";
import { User } from "@/types/api/user";
import { displayTenantName } from "@/utils/tenantDisplayName";

const ROOT_TENANT_ID = 1;

export interface ScopeBannerProps {
    isGlobalSuper: boolean;
    scopeTenantId: number | null; // null = no scope (Root super view)
    rootTenant?: Tenant | null;
    childTenant?: Tenant | null; // resolved from current scope
}

/**
 * Top-of-dialog banner explaining who the configuration is being applied to.
 * Renders one of three messages, all parameterized on the tenant's display
 * name (so deployments where Root is named e.g. "默认租户" don't show a
 * hard-coded "Root").
 */
export function ScopeBanner({
    isGlobalSuper,
    scopeTenantId,
    rootTenant,
    childTenant,
}: ScopeBannerProps): JSX.Element | null {
    const { t } = useTranslation('model');
    const { appConfig } = useContext(locationContext);
    const isRootScope = scopeTenantId === null || scopeTenantId === ROOT_TENANT_ID;
    // Resolve the display name for whichever tenant the banner is about.
    // The fallback chain (name → code → "Root") avoids a blank substitution
    // on the rare deployments where the Root tenant has no display name set.
    // `displayTenantName` localizes the system-seeded "Default Tenant" so the
    // banner matches what ScopeBar renders instead of leaking the English seed.
    const rootName = displayTenantName(rootTenant?.tenant_name) || rootTenant?.tenant_code || 'Root';

    // Single-tenant deployments (`multi_tenant.enabled=false`, the default of a
    // standard docker install) have no child tenants and no scope switcher, so
    // every branch below — "children inherit this", "you are editing tenant X"
    // — describes machinery the operator cannot see and cannot use.
    if (!appConfig.multiTenantEnabled) return null;

    if (isGlobalSuper && isRootScope) {
        return (
            <Alert
                className="mb-4"
                description={t('model.systemConfigRootBanner', { tenantName: rootName })}
            />
        );
    }
    if (!isRootScope) {
        const tenantName = childTenant?.tenant_name || childTenant?.tenant_code || '';
        return (
            <Alert
                type="warning"
                className="mb-4"
                description={t('model.systemConfigTenantBanner', { tenantName, rootName })}
            />
        );
    }
    // !isGlobalSuper: Child Admin (or dept admin) on their own tenant. They
    // do not see a scope switcher (super-only), but write target resolves
    // to their leaf tenant via `_resolve_write_target` + JWT, and
    // `_assert_can_write_system_config` admits them via tenant#admin —
    // i.e. they CAN edit. Mirror the amber "editing my tenant" framing
    // that super sees in the !isRootScope branch above; do not tell them
    // to "switch view" since that UI does not exist for them.
    return (
        <Alert
            type="warning"
            className="mb-4"
            description={t('model.systemConfigChildOwnBanner', { rootName })}
        />
    );
}
