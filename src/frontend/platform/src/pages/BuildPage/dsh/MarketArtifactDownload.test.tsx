import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import request from "@/controllers/request";
import { acceptManagementScope } from "@/controllers/managementScope";
import { MarketArtifactDownload } from "./MarketArtifactDownload";

const originalAdapter = request.defaults.adapter;
const createObjectURL = vi.fn(() => "blob:download");

beforeEach(() => {
    acceptManagementScope(7);
    vi.stubGlobal("URL", class extends URL {
        static createObjectURL = createObjectURL;
        static revokeObjectURL = vi.fn();
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    createObjectURL.mockClear();
});
afterEach(() => {
    request.defaults.adapter = originalAdapter;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    acceptManagementScope(null);
});

it.each(["plugins", "workbenches"] as const)("downloads %s through the verified management scope with the Home identity pin", async resource => {
    const data = new Blob(["package"], { type: "application/gzip" });
    const adapter = vi.fn(async config => ({ config, status: 200, statusText: "OK", headers: { "x-management-tenant": "7" }, data }));
    request.defaults.adapter = adapter;
    render(<MarketArtifactDownload resource={resource} id="one" versionId="v" tenant={1} />);
    fireEvent.click(screen.getByRole("button", { name: "download" }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledWith(data));
    const config = adapter.mock.calls[0][0];
    expect(config.url).toBe(`/api/v1/dsh/market/admin/${resource}/one/versions/v/artifact`);
    expect(config.headers["X-Management-Tenant"]).toBe("7");
    expect(config.headers["x-dsh-market-tenant"]).toBe("1");
    expect(config.responseType).toBe("blob");
});

it("cancels an in-flight download when its tenant view is retired", async () => {
    let finish!: () => void;
    let signal: AbortSignal | undefined;
    request.defaults.adapter = async config => {
        signal = config.signal as AbortSignal;
        await new Promise<void>(resolve => { finish = resolve; });
        return { config, status: 200, statusText: "OK", headers: { "x-management-tenant": "7" }, data: new Blob(["old tenant"]) };
    };
    const view = render(<MarketArtifactDownload resource="plugins" id="one" versionId="v" tenant={1} />);
    fireEvent.click(screen.getByRole("button", { name: "download" }));
    await waitFor(() => expect(signal).toBeDefined());
    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => { finish(); });
    expect(createObjectURL).not.toHaveBeenCalled();
});
