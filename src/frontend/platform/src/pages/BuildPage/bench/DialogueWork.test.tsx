import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { userContext } from "@/contexts/userContext";
import DialogueWork from "./DialogueWork";
vi.mock("@/contexts/userContext", async () => ({ userContext: (await import("react")).createContext({ user: {} }) }));
vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key, i18n: { loadNamespaces: vi.fn() } }),
}));
vi.mock("./index", () => ({ default: ({ scopeVersion = 0 }: { scopeVersion?: number }) => <div>Home {scopeVersion}</div> }));
vi.mock("./KnowledgeSpace", () => ({
    default: ({ scopeVersion = 0 }: { scopeVersion?: number }) => <div>Knowledge {scopeVersion}</div>,
}));
vi.mock("./Subscribe", () => ({
    default: ({ scopeVersion = 0 }: { scopeVersion?: number }) => <div>Subscribe {scopeVersion}</div>,
}));
vi.mock("./AppCenter", () => ({
    AppCenter: ({ scopeVersion = 0 }: { scopeVersion?: number }) => <div>Apps {scopeVersion}</div>,
}));
it("switches panels without a second page-specific tenant selector", async () => {
    const user = userEvent.setup();
    render(<DialogueWork />);
    expect(screen.getByText("Home 0")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "bench.knowledgeSpace" }));
    expect(screen.getByText("Knowledge 0")).toBeInTheDocument();
    expect(screen.queryByText("Home 0")).toBeNull();
    expect(screen.queryByRole("button", { name: "Change scope" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "bench.subscribe" }));
    expect(screen.getByText("Subscribe 0")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "bench.appCenter" }));
    expect(screen.getByText("Apps 0")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "bench.home" }));
    expect(screen.getByText("Home 0")).toBeInTheDocument();
});

vi.mock("@/contexts/locationContext", async () => ({
    locationContext: (await import("react")).createContext({ appConfig: { multiTenantEnabled: true } }),
}));
vi.mock("@/pages/SystemPage/dsh/DshTenantScope", () => ({
    DshTenantScope: ({ children }: { children: (id: number) => React.ReactNode }) => children(23),
}));
vi.mock("./navigation/NavigationEditor", () => ({
    NavigationEditor: ({ tenantId }: { tenantId: number }) => <div>Layout for {tenantId}</div>,
}));


it.each([{ is_global_super: true }, { is_child_admin: true }])("opens navigation as the first selected tab for %j", async identity => {
    const user = userEvent.setup();
    render(<userContext.Provider value={{ user: identity } as React.ContextType<typeof userContext>}><DialogueWork /></userContext.Provider>);
    expect(screen.getAllByRole("tab")).toHaveLength(5);
    expect(screen.getAllByRole("tab")[0]).toBe(screen.getByRole("tab", { name: "enterpriseNav.title", selected: true }));
    expect(await screen.findByText("Layout for 23")).toBeInTheDocument();
    expect(screen.queryByText("Home 0")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "bench.home" }));
    expect(screen.queryByText("Layout for 23")).toBeNull();
    expect(screen.getByText("Home 0")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "enterpriseNav.title" }));
    expect(await screen.findByText("Layout for 23")).toBeInTheDocument();
});

it("does not delegate publication to ordinary workbench editors", () => {
    render(<DialogueWork />);
    expect(screen.queryByRole("tab", { name: "enterpriseNav.title" })).toBeNull();
    expect(screen.getAllByRole("tab")).toHaveLength(4);
    expect(screen.getAllByRole("tab")[0]).toBe(screen.getByRole("tab", { name: "bench.home", selected: true }));
});
