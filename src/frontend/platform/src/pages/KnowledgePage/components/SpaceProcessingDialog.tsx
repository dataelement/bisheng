import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import type { SpaceProcessingDialogProps } from "./processingDialogTypes";
import { KnowledgeDialogTable } from "@bisheng/knowledge";
import { Button, EmptyStateIllustration, Pagination, StateView } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Dialog } from "@/components/bs-ui/dialog";
import { getModelListApi } from "@/controllers/API/finetune";
import {
  knowledgeSpaceApi,
  type KnowledgeSpaceInfo,
  type OperationPrecheck,
  type ProcessingPrecheckRequest,
} from "@/controllers/API/knowledgeSpace";
import { readProcessingTarget, type FilePreviewChanges } from "@/controllers/API/knowledgeProcessing";
import {
  useKnowledgeProcessingActions,
  useKnowledgeProcessingJobs,
  useKnowledgeProcessingSettings,
  knowledgeQueryKeys,
} from "@/controllers/hooks/knowledge";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { createDshOperationId as createOperationId } from "@/util/dshOperationId";
import { showApiError } from "@/controllers/request";
import { ModelSelect } from "../../ModelPage/manage/tabs/WorkbenchModel";
import { embeddingGroups } from "./KnowledgeLibraryDialog";
import {
  ProcessingDefaultsEditor,
  processingDefaultsToDraft,
  validateProcessingDefaultsDraft,
  type ProcessingDefaultsDraft,
} from "./ProcessingDefaultsEditor";
import { SpaceProcessingProgress } from "./SpaceProcessingProgress";
import { SpaceProcessingJobsTable } from "./SpaceProcessingJobsTable";
import { SpaceProcessingLoading } from "./SpaceProcessingLoading";
import { SpacePanelFrame } from "./SpacePanelFrame";
import { SpaceProcessingActions } from "./SpaceProcessingActions";
import StepProgress from "@/components/bs-ui/step";
import { readFileMetadata } from "@/controllers/API/knowledgeIndex";
import {
  fileProcessingDefaults,
  fileProcessingOverrides,
  fileRuleScope,
} from "./fileProcessingRules";
import { FileProcessingPreview } from "./FileProcessingPreview";

export function SpaceProcessingDialog(props: SpaceProcessingDialogProps) {
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      {props.open && (
        <Content
          key={JSON.stringify([
            props.scope,
            props.spaceId,
            props.target,
            props.fileId,
            props.mode,
          ])}
          {...props}
        />
      )}
    </Dialog>
  );
}
export function SpaceProcessingPanel({
  presentation = "page",
  ...props
}: Omit<SpaceProcessingDialogProps, "open" | "onOpenChange">) {
  return (
    <Content
      key={JSON.stringify([
        props.scope,
        props.spaceId,
        props.mode,
        props.jobKind,
      ])}
      {...props}
      open
      presentation={presentation}
      onOpenChange={(open) => {
        if (!open) props.onBack?.();
      }}
    />
  );
}

