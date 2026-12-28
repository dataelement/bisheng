import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { knowledgeFilesApi } from "@/controllers/API/knowledgeFiles";
import {
  readFileMetadata,
  readFilePartitions,
  readVersionChunks,
  updateVersionChunk,
  deleteVersionChunk,
  type SpaceChunk,
} from "@/controllers/API/knowledgeIndex";
import { getMyResourcePermissionsApi } from "@/controllers/API/permission";
import { readProcessingTarget } from "@/controllers/API/knowledgeProcessing";
import { knowledgeQueryKeys, type KnowledgeQueryScope } from "@/controllers/hooks/knowledge";
import { showApiError } from "@/controllers/request";
import useKnowledgeStore from "../useKnowledgeStore";

export function useSpaceFileDetail(scope: KnowledgeQueryScope, spaceId: number, fileId: number) {
  const instance = useId();
  const prefix = [...knowledgeQueryKeys.space(scope, spaceId), "file-detail", fileId, instance];
  const [page, setPage] = useState(1);
  const [keyword, setKeyword] = useState("");
  const [busy, setBusy] = useState(false);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [failedWrite, setFailedWrite] = useState<{ run: () => Promise<unknown>; message: string } | null>(null);
  const locked = useRef(false);
  const lifetime = useRef<AbortController | null>(null);
  const selectedChunkIndex = useKnowledgeStore((state) => state.selectedChunkIndex);
  useEffect(() => { useKnowledgeStore.getState().setSelectedBbox([]); }, [selectedChunkIndex]);
  const preview = useQuery({
    queryKey: [...prefix, "preview"],
    queryFn: () => knowledgeFilesApi.getSpaceFilePreview(spaceId, fileId),
    cacheTime: 0,
    retry: false,
  });
  const canRead = preview.isSuccess;
  const info = useQuery({
    queryKey: [...prefix, "info"],
    queryFn: () => readFileMetadata(fileId),
    enabled: canRead,
    cacheTime: 0,
    retry: false,
  });
  const chunks = useQuery({
    queryKey: [...prefix, "chunks", page, keyword],
    queryFn: () => readVersionChunks(spaceId, fileId, page, keyword),
    enabled: canRead,
    cacheTime: 0,
    retry: false,
  });
  const boxes = useQuery({
    queryKey: [...prefix, "boxes"],
    queryFn: () => readFilePartitions(fileId),
    enabled: canRead,
    cacheTime: 0,
    retry: false,
  });
  const permissions = useQuery({
    queryKey: [...prefix, "actions"],
    queryFn: () => getMyResourcePermissionsApi("knowledge_space", String(spaceId)),
    enabled: canRead,
    cacheTime: 0,
    retry: false,
  });
  useEffect(() => {
    if (!chunks.data) return;
    setDrafts((previous) => {
      const pending = Object.entries(previous).filter(
        ([index, text]) =>
          chunks.data.data.find((row) => row.metadata.chunk_index === Number(index))?.text !== text,
      );
      return pending.length === Object.keys(previous).length ? previous : Object.fromEntries(pending);
    });
  }, [chunks.data]);
  const hasEdit = permissions.isSuccess && permissions.data.actions.includes("edit");
  const target = useQuery({
    queryKey: [...prefix, "target"],
    queryFn: () => readProcessingTarget(spaceId, fileId),
    enabled: hasEdit,
    cacheTime: 0,
    retry: false,
  });
  // A failed attempt keeps the previous successful content in the index, but that
  // content is excluded from retrieval. Editing it would silently change nothing
  // users can search, so content writes stay closed while the file is not
  // retrievable — reprocessing must stay reachable, otherwise there is no way out.
  const retrievable = info.data?.retrievable !== false;
  const targetValid = target.data?.file_id === fileId && !target.isError;
  const canProcess = hasEdit && targetValid;
  const canEdit = canProcess && retrievable;
  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    const store = useKnowledgeStore.getState();
    store.setSelectedChunkIndex(-1);
    store.setSelectedBbox([]);
    store.setNeedCoverData({ index: -1, txt: "" });
    return () => {
      lifetime.current = null;
      controller.abort();
      const current = useKnowledgeStore.getState();
      current.setSelectedChunkIndex(-1);
      current.setSelectedBbox([]);
      current.setNeedCoverData({ index: -1, txt: "" });
    };
  }, []);
  const error =
    preview.error || info.error || chunks.error || boxes.error || permissions.error || target.error;
  useEffect(() => {
    if (error) showApiError(error);
  }, [error]);
  const handleWrite = async (operation: () => Promise<unknown>, onDeleted?: () => void) => {
    if (!lifetime.current || locked.current || !canEdit) return;
    locked.current = true;
    setBusy(true);
    try {
      await operation();
      if (!lifetime.current) return;
      onDeleted?.();
      setFailedWrite(null);
      const result = await chunks.refetch();
      if (lifetime.current && page > 1 && result.data && !result.data.data.length)
        setPage((value) => Math.max(1, value - 1));
    } catch (failure) {
      if (lifetime.current) {
        // The confirmation owns retries for deletes. A cancelled delete must not leave a retry action.
        if (onDeleted) throw failure;
        const error = showApiError(failure);
        setFailedWrite({ run: operation, message: error.message });
      }
    } finally {
      locked.current = false;
      if (lifetime.current) setBusy(false);
    }
  };
  const handleChange = (index: number, text: string) => {
    const chunk = chunks.data?.data.find((row) => row.metadata.chunk_index === index);
    if (!chunk || !text.trim() || !canEdit || locked.current || !lifetime.current) return;
    setDrafts((value) => ({ ...value, [index]: text }));
    const selection = useKnowledgeStore.getState();
    const selected = selection.selectedChunkIndex === index ? selection.selectedBbox : [];
    const updated: SpaceChunk = selected.length
      ? { ...chunk, metadata: { ...chunk.metadata, bbox: JSON.stringify({ chunk_bboxes: selected }) } }
      : chunk;
    return handleWrite(() => updateVersionChunk(spaceId, fileId, updated, text));
  };
  const handleDelete = (index: number, onDeleted: () => void) => {
    const chunk = chunks.data?.data.find((row) => row.metadata.chunk_index === index);
    if (chunk && canEdit) return handleWrite(() => deleteVersionChunk(spaceId, fileId, chunk), onDeleted);
  };
  return {
    preview,
    info,
    chunks,
    boxes,
    target,
    canEdit,
    canProcess,
    page,
    setPage,
    keyword,
    busy,
    drafts,
    failed: Boolean(failedWrite),
    failureMessage: failedWrite?.message,
    retryWrite: () => (failedWrite ? handleWrite(failedWrite.run) : undefined),
    setKeyword: (value: string) => {
      setPage(1);
      setKeyword(value);
    },
    handleChange,
    handleDelete,
    lifetime,
  };
}
