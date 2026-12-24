import request from "~/api/request";
import {
    getDepartmentSpacesApi,
    getKnowledgeSpacePage,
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

it.each([
    [0, 50, 50, 100, 200, 200, 200, 200, 200],
    [150, 50, 200, 200, 200, 200, 200],
    [250, 50, 100, 200, 200, 200, 200],
])("continues global search from offset %i with no gaps or duplicate reads", async (start, ...expectedSizes) => {
    const all = Array.from({ length: 1001 }, (_, id) => ({ id: id + 1 }));
    const sizes: number[] = [];
    mockedRequest.get.mockImplementation(async (_url, { params } = {}) => {
        const { page, page_size: size } = params;
        sizes.push(size);
        return { data: { total: all.length, data: all.slice((page - 1) * size, page * size) } };
    });
    const ids: string[] = [];
    let next: number | undefined = 1 + start / 50;
    while (next && sizes.length <= expectedSizes.length) {
        const page = await getKnowledgeSpacePage("joined", "update_time", next, true);
        ids.push(...page.rows.map((row) => row.id));
        next = page.next;
    }
    expect(next).toBeUndefined();
    expect(sizes).toEqual(expectedSizes);
    expect(ids).toEqual(all.slice(start).map(({ id }) => String(id)));
});

it("resumes 50-row browsing at the end of a combined search batch", async () => {
    const data = Array.from({ length: 250 }, (_, i) => ({ id: 201 + i }));
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 450, data: data.slice(0, 200) } });
    const search = await getKnowledgeSpacePage("mine", "name", 5, true);
    expect(search.next).toBe(9);
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 450, data: data.slice(200) } });
    const last = await getKnowledgeSpacePage("mine", "name", search.next!);
    expect(mockedRequest.get).toHaveBeenLastCalledWith("/api/v1/knowledge/space/mine", {
        params: { order_by: "name", page: 9, page_size: 50 },
    });
    expect(last.rows[0].id).toBe("401");
    expect(last.next).toBeUndefined();
});

it("rejects a truncated search batch instead of displaying partial results", async () => {
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 501, data: [{ id: 201 }] } });
    await expect(getKnowledgeSpacePage("department", "create_time", 5, true)).rejects.toThrow("Incomplete");
});
