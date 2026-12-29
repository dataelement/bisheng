import { isAccessExpired, nativeApiPath } from '@bisheng/api-client';
import { requiresManagementScope, managementRequestScope, guardManagementResponse } from "./managementScope";
import request, {
  platformAuth,
  handleRequestError,
  handleRequestResponse,
  requestAuthHeaders,
  bootstrapManagementRequestScope,
} from "./request";

export async function requestStream(
  url: string,
  signal?: AbortSignal,
  retried = false,
): Promise<ReadableStream<Uint8Array>> {
  if (platformAuth.native) url = nativeApiPath(url, request.defaults.baseURL) ?? url;
  const sharedBase = (request.defaults.baseURL || "/").replace(/\/?$/, "/");
  const target = new URL(
    url.replace(/^\//, ""),
    new URL(sharedBase, location.origin),
  );
  await platformAuth.settled();
  const scoped = requiresManagementScope("POST", url, request.defaults.baseURL);
  if (scoped) await bootstrapManagementRequestScope();
  const snapshot = scoped ? managementRequestScope() : null;
  const config = { url, method: "post", managementScopeSnapshot: snapshot, nativeSeq: platformAuth.native?.seq };
  platformAuth.assertCurrentSession();
  let response: Response;
  try {
    response = await fetch(target, {
      method: "POST",
      credentials: "include",
      signal: platformAuth.native?.signal(signal) ?? signal,
      headers: {
        ...requestAuthHeaders(url),
        ...(snapshot === null ? {} : {"X-Management-Tenant": String(snapshot)}),
        "Content-Type": "application/json",
        Accept: "application/x-ndjson",
      },
      body: "{}",
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    await handleRequestError({ config, message: "Network unavailable" });
    throw new Error("Stream unavailable");
  }
  if (
    response.ok &&
    response.headers.get("content-type")?.startsWith("application/x-ndjson") &&
    response.body
  ) {
    try {
      if (scoped) guardManagementResponse(
        {"x-management-tenant": response.headers.get("x-management-tenant") ?? undefined},
        snapshot,
      );
    } catch (error) {
      await response.body.cancel();
      await handleRequestError({ config, status_code: 19704 });
      throw error;
    }
    platformAuth.noteBusinessActivity();
    return response.body;
  }
  const reader = response.body?.getReader();
  let text = "";
  let size = 0;
  const decoder = new TextDecoder();
  try {
    while (reader) {
      const item = await reader.read();
      if (item.done) break;
      size += item.value.byteLength;
      if (size > 65536) break;
      text += decoder.decode(item.value, { stream: true });
    }
  } finally {
    await reader?.cancel();
    reader?.releaseLock();
  }
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    data = {
      status_code: response.status,
      status_message: "Stream unavailable",
    };
  }
  if (!platformAuth.native && isAccessExpired(data) && !retried && await platformAuth.refresh()) {
    return requestStream(url, signal, true);
  }
  if (response.ok) {
    await handleRequestResponse({
      config,
      status: response.status,
      data,
      request: { responseURL: target.href },
    });
  } else {
    await handleRequestError({
      config,
      response: { status: response.status, data },
      message: "Stream unavailable",
    });
  }
  throw new Error("Unexpected stream response");
}
