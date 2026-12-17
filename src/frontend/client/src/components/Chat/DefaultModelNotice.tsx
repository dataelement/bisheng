import { Button } from "@bisheng/ui";
import { useState, type ReactNode } from "react";
import { Popover, PopoverAnchor, PopoverContent } from "~/components/ui/Popover";
import { useAuthContext } from "~/hooks/AuthContext";
import { readUserModel } from "~/hooks/useChatModelResolution";
import { effectiveDefaultId, useDefaultModel } from "~/hooks/useDefaultModel";
import useLocalize from "~/hooks/useLocalize";

interface ModelOption {
    id: string | number;
    name?: string;
    displayName?: string;
}

const noticeKey = (userId: string | number) => `bs:${userId}:defaultModelNotice`;

function readNoticeDismissed(userId: string | number): boolean {
    try {
        return localStorage.getItem(noticeKey(userId)) === "1";
    } catch {
        return true; // Storage unavailable: never nag on every new chat.
    }
}

interface DefaultModelNoticeProps {
    /** The model the composer currently uses. */
    modelId: string | number;
    options: ModelOption[];
    /** The model picker the notice points at. */
    children: ReactNode;
}

/**
 * One-time notice beside the model picker: after the upgrade, new conversations of an
 * employee without a setting start with the company default instead of the last pick.
 */
export function DefaultModelNotice({ modelId, options, children }: DefaultModelNoticeProps) {
    const localize = useLocalize();
    const { user } = useAuthContext();
    const { state } = useDefaultModel();
    const [dismissed, setDismissed] = useState(() => (user?.id ? readNoticeDismissed(user.id) : true));
    const current = options.find((option) => String(option.id) === String(modelId));
    const last = user?.id ? readUserModel(String(user.id), "daily") : null;
    const open =
        !!state &&
        !!current &&
        !dismissed &&
        state.personal.mode === null &&
        (state.personal.version ?? 0) === 0 &&
        state.effective.source === "tenant" &&
        effectiveDefaultId(state) === String(modelId) &&
        // Any recorded last pick that differs counts, including one no longer offered.
        !!last &&
        last !== String(modelId);

    const handleDismiss = () => {
        setDismissed(true);
        if (!user?.id) return;
        try {
            localStorage.setItem(noticeKey(user.id), "1");
        } catch {
            /* private mode: the notice just comes back next time */
        }
    };

    return (
        <Popover open={open}>
            <PopoverAnchor asChild>
                <span className="inline-flex min-w-0 items-center">{children}</span>
            </PopoverAnchor>
            {/* Below the picker so the composer stays readable; Radix flips it above when there is no room. */}
            <PopoverContent
                side="bottom"
                align="end"
                className="w-72 space-y-2 text-body-sm text-text-2"
                // It may open while the employee is typing: leave the focus in the input box.
                onOpenAutoFocus={(event) => event.preventDefault()}
            >
                <p>{localize("defaultModel.upgradeNotice", { name: current?.displayName || current?.name || "" })}</p>
                <div className="flex justify-end">
                    <Button size="small" onClick={handleDismiss}>{localize("defaultModel.gotIt")}</Button>
                </div>
            </PopoverContent>
        </Popover>
    );
}
