"use client";

import { Tabs } from "@bisheng/ui";
import { BoltIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { useAuthContext, useLocalize } from "~/hooks";
import MarkLabel from "./MarkLabel";
import { getHomeLabelApi } from "~/api/apps";

interface Category {
  value: number;
  label: string;
}

export type AppCategoryId = number | "all" | "uncategorized";

interface AgentNavigationProps {
  className?: string;
  showSettings?: boolean;
  onCategoryChange: (categoryId: AppCategoryId) => void;
  activeCategory: AppCategoryId;
  /**
   * A keyword search is running. Search results span every category, so no
   * tab is highlighted while one is active — clicking a tab ends the search
   * (the parent clears the keyword) and the highlight comes back.
   */
  searchActive?: boolean;
}

export function AgentNavigation({
  onCategoryChange,
  activeCategory,
  searchActive = false,
  showSettings = false,
  className,
}: AgentNavigationProps) {
  const { user } = useAuthContext();
  const localize = useLocalize();

  const [isLabelModalOpen, setIsLabelModalOpen] = useState(false);
  const canManage =
    showSettings && (user?.role === "admin" || user?.is_global_super || user?.is_child_admin);
  const [categories, setCategories] = useState<Category[] | null>(null);

  useEffect(() => {
    let current = true;
    getHomeLabelApi()
      .then((response) => {
        if (!current) return;
        const { data } = response as { data: { id: number; name: string }[] };
        setCategories(data.map((tag) => ({ label: tag.name, value: tag.id })));
      })
      .catch((error) => console.error("Failed to load app categories:", error));
    return () => {
      current = false;
    };
  }, []);

  const handleTabChange = (key: string) => {
    onCategoryChange(
      key === "all" || key === "uncategorized" ? key : Number(key),
    );
  };

  return (
    <>
      <Tabs
        className={className}
        aria-label={localize("com_nav_app_center")}
        activeKey={searchActive ? "" : String(activeCategory)}
        onChange={handleTabChange}
        items={[
          { key: "all", label: localize("com_app.all") },
          ...(categories ?? []).map(({ value, label }) => ({
            key: String(value),
            label,
          })),
          { key: "uncategorized", label: localize("com_app_uncategorized") },
        ]}
        extra={
          canManage && categories ? (
            <button
              type="button"
              aria-label={localize("com_label_settings_title")}
              onClick={() => setIsLabelModalOpen(true)}
              className="mr-2 flex shrink-0 items-center justify-center rounded-md p-1.5 hover:bg-gray-100 transition-colors"
            >
              <BoltIcon size={16} className="text-text-3" />
            </button>
          ) : undefined
        }
      />
      {canManage && categories && isLabelModalOpen && (
        <MarkLabel
          open
          home={categories}
          onClose={(saved, tags) => {
            setIsLabelModalOpen(false);
            if (!saved || !tags) return;
            setCategories(tags);
            if (
              typeof activeCategory === "number" &&
              !tags.some((tag) => tag.value === activeCategory)
            ) {
              onCategoryChange("all");
            }
          }}
        />
      )}
    </>
  );
}
