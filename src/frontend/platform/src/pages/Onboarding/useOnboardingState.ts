import { useContext } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { userContext } from "@/contexts/userContext";
import { getOnboardingState, saveOnboardingState, type OnboardingState } from "@/controllers/API/onboarding";

export const ONBOARDING_STATE_KEY = ["onboarding", "state"] as const;

/**
 * Setup-guide state shared by the guide page and the setup tab of the system check page.
 * Only the global super admin queries it; for anyone else `data` stays undefined.
 * `unfinished` drives the avatar menu's "not finished" mark (AC-05).
 */
export function useOnboardingState() {
    const { user } = useContext(userContext);
    const queryClient = useQueryClient();
    const query = useQuery({
        queryKey: ONBOARDING_STATE_KEY,
        queryFn: () => getOnboardingState(true),
        enabled: Boolean(user?.is_global_super),
        staleTime: 60_000,
    });
    const save = async (state: OnboardingState) => {
        const saved = await saveOnboardingState(state);
        queryClient.setQueryData(ONBOARDING_STATE_KEY, saved);
        return saved;
    };
    return {
        state: query.data,
        loading: query.isInitialLoading,
        error: query.error,
        refetch: () => query.refetch(),
        unfinished: Boolean(query.data && query.data.status !== "completed"),
        save,
    };
}
