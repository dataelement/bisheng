import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ChannelRole, getChannelDetailApi, type Channel, type ChannelDetailResponse } from "~/api/channels";
import { ChannelInfoCard } from "./ChannelInfoCard";

jest.mock("~/api/channels", () => ({ ChannelRole: { MEMBER: "member" }, getChannelDetailApi: jest.fn() }));
jest.mock("p-limit", () => () => (work: () => Promise<unknown>) => work());
jest.mock("~/hooks", () => ({ useLocalize: () => (key: string) => key }));
jest.mock("~/mock/demo/DemoTag", () => ({ DemoTag: () => null }));
jest.mock("~/utils", () => ({ cn: (...parts: string[]) => parts.filter(Boolean).join(" ") }));
jest.mock("@bisheng/ui", () => ({
    UserAvatar: ({ src, name }: { src?: string; name?: string }) => <img src={src} alt={name} />,
}));

const originalObserver = window.IntersectionObserver;
const channel: Channel = {
    id: "followed", name: "News", creator: "", creatorId: "", subscriberCount: 0, articleCount: 0,
    unreadCount: 0, role: ChannelRole.MEMBER, isPinned: false, createdAt: "", updatedAt: "",
    source_list: ["source"], subChannels: [], description: "List description",
};
const source = { id: "source", source_name: "News source", source_icon: "/source.png" };

afterEach(() => {
    window.IntersectionObserver = originalObserver;
});

function renderCard(overrides: Partial<Channel>, fallbackCreator?: { name: string; avatar: string }) {
    const client = new QueryClient({ defaultOptions: { queries: { cacheTime: 0 } } });
    return render(
        <QueryClientProvider client={client}>
            <ChannelInfoCard channel={{ ...channel, ...overrides }} onSelect={jest.fn()} fallbackCreator={fallbackCreator} />
        </QueryClientProvider>,
    );
}

it("uses list creator and sources without a detail request", () => {
    renderCard({ creator: "List author", creatorAvatar: "/list-avatar.png", sourcePreviews: [source] });
    expect(screen.getByText("List author")).toBeVisible();
    expect(screen.getByText("List description")).toBeVisible();
    expect(screen.getByAltText("List author")).toHaveAttribute("src", "/list-avatar.png");
    expect(screen.getByAltText("News source")).toHaveAttribute("src", "/source.png");
    expect(getChannelDetailApi).not.toHaveBeenCalled();
});

it("does not request details when the updated list reports no source previews", () => {
    renderCard({ creator: "List author", sourcePreviews: [] });
    expect(screen.queryByAltText("News source")).not.toBeInTheDocument();
    expect(getChannelDetailApi).not.toHaveBeenCalled();
});

it("falls back to the given creator when the list and detail omit it", async () => {
    jest.mocked(getChannelDetailApi).mockResolvedValue({ creator_name: "Unknown" } as ChannelDetailResponse);
    renderCard({ creator: "", sourcePreviews: [] }, { name: "Own channel owner", avatar: "/owner.png" });
    expect(await screen.findByText("Own channel owner")).toBeVisible();
    expect(screen.getByAltText("Own channel owner")).toHaveAttribute("src", "/owner.png");
});

it.each([
    { updatedAt: "2026-02-05T14:30:00", createdAt: "2026-01-03T09:00:00", expected: "2026-02-05" },
    { updatedAt: "", createdAt: "2026-01-03T09:00:00", expected: "2026-01-03" },
    { updatedAt: "", createdAt: "", expected: "" },
])("shows the preferred channel date ($expected)", ({ updatedAt, createdAt, expected }) => {
    const { container } = renderCard({ creator: "List author", sourcePreviews: [], updatedAt, createdAt });
    const time = container.querySelector("time");
    if (expected) {
        expect(time).toHaveTextContent(expected);
        expect(time).toHaveAttribute("datetime", updatedAt || createdAt);
    } else {
        expect(time).not.toBeInTheDocument();
    }
});

it.each([undefined, "   "])("fills a missing description (%s) with one visible-card request", async (description) => {
    jest.mocked(getChannelDetailApi).mockResolvedValue({ description: " Saved description " } as ChannelDetailResponse);
    renderCard({ description, creator: "List author", sourcePreviews: [] });
    expect(await screen.findByText("Saved description")).toBeVisible();
    expect(getChannelDetailApi).toHaveBeenCalledTimes(1);
});

it.each(["", "List author"])("fills missing metadata once the card is visible (list creator: %s)", async (creator) => {
    let reportIntersection: (visible: boolean) => void = () => undefined;
    const disconnect = jest.fn();
    window.IntersectionObserver = jest.fn((callback: IntersectionObserverCallback) => {
        const observer = { observe: jest.fn(), disconnect };
        reportIntersection = (visible) => callback(
            [{ isIntersecting: visible } as IntersectionObserverEntry],
            observer as unknown as IntersectionObserver,
        );
        return observer;
    }) as unknown as typeof IntersectionObserver;
    jest.mocked(getChannelDetailApi).mockResolvedValue({
        creator_name: "Followed author",
        description: "Saved description",
        creator_avatar: "https://example.test/avatar.png",
        source_infos: [source],
    } as ChannelDetailResponse);

    renderCard({ creator, description: undefined });
    act(() => reportIntersection(false));
    expect(getChannelDetailApi).not.toHaveBeenCalled();

    act(() => reportIntersection(true));
    expect(await screen.findByAltText("News source")).toHaveAttribute("src", "/source.png");
    expect(screen.getByText("Saved description")).toBeVisible();
    const expectedCreator = creator || "Followed author";
    expect(screen.getByText(expectedCreator)).toBeVisible();
    expect(screen.getByAltText(expectedCreator)).toHaveAttribute("src", "https://example.test/avatar.png");
    expect(getChannelDetailApi).toHaveBeenCalledTimes(1);
    expect(getChannelDetailApi).toHaveBeenCalledWith("followed", expect.objectContaining({ showError: false, skip403Redirect: true }));
    expect(disconnect).toHaveBeenCalled();
});