function Content({
  scope,
  spaceId,
  mode,
  target,
  fileId,
  includeCopies = false,
  jobKind,
  hideTitle = false,
  fill = false,
  onOpenChange,
  onSaved,
  presentation,
}: SpaceProcessingDialogProps) {
  const { t, i18n } = useTranslation("knowledge");
  const inlineEmbedding = presentation === "inline" && mode === "embedding";
  const invalidReason = (reason: string) =>
    i18n.exists(`knowledge:batch.reason_${reason}`)
      ? t(`batch.reason_${reason}`)
      : t("f118.processing_unavailable");
  const actions = useKnowledgeProcessingActions(scope, spaceId);
  const instance = useId();
  const configured = useQuery<KnowledgeSpaceInfo>({
    queryKey: [
      ...knowledgeQueryKeys.info(scope, spaceId),
      "processing-opening",
      instance,
    ],
    queryFn: () => knowledgeSpaceApi.getSpaceInfo(spaceId),
    enabled: mode === "embedding" && Boolean(scope.identityKey),
    cacheTime: 0,
    retry: false,
  });
  const [jobsPage, setJobsPage] = useState(1);
  const paginationLocale = usePaginationLocale();
  const settings = useKnowledgeProcessingSettings(
    mode === "file" ? scope : { ...scope, identityKey: "" },
    spaceId,
  );
  const models = useQuery({
    queryKey: [...knowledgeQueryKeys.scope(scope), "embedding-candidates"],
    queryFn: async () => embeddingGroups(await getModelListApi()),
    enabled: mode === "embedding" && Boolean(scope.identityKey),
  });
  const jobs = useKnowledgeProcessingJobs(
    mode === "jobs" ? scope : { ...scope, identityKey: "" },
    spaceId,
    {
      page: jobsPage,
      page_size: 20,
      ...(jobKind ? { kind: jobKind } : {}),
    },
  );
  const copies = useKnowledgeProcessingJobs(
    includeCopies && mode === "jobs" ? scope : { ...scope, identityKey: "" },
    spaceId,
    { page: jobsPage, page_size: 20, kind: "space_copy" },
  );
  const [model, setModel] = useState("");
  const modelInitialized = useRef(false);
  useEffect(() => {
    if (!modelInitialized.current && configured.data) {
      modelInitialized.current = true;
      setModel(String(configured.data.model ?? ""));
    }
  }, [configured.data]);
  const actualFileId = fileId ?? target?.file_id;
  const file = useQuery({
    queryKey: [
      ...knowledgeQueryKeys.space(scope, spaceId),
      "processing-file",
      actualFileId,
      instance,
    ],
    queryFn: async () => {
      if (!actualFileId) throw new Error("Missing processing file");
      await readProcessingTarget(spaceId, actualFileId);
      return readFileMetadata(actualFileId);
    },
    enabled: mode === "file" && Boolean(actualFileId && scope.identityKey),
    retry: false,
    cacheTime: 0,
  });
  const filePreview = useRef<FilePreviewChanges | undefined>(undefined);
  const [previewReady, setPreviewReady] = useState(false);
  const draftInitialized = useRef(false);
  const [draft, setDraft] = useState<ProcessingDefaultsDraft | null>(null);
  const [plan, setPlan] = useState<{
    result: OperationPrecheck;
    key: string;
  } | null>(null);
  const [job, setJob] = useState<{
    id: string;
    space: number;
    kind?: "space_copy" | "move_index";
  } | null>(null);
  const [busy, setBusy] = useState(false),
    [completed, setCompleted] = useState(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    if (draftInitialized.current || !settings.data || !file.data) return;
    try {
      setDraft(
        processingDefaultsToDraft(
          fileProcessingDefaults(settings.data.effective_defaults, file.data),
        ),
      );
      draftInitialized.current = true;
    } catch (error) {
      showApiError(error);
    }
  }, [settings.data, file.data]);
  useEffect(() => {
    const error =
      file.error ||
      settings.error ||
      models.error ||
      jobs.error ||
      copies.error ||
      configured.error;
    if (error) showApiError(error);
  }, [
    file.error,
    settings.error,
    models.error,
    jobs.error,
    copies.error,
    configured.error,
  ]);
  const validation = draft ? validateProcessingDefaultsDraft(draft) : null;
  const handleReview = async () => {
    if (busy || (mode === "embedding" && !configured.isSuccess)) return;
    setBusy(true);
    try {
      let result: OperationPrecheck;
      {
        let request: ProcessingPrecheckRequest;
        if (mode === "embedding")
          request = {
            kind: "embedding_rebuild",
            parameters: {
              embedding_model_id:
                /^[1-9]\d*$/.test(model) && Number.isSafeInteger(Number(model))
                  ? Number(model)
                  : null,
            },
          };
        else {
          if (!validation?.ok || !file.data) return;
          const actualTarget =
            target ??
            (fileId ? await readProcessingTarget(spaceId, fileId) : null);
          if (!alive.current || !actualTarget) return;
          request = {
            kind: "file_reprocess",
            targets: [actualTarget],
            parameters: {
              overrides: fileProcessingOverrides(validation.value, file.data),
            },
          };
        }
        result = await actions.precheck(request);
      }
      if (alive.current) {
        filePreview.current = undefined;
        setPreviewReady(false);
        setPlan({ result, key: createOperationId() });
      }
    } catch (error) {
      if (alive.current) showApiError(error);
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const handleConfirm = async () => {
    if (
      !plan ||
      busy ||
      !plan.result.can_execute ||
      !plan.result.check_complete
    )
      return;
    setBusy(true);
    const request = {
      confirmation_id: plan.result.confirmation_id,
      plan_digest: plan.result.plan_digest,
      idempotency_key: plan.key,
      ...(filePreview.current && { file_preview: filePreview.current }),
    };
    try {
      const result = await actions.createJob(request);
      if (!alive.current) return;
      if ("completed" in result) setCompleted(result.completed);
      else setJob({ id: result.job_id, space: spaceId });
      onSaved?.();
    } catch (error) {
      if (alive.current) showApiError(error);
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const showReview = !job && !completed && mode !== "jobs";
  const title = t(
    mode === "jobs" && jobKind === "space_copy"
      ? "space_copy_ui.tasks"
      : mode === "jobs" && jobKind === "move_index"
        ? "move.jobs"
        : `f118.processing_title_${mode}`,
  );
  const jobRows = [...(jobs.data?.data ?? []), ...(copies.data?.data ?? [])];
  return (
    <SpacePanelFrame
      title={title}
      presentation={presentation}
      centered={mode === "file"}
      hideTitle={hideTitle || inlineEmbedding}
      fill={fill}
      busy={busy}
      className="max-h-[85vh] sm:max-w-[960px] overflow-y-auto"
      footer={
        (showReview || presentation !== "inline") &&
        (mode === "file" && showReview ? (
          <>
            <Button
              variant="outlined"
              disabled={busy}
              onClick={() => {
                if (plan) {
                  filePreview.current = undefined;
                  setPlan(null);
                  setPreviewReady(false);
                } else onOpenChange(false);
              }}
            >
              {t(plan ? "previousStep" : "back")}
            </Button>
            <Button
              loading={busy}
              disabled={
                busy ||
                !validation?.ok ||
                !file.isSuccess ||
                Boolean(
                  plan &&
                  (!plan.result.can_execute ||
                    !plan.result.check_complete ||
                    !previewReady),
                )
              }
              onClick={() => {
                void (plan ? handleConfirm() : handleReview());
              }}
            >
              {t(
                plan
                  ? "f118.processing_replace_chunks"
                  : "f118.processing_preview_chunks",
              )}
            </Button>
          </>
        ) : (
          <SpaceProcessingActions
            busy={busy}
            showReview={showReview}
            reviewDisabled={
              busy || (mode === "embedding" && !configured.isSuccess)
            }
            hasPlan={Boolean(plan)}
            canExecute={Boolean(
              plan?.result.can_execute && plan.result.check_complete,
            )}
            onClose={
              presentation && mode !== "file"
                ? undefined
                : () => onOpenChange(false)
            }
            onReview={() => {
              void handleReview();
            }}
            onConfirm={() => {
              void handleConfirm();
            }}
            onReviewAgain={() => setPlan(null)}
          />
        ))
      }
    >
      {mode === "file" && (
        <StepProgress
          align="center"
          currentStep={job || completed ? 3 : plan ? 2 : 1}
          labels={[
            t("segmentStrategy"),
            t("textComparison"),
            t("dataProcessing"),
          ]}
        />
      )}
      {showReview && !inlineEmbedding && (
        <p>
          {t(
            mode === "file"
              ? "f118.processing_overwrite_warning"
              : "f118.processing_rebuild_notice",
          )}
        </p>
      )}
      {job ? (
        <SpaceProcessingProgress
          scope={scope}
          spaceId={job.space}
          jobId={job.id}
          kind={job.kind}
          onCompleted={onSaved}
          onBack={mode === "jobs" ? () => setJob(null) : undefined}
          fill={fill}
        />
      ) : completed ? (
        <p>{t("completed")}</p>
      ) : mode === "jobs" ? (
        <>
          {jobs.isInitialLoading && (
            <SpaceProcessingLoading className={fill ? "min-h-0 flex-1" : undefined} />
          )}
          {jobs.isError && (
            <Button
              onClick={() => {
                void jobs.refetch();
              }}
            >
              {t("retry")}
            </Button>
          )}
          {!jobs.isInitialLoading &&
            !jobs.isError &&
            !jobs.data?.total &&
            !copies.data?.total && (
              <StateView
                size="page"
                className={fill ? "min-h-0 flex-1" : undefined}
                image={<EmptyStateIllustration />}
                title={t(
                  jobKind === "move_index" ? "move.no_jobs" : "detail.no_jobs",
                )}
              />
            )}
          {!!jobRows.length && (
            <SpaceProcessingJobsTable
              title={title}
              jobs={jobRows}
              scrollable={fill}
              onSelect={(row) => setJob({
                id: row.id,
                space: spaceId,
                ...(row.kind === "space_copy" || row.kind === "move_index"
                  ? { kind: row.kind }
                  : {}),
              })}
            />
          )}
        </>
      ) : (
        <>
          <fieldset
            disabled={busy || Boolean(plan)}
            className={
              inlineEmbedding
                ? "min-w-0 space-y-4 [&_.bisheng-label]:mb-2 [&_.bisheng-label]:text-body [&_.bisheng-label]:text-text-1"
                : "space-y-4"
            }
          >
            {mode === "embedding" && (
              <>
                <ModelSelect
                  label={t("f118.embedding_model")}
                  value={model}
                  close
                  options={models.data ?? []}
                  onChange={(value: string) => {
                    modelInitialized.current = true;
                    setModel(value);
                  }}
                />
                {inlineEmbedding && (
                  <p className="text-body text-text-3">
                    {t("f118.processing_rebuild_notice")}
                  </p>
                )}
                {configured.isInitialLoading && (
                  <LoadingState label={t("f118.loading_space")} className="min-h-32" />
                )}
                {configured.isError && (
                  <div role="alert">
                    <p>{t("f118.load_failed")}</p>
                    <Button
                      onClick={() => {
                        void configured.refetch();
                      }}
                    >
                      {t("retry")}
                    </Button>
                  </div>
                )}
              </>
            )}
            {mode === "file" && (
              <>
                {draft && file.data && !plan && (
                  <ProcessingDefaultsEditor
                    value={draft}
                    onChange={setDraft}
                    fileScope={fileRuleScope(file.data)}
                    fileSuffix={file.data.file_name
                      ?.split(".")
                      .pop()
                      ?.toLowerCase()}
                  />
                )}
              </>
            )}
          </fieldset>
          {mode === "file" && (file.isError || settings.isError) && !plan && (
            <Button
              onClick={() => {
                void file.refetch();
                void settings.refetch();
              }}
            >
              {t("retry")}
            </Button>
          )}
          {mode === "file" &&
            plan?.result.can_execute &&
            validation?.ok &&
            file.data &&
            actualFileId && (
              <div ref={(element) => { element?.toggleAttribute("inert", busy); }}>
                <FileProcessingPreview
                  scope={scope}
                  spaceId={spaceId}
                  fileId={actualFileId}
                  file={file.data}
                  defaults={validation.value}
                  processing={{
                    reference: {
                      confirmation_id: plan.result.confirmation_id,
                      plan_digest: plan.result.plan_digest,
                    },
                    onChange: (preview) => { filePreview.current = preview; },
                  }}
                  onReady={setPreviewReady}
                />
              </div>
            )}

          {plan && (
            <section className="space-y-3">
              {mode !== "file" && (
                <p>
                  {t("f118.processing_review", {
                    valid: plan.result.valid_items.length,
                    invalid: plan.result.invalid_items.length,
                  })}
                </p>
              )}
              {!!plan.result.invalid_items.length && (
                <KnowledgeDialogTable
                  caption={t("batch.invalid")}
                  columns={[
                    { label: t("batch.column_name") },
                    { label: t("batch.column_reason") },
                  ]}
                  rows={plan.result.invalid_items.map((item, index) => ({
                    key: index,
                    cells: [
                      item.name ?? t("f118.processing_unavailable"),
                      invalidReason(item.reason),
                    ],
                  }))}
                />
              )}
            </section>
          )}
        </>
      )}
      {mode === "jobs" &&
        !job &&
        Math.max(jobs.data?.total ?? 0, copies.data?.total ?? 0) > 20 && (
          <Pagination
            className="shrink-0"
            current={jobsPage}
            total={Math.max(jobs.data?.total ?? 0, copies.data?.total ?? 0)}
            pageSize={20}
            onChange={setJobsPage}
            locale={paginationLocale}
          />
        )}
    </SpacePanelFrame>
  );
}
