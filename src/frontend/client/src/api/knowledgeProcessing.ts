import request from "./request";

// Wire types mirror knowledge/domain/schemas/processing_job.py.
export type ProcessingKind = "embedding_rebuild" | "file_reprocess" | "file_resplit" | "metadata_schema_change" | "move_index" | "space_copy";
export type JobState = "accepted" | "running" | "succeeded" | "partial_failed" | "failed" | "obsolete";
export type ItemState = "pending" | "running" | "succeeded" | "failed" | "obsolete";

export interface ProcessingRetryRequest {
  idempotency_key: string;
  expected_job_revision: number;
}

export interface JobAccepted {
  job_id: string;
  accepted: true;
  state: JobState;
  reused: boolean;
}

export interface ProcessingJobRead {
  id: string;
  space_id: number;
  kind: ProcessingKind;
  state: JobState;
  revision: number;
  accepted_at: string;
  started_at: string | null;
  finished_at: string | null;
  total_count: number;
  succeeded_count: number;
  failed_count: number;
  pending_count: number;
  hidden_item_count: number;
  retryable: boolean;
  obsolete_reason: string | null;
  error_code: number | null;
}

export interface ProcessingItemRead {
  id: string;
  file_id: number | null;
  document_id: number | null;
  version_id: number | null;
  step: string;
  state: ItemState;
  attempt: number;
  error_code: number | null;
  message: string | null;
  retryable: boolean;
}

export type OperationItemType = "file" | "folder" | "space" | "model" | "version";
export interface OperationItem {
  id: number;
  type: OperationItemType;
  name: string | null;
}

export interface OperationInvalidItem {
  id?: number | null;
  type?: OperationItemType | null;
  name?: string | null;
  reason: string;
  error_code: number | null;
}

export interface OperationPrecheck {
  confirmation_id: string;
  plan_digest: string;
  expires_at: string;
  check_complete: boolean;
  can_execute: boolean;
  valid_items: OperationItem[];
  invalid_items: OperationInvalidItem[];
  impact: Readonly<Record<string, unknown>>;
  requires_skip_confirmation: boolean;
}

export interface PageData<T> {
  data: T[];
  total: number;
}

export interface PageQuery {
  page?: number;
  page_size?: number;
}
export interface ProcessingItemsQuery extends PageQuery { state?: ItemState; kind?: ProcessingKind }

type ApiEnvelope<T> = { status_code: number; status_message: string; data: T };

export class KnowledgeProcessingApiError extends Error {
  readonly status_code: number;
  readonly status_message: string;
  readonly data: unknown;

  constructor(envelope: ApiEnvelope<unknown>) {
    super(envelope.status_message);
    this.name = "KnowledgeProcessingApiError";
    this.status_code = envelope.status_code;
    this.status_message = envelope.status_message;
    this.data = envelope.data;
  }
}

function unwrap<T>(envelope: ApiEnvelope<T>): T {
  if (envelope.status_code !== 200) throw new KnowledgeProcessingApiError(envelope);
  return envelope.data;
}

const spacePath = (spaceId: number) => `/api/v1/knowledge/space/${spaceId}`;
const jobsPath = (spaceId: number) => `${spacePath(spaceId)}/processing-jobs`;
const jobPath = (spaceId: number, jobId: string) => `${jobsPath(spaceId)}/${encodeURIComponent(jobId)}`;

export async function getProcessingJob(
  spaceId: number,
  jobId: string,
  kind?: ProcessingKind,
): Promise<ProcessingJobRead> {
  return unwrap(
    await (kind
      ? request.get<ApiEnvelope<ProcessingJobRead>>(jobPath(spaceId, jobId), { params: { kind } })
      : request.get<ApiEnvelope<ProcessingJobRead>>(jobPath(spaceId, jobId))),
  );
}

export async function listProcessingItems(
  spaceId: number,
  jobId: string,
  query: ProcessingItemsQuery = {},
): Promise<PageData<ProcessingItemRead>> {
  return unwrap(
    await request.get<ApiEnvelope<PageData<ProcessingItemRead>>>(
      `${jobPath(spaceId, jobId)}/items`,
      { params: query },
    ),
  );
}

export async function retryProcessingJob(
  spaceId: number,
  jobId: string,
  command: ProcessingRetryRequest,
  kind?: ProcessingKind,
  managementTenant?: string,
): Promise<JobAccepted> {
  return unwrap<JobAccepted>(
    await (kind
      ? request.post(`${jobPath(spaceId, jobId)}/retry`, command, {
          params: { kind },
          headers: { "X-Management-Tenant": managementTenant },
        })
      : request.post(`${jobPath(spaceId, jobId)}/retry`, command)),
  );
}
