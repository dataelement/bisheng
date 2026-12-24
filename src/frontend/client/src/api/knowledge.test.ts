import request from "~/api/request";
import {
    getDepartmentSpacesApi,
    getKnowledgeSpacePage,
    searchKnowledgeSpaces,
    getJoinedSpacesApi,
    getMineSpacesApi,
    getSpaceInfoApi,
} from "~/api/knowledge";

jest.mock("~/api/request", () => ({
    __esModule: true,
    default: {
        get: jest.fn(),
    },
}));

const mockedRequest = request as jest.Mocked<typeof request>;

function spacePayload(spaceKind?: string) {
    return {
        status_code: 200,
        status_message: "success",
        data: [
            {
                id: 7,
                name: "space-7",
                auth_type: "private",
                space_kind: spaceKind,
            },
        ],
    };
}

describe("knowledge space list entry mapping", () => {
    it("marks department entries without backend department metadata", async () => {
        mockedRequest.get.mockResolvedValueOnce(spacePayload());

        const spaces = await getDepartmentSpacesApi({ order_by: "update_time" });

        expect(spaces).toHaveLength(1);
        expect(spaces[0].spaceKind).toBe("department");
        expect(spaces[0].departmentId).toBeUndefined();
        expect(spaces[0].departmentName).toBeUndefined();
        expect(mockedRequest.get).toHaveBeenCalledWith(
            "/api/v1/knowledge/space/department",
            { params: { order_by: "update_time" } },
        );
    });

    it("keeps mine and joined entries normal regardless of raw defaults", async () => {
        mockedRequest.get
            .mockResolvedValueOnce(spacePayload("department"))
            .mockResolvedValueOnce(spacePayload());

        const mine = await getMineSpacesApi();
        const joined = await getJoinedSpacesApi();

        expect(mine[0].spaceKind).toBe("normal");
        expect(joined[0].spaceKind).toBe("normal");
    });

    it("preserves the signed creator avatar in space details", async () => {
        jest.replaceProperty(__APP_ENV__, "BASE_URL", "/workspace");
        const picture = "/object/bisheng/avatar/7/display.png?signature=a%2Bb";
        mockedRequest.get.mockResolvedValueOnce({ data: { id: 4, user_name: "Alice", avatar: picture } });

        await expect(getSpaceInfoApi("4")).resolves.toMatchObject({
            creator: "Alice",
            creatorAvatar: `/workspace${picture}`,
        });
    });
});

it("requests bounded navigation pages and preserves visibility flags", async () => {
    const data = Array.from({ length: 50 }, (_, i) => ({ id: i + 51, has_child_folders: false }));
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 101, data } });
    const page = await getKnowledgeSpacePage("department", "create_time", 2);
    expect(mockedRequest.get).toHaveBeenCalledWith("/api/v1/knowledge/space/department", {
        params: { page: 2, page_size: 50, order_by: "create_time" },
    });
    expect(page).toMatchObject({ total: 101, next: 3 });
    expect(page.rows[0]).toMatchObject({ id: "51", spaceKind: "department", hasChildFolders: false });
});

it("does not re-request full arrays returned by a legacy server", async () => {
    mockedRequest.get.mockResolvedValueOnce({ data: Array.from({ length: 210 }, (_, id) => ({ id })) });
    const page = await getKnowledgeSpacePage("joined", "name", 1);
    expect(page.rows).toHaveLength(210);
    expect(page.total).toBe(210);
    expect(page.next).toBeUndefined();
});

it("loads a single scoped cursor page without total and preserves the original group", async () => {
    const signal = new AbortController().signal;
    mockedRequest.get.mockResolvedValueOnce({ status_code: 200, data: {
        has_more: true, next_cursor: "b", data: [{ id: 4, source: "department", name: "A%_B" }],
    } });
    const page = await searchKnowledgeSpaces("a%_b", "all", "name", "a", signal);
    expect(mockedRequest.get).toHaveBeenLastCalledWith("/api/v1/knowledge/space/navigation/search", {
        params: { keyword: "a%_b", category: "all", order_by: "name", page_size: 50, cursor: "a" }, signal,
    });
    expect(page).toMatchObject({ next: "b", rows: [{ id: "4", source: "department", spaceKind: "department" }] });
});

it.each([
    { has_more: true, next_cursor: "a", data: [] },
    { has_more: true, next_cursor: null, data: [] },
    { has_more: false, data: [{ id: 1, source: "unknown" }] },
    { has_more: false, data: [{ id: 2, source: "created" }] },
])("rejects non-advancing cursors and wrong search sources", async (data) => {
    mockedRequest.get.mockResolvedValueOnce({ status_code: 200, data });
    await expect(searchKnowledgeSpaces("test", "joined", "name", "a")).rejects.toThrow();
});

it("rejects an incomplete browse page", async () => {
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 501, data: [{ id: 201 }] } });
    await expect(getKnowledgeSpacePage("department", "create_time", 5)).rejects.toThrow("Incomplete");
});
