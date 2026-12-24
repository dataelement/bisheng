import { useQuery } from "@tanstack/react-query";
import pLimit from "p-limit";
import { useEffect, useRef, useState } from "react";
import { getChannelDetailApi, type Channel } from "~/api/channels";
import { isDemoId } from "~/mock/demo/ids";

const limitDetailLookups = pLimit(4);

export function useChannelCardDetail(channel: Channel, needsMetadata = false) {
    const cardRef = useRef<HTMLElement>(null);
    const [visible, setVisible] = useState(false);
    const listDescription = channel.description?.trim();
    const needsDetail = !isDemoId(channel.id) && (!listDescription || needsMetadata);

    useEffect(() => {
        const card = cardRef.current;
        if (!card || !needsDetail || visible) return;
        if (typeof IntersectionObserver === "undefined") {
            setVisible(true);
            return;
        }
        const observer = new IntersectionObserver(([entry]) => {
            if (entry.isIntersecting) {
                setVisible(true);
                observer.disconnect();
            }
        });
        observer.observe(card);
        return () => observer.disconnect();
    }, [needsDetail, visible]);

    const { data: detail } = useQuery({
        queryKey: ["channelHomeDetail", channel.id, channel.source_list],
        enabled: needsDetail && visible,
        queryFn: ({ signal }) => limitDetailLookups(async () => {
            if (signal?.aborted) return null;
            return getChannelDetailApi(channel.id, {
                signal, showError: false, skip403Redirect: true, skipMaintenance: true,
            });
        }),
        retry: false,
        refetchOnWindowFocus: false,
        staleTime: 5 * 60_000,
    });

    return { cardRef, detail, description: listDescription || detail?.description?.trim() };
}
