import { PluginMarketPage } from "./PluginMarketPage";

/** Route page for "构建 → 插件和工作台" (`/build/plugins`). */
export function PluginWorkbenchPage() {
    return (
        <div className="flex h-full w-full flex-col px-2 pt-4">
            <PluginMarketPage />
        </div>
    );
}
