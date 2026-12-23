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
    mockedRequest.get.mockResolvedValueOnce({ data: { total: 401, data: [
        { id: 2, name: "Two", has_child_folders: false },
    ] } });
    const page = await getKnowledgeSpacePage("department", "create_time", 2);
    expect(mockedRequest.get).toHaveBeenCalledWith("/api/v1/knowledge/space/department", {
        params: { page: 2, page_size: 200, order_by: "create_time" },
    });
    expect(page).toMatchObject({
        rows: [{ id: "2", spaceKind: "department", hasChildFolders: false }], total: 401, next: 3,
    });
});

it("does not re-request full arrays returned by a legacy server", async () => {
    mockedRequest.get.mockResolvedValueOnce({ data: Array.from({ length: 210 }, (_, id) => ({ id })) });
    const page = await getKnowledgeSpacePage("joined", "name", 1);
    expect(page.rows).toHaveLength(210);
    expect(page.total).toBe(210);
    expect(page.next).toBeUndefined();
});
