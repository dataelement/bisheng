import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { generateUUID } from "@/components/bs-ui/utils";
import {
  getResourcePermissionContextApi,
  getResourcePermissionGrantsApi,
  mutateResourceGrantsApi,
  type PermissionGrantAssignee,
} from "@/controllers/API/permission";
import type { RuleSubject } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { toast } from "@bisheng/ui";
import type { TFunction } from "i18next";

/** A rule alone lets nobody in: offer the missing use access after saving one (AC-63). */
export async function offerUseGrant(sourceId: string, subjects: RuleSubject[], t: TFunction) {
  const named = subjects.filter((item) => item.type !== "everyone");
  if (!named.length) return;
  try {
    const context = await getResourcePermissionContextApi("data_source", sourceId);
    const granted: PermissionGrantAssignee[] = [];
    let cursor: string | null = null;
    do {
      const page = await getResourcePermissionGrantsApi("data_source", sourceId, { cursor, page_size: 100 });
      granted.push(...page.data);
      cursor = page.has_more ? page.next_cursor : null;
    } while (cursor);
    // A department granted without its children does not cover a rule that includes them.
    const missing = named.filter(
      (item) =>
        !granted.some(
          (row) =>
            row.subject.type === item.type &&
            row.subject.id === String(item.id) &&
            (item.type !== "department" || !item.include_children || row.source.include_children),
        ),
    );
    if (!missing.length) return;
    bsConfirm({
      variant: "default",
      title: t("grantTitle"),
      desc: t("grantDesc", { names: missing.map((item) => item.name).join(", ") }),
      okTxt: t("grantOk"),
      canelTxt: t("grantLater"),
      onOk: async (next) => {
        await mutateResourceGrantsApi("data_source", sourceId, {
          idempotency_key: generateUUID(32),
          expected_resource_version: context.resource_version,
          expected_catalog_release_id: context.catalog_release_id,
          changes: missing.map((item) => ({
            op: "ADD" as const,
            model_key: "viewer",
            subject: {
              type: item.type as "user" | "department" | "user_group",
              id: String(item.id),
              ...(item.type === "department"
                ? {
                    include_children: item.include_children,
                    userset_relation: item.include_children ? "subtree_member" : "member",
                  }
                : {}),
            },
          })),
        });
        next();
        toast.show({ type: "success", message: t("granted") });
      },
    });
  } catch (error) {
    showApiError(error);
  }
}
