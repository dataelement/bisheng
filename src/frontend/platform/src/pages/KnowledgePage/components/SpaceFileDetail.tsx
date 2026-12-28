import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, Pagination, SearchInput, Tag, Tooltip } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { FileIcon, type FileType } from "@/components/bs-icons/file";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import type { KnowledgeSpaceChild } from "@/controllers/API/knowledgeSpace";
import type { KnowledgeQueryScope } from "@/controllers/hooks/knowledge";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import PreviewFile from "./PreviewFile";
import PreviewParagraph from "./PreviewParagraph";
import { SpaceFileMetadataDialog } from "./SpaceFileMetadataDialog";
import { SpaceProcessingDialog } from "./SpaceProcessingDialog";
import { useSpaceFileDetail } from "./useSpaceFileDetail";
interface SpaceFileDetailProps {
  scope: KnowledgeQueryScope;
  spaceId: number;
  fileId: number;
  initialFile?: KnowledgeSpaceChild;
  onBack: () => void;
  onProcess: () => void;
}
function safeBbox(value: string | null | undefined): string {
  if (!value) return "";
  try {
    return Array.isArray(JSON.parse(value)?.chunk_bboxes) ? value : "";
  } catch {
    return "";
  }
}
export function SpaceFileDetail({ scope, spaceId, fileId, initialFile, onBack, onProcess }: SpaceFileDetailProps) {
  const { t } = useTranslation("knowledge");
  const locale = usePaginationLocale();
  const model = useSpaceFileDetail(scope, spaceId, fileId);
  const [metadataOpen, setMetadataOpen] = useState(false);
  const [processingOpen, setProcessingOpen] = useState(false);
  const raw = model.info.data ?? initialFile;
  // Waiting (5), processing (1) and rebuilding (4) files reject a reprocess plan
  // on the backend (10999), so the entry explains that instead of letting the
  // user configure a strategy and hit the conflict at review time.
  const fileProcessing = raw?.status === 1 || raw?.status === 4 || raw?.status === 5;
  // `status` answers "how did the latest attempt end"; the chunks below may still
  // be the previous successful result. Say which of the two the user is looking
  // at instead of letting the failed badge and the content contradict each other.
  const violation = raw?.status === 7;
  const failedAttempt = raw?.status === 3 || raw?.status === 6 || violation;
  const retainedContent = (model.chunks.data?.total ?? 0) > 0;
  // Do not claim "no retrievable content" while the chunk read is still in flight.
  const contentKnown = !model.chunks.isInitialLoading && !model.chunks.isError;
  const notRetrievable = model.info.data?.retrievable === false;
  const notice = violation
    ? contentKnown
      ? retainedContent
        ? t("f118.content_notice_violation")
        : t("f118.content_notice_violation_empty")
      : ""
    : failedAttempt
      ? contentKnown
        ? retainedContent
          ? t("f118.content_notice_failed_retained")
          : t("f118.content_notice_failed_empty")
        : ""
      : notRetrievable
        ? t("f118.content_notice_not_retrievable")
        : "";
  const name = model.preview.isSuccess ? (raw?.file_name ?? t("detail.file_title", { id: fileId })) : "";
  const file = useMemo(
    () => ({
      ...raw,
      id: fileId,
      name,
      fileName: name,
      fileType: raw?.parse_type ?? "",
      suffix: raw?.file_name?.includes(".")
        ? (raw.file_name.split(".").pop()?.toLowerCase() ?? "txt")
        : "txt",
    }),
    [raw, fileId, name],
  );
  const chunks = useMemo(
    () =>
      (model.chunks.data?.data ?? []).map((row) => ({
        text: model.drafts[row.metadata.chunk_index] ?? row.text ?? "",
        chunkIndex: row.metadata.chunk_index,
        bbox: safeBbox(row.metadata.bbox),
      })),
    [model.chunks.data, model.drafts],
  );
  const handleDelete = (index: number) =>
    bsConfirm({
      title: t("f118.index_delete_chunk"),
      desc: t("f118.index_delete_chunk"),
      signal: model.lifetime.current?.signal,
      onOk: (close) => model.handleDelete(index, close),
    });
  return (
    <section
      className="flex h-full min-h-0 flex-col"
      aria-label={t("detail.file_editor")}
    >
      <header className="flex flex-wrap items-center justify-between gap-3 py-4">
        <div className="flex min-w-0 items-center gap-2">
          <Tooltip content={t("back")}>
            <Button variant="text" color="default" iconOnly aria-label={t("back")} onClick={onBack}>
              <Outlined.ArrowLeft />
            </Button>
          </Tooltip>
          <FileIcon type={file.suffix as FileType} className="size-6 shrink-0" />
          <h1 className="truncate text-heading-sm font-medium">{name}</h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SearchInput
            className="w-60"
            aria-label={t("segment.searchSegments")}
            placeholder={t("segment.searchSegments")}
            disabled={model.busy || model.failed}
            value={model.keyword}
            onChange={(event) => model.setKeyword(event.target.value)}
          />
          {model.canProcess && (
            <>
              {model.canEdit && (
                <Button
                  variant="outlined"
                  color="default"
                  disabled={!model.info.isSuccess || model.busy}
                  onClick={() => setMetadataOpen(true)}
                >
                  {t("metadialog.title")}
                </Button>
              )}
              <Tooltip
                content={t("f118.processing_conflict_file_parsing")}
                disabled={!fileProcessing}
              >
                <Button
                  disabled={fileProcessing || model.busy || model.failed}
                  onClick={onProcess}
                >
                  {t("segment.adjustStrategy")}
                </Button>
              </Tooltip>
            </>
          )}
        </div>
      </header>
      {notice && (
        <div
          role="status"
          className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-base bg-bg-page px-3 py-2 text-body text-text-2"
        >
          <span className="flex min-w-0 items-center gap-2">
            {typeof model.info.data?.version_no === "number" && (
              <Tag size="small" className="shrink-0">{`V${model.info.data.version_no}`}</Tag>
            )}
            <span className="min-w-0">{notice}</span>
          </span>
          {failedAttempt && model.canProcess && (
            <Button
              variant="outlined"
              color="default"
              disabled={!model.canProcess || model.busy}
              onClick={() => setProcessingOpen(true)}
            >
              {t("f118.processing_kind_file_reprocess")}
            </Button>
          )}
        </div>
      )}
      {model.failed && (
        <div role="alert" className="flex items-center gap-2">
          <p>{t("detail.save_failed")} {model.failureMessage}</p>
          <Button
            variant="text"
            disabled={model.busy}
            onClick={() => {
              void model.retryWrite();
            }}
          >
            {t("retry")}
          </Button>
        </div>
      )}
      {model.preview.isError ? (
        <div role="alert">
          <p>{t("f118.load_failed")}</p>
          <Button
            onClick={() => {
              void model.preview.refetch();
            }}
          >
            {t("retry")}
          </Button>
        </div>
      ) : !model.preview.data ? (
        <LoadingState label={t("loading")} className="min-h-32" />
      ) : (
        <>
          <div className="flex min-h-0 flex-1 gap-3 bg-background-main" aria-busy={model.busy}>
            <PreviewFile
              key={fileId}
              file={file}
              rawFiles={[file]}
              partitions={model.boxes.data ?? {}}
              chunks={chunks}
              setChunks={() => undefined}
              step={3}
              edit={model.canEdit && !model.busy && !model.failed}
              urlState={{
                load: true,
                url: model.preview.data.preview_url || model.preview.data.original_url,
              }}
              previewUrl={model.preview.data.preview_url || model.preview.data.original_url}
              previewData={model.preview.data}
            />
            <div className="flex min-h-0 min-w-0 flex-1 flex-col pr-3">
              {model.chunks.isError ? (
                <div role="alert" className="p-4">
                  <p>{t("f118.load_failed")}</p>
                  <Button
                    onClick={() => {
                      void model.chunks.refetch();
                    }}
                  >
                    {t("retry")}
                  </Button>
                </div>
              ) : (
                <PreviewParagraph
                  key={`${fileId}:${model.chunks.dataUpdatedAt}`}
                  fileId={String(fileId)}
                  previewCount={chunks.length}
                  page={model.page}
                  edit={model.canEdit && !model.busy && !model.failed}
                  canDelete={model.canEdit && !model.busy && !model.failed}
                  fileSuffix={file.suffix}
                  loading={model.chunks.isInitialLoading || model.busy}
                  chunks={chunks}
                  className="min-h-0 flex-1 pb-4"
                  onDel={handleDelete}
                  onChange={model.handleChange}
                />
              )}
            </div>
          </div>
          <div className="py-3">
            <Pagination
              current={model.page}
              pageSize={10}
              total={model.chunks.data?.total ?? 0}
              disabled={model.busy || model.failed}
              onChange={model.setPage}
              locale={locale}
              showTotal
            />
          </div>
        </>
      )}
      {metadataOpen && model.canEdit && model.info.data && (
        <SpaceFileMetadataDialog
          scope={scope}
          spaceId={spaceId}
          fileId={fileId}
          info={model.info.data}
          onClose={() => setMetadataOpen(false)}
          onSaved={() => model.info.refetch()}
        />
      )}
      <SpaceProcessingDialog
        scope={scope}
        spaceId={spaceId}
        fileId={fileId}
        mode="file"
        open={processingOpen && model.canProcess}
        onOpenChange={setProcessingOpen}
        onSaved={() => {
          void model.chunks.refetch();
        }}
      />
    </section>
  );
}
