import request from "~/api/request";
import * as api from "./knowledgeProcessing";
import type { JobAccepted, ProcessingJobRead } from "./knowledgeProcessing";

jest.mock("~/api/request", () => ({
  __esModule: true,
  default: {
    get: jest.fn(),
    post: jest.fn(),
  },
}));

const transport = request as jest.Mocked<typeof request>;
const envelope = <T,>(data: T) => ({ status_code: 200, status_message: "SUCCESS", data });
const job: ProcessingJobRead = {
  id: "job-a", space_id: 3, kind: "move_index", state: "partial_failed", revision: 4,
  accepted_at: "2026-11-06T10:00:00Z", started_at: "2026-11-06T10:01:00Z", finished_at: null,
  total_count: 3, succeeded_count: 1, failed_count: 1, pending_count: 1, hidden_item_count: 1,
  retryable: true, obsolete_reason: null, error_code: null,
};

beforeEach(() => jest.clearAllMocks());

it("keeps filtered item pagination, revisions and hidden item redaction", async () => {
  const item = { id: "item-a", file_id: null, document_id: null, version_id: null, step: "parse", state: "failed", attempt: 2, error_code: 10996, message: null, retryable: true };
  const items = { data: [item], total: 1 };
  const itemQuery = { page: 1, page_size: 20, state: "failed" as const };
  transport.get.mockResolvedValueOnce(envelope(job)).mockResolvedValueOnce(envelope(items));
  expect(await api.getProcessingJob(3, "job-a")).toBe(job);
  expect(await api.listProcessingItems(3, "job-a", itemQuery)).toBe(items);
  expect(transport.get).toHaveBeenNthCalledWith(1, "/api/v1/knowledge/space/3/processing-jobs/job-a");
  expect(transport.get).toHaveBeenNthCalledWith(2, "/api/v1/knowledge/space/3/processing-jobs/job-a/items", { params: itemQuery });
  expect(item).not.toHaveProperty("name");
  expect(job.hidden_item_count).toBe(1);
});

it("retries the original job with only its revision and idempotency key", async () => {
  const command = { idempotency_key: "retry-a", expected_job_revision: 4 };
  const accepted: JobAccepted = { job_id: "job-a", accepted: true, state: "running", reused: true };
  transport.post.mockResolvedValueOnce(envelope(accepted));
  expect(await api.retryProcessingJob(3, "job-a", command)).toBe(accepted);
  expect(transport.post).toHaveBeenCalledWith("/api/v1/knowledge/space/3/processing-jobs/job-a/retry", command);
});

it("preserves status_code, status_message and data when a business envelope fails", async () => {
  const error = { status_code: 18087, status_message: "Plan changed", data: { reason: "reference_changed", confirmation_id: null } };
  transport.post.mockResolvedValueOnce(error);
  await expect(api.retryProcessingJob(3, "job-a", { idempotency_key: "retry-a", expected_job_revision: 4 })).rejects.toMatchObject(error);
  expect(transport.post).toHaveBeenCalledTimes(1);
});

it("propagates a rejected request unchanged instead of returning an empty page", async () => {
  const failure = { status_code: 10994, status_message: "Coverage unavailable", data: { reason: "not_ready" } };
  transport.get.mockRejectedValueOnce(failure);
  await expect(api.listProcessingItems(3, "job-a", { page: 1, page_size: 20 })).rejects.toBe(failure);
});
