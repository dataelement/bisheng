import { act, fireEvent, render, screen } from "@testing-library/react";
import { KnowledgeSpaceContent } from "./index";
import type { KnowledgeSpaceModel } from "./index";
import type { KnowledgeSpaceContentProps } from "./knowledgeSpaceTypes";

jest.mock("../hooks/useSpaceExitStatus", () => ({ useSpaceExitStatus: () => ({ canExit: false }) }));

let mockNarrow = true;
const mockNoop = () => undefined;
const mockQueryClient = { invalidateQueries: jest.fn() };
const mockPermissions = jest.fn(async () => ({ actions: ["upload_file"] }));
jest.mock("recoil", () => ({
  useRecoilState: () => jest.requireActual("react").useState(new Set<string>()),
  useRecoilValue: () => ({ enable_media_upload: true }),
}));
jest.mock("../selectionStore", () => ({ knowledgeSelectedFilesState: {} }));
jest.mock("~/pages/appChat/store/atoms", () => ({ bishengConfState: {} }));
jest.mock("~/hooks", () => ({
  useAuthContext: () => ({ user: { id: "test-user", role: "member" } }),
  useLocalize: () => (key: string) => key,
  usePrefersMobileLayout: () => mockNarrow,
  useScrollRevealRef: () => mockNoop,
  useVersionManagementEnabled: () => false,
}));
jest.mock("~/Providers", () => ({
  useToastContext: () => ({ showToast: mockNoop }),
  useConfirm: () => mockNoop,
}));
jest.mock("@tanstack/react-query", () => ({
  useQueryClient: () => mockQueryClient,
  useQuery: () => ({ isSuccess: true, isFetching: false, data: { actions: ["upload_file"] } }),
  useQueries: () => [],
}));
jest.mock("~/api/permission", () => ({
  getMyResourcePermissions: () => mockPermissions(),
}));
jest.mock("~/api/knowledge", () => ({
  FileStatus: { SUCCESS: "success" },
  FileType: { FOLDER: "folder" },
  SpaceRole: { CREATOR: "creator", ADMIN: "admin" },
  VisibilityType: { PRIVATE: "private" },
}));
jest.mock("~/hooks/useEffectiveQuota", () => ({
  useRefreshEffectiveQuota: () => mockNoop,
}));
jest.mock("~/hooks/usePersonalStorageQuota", () => ({
  useStorageQuotaGuard: () => mockNoop,
}));
jest.mock("../hooks/useKnowledgeSpacePermissions", () => ({
  useKnowledgeSpaceActions: () => ({
    actions: {},
    ensureSpaceActions: mockNoop,
  }),
  hasKnowledgeSpaceAction: () => false,
}));
jest.mock("../knowledgeUtils", () => ({
  ...jest.requireActual("../knowledgeUtils"),
  resolveUploadSizeLimits: () => ({ defaultMaxMB: 200, mediaMaxMB: 1024 }),
  isKnowledgeItemRetryable: () => false,
  isKnowledgeItemUploading: () => false,
}));
jest.mock("../hooks/useKnowledgeMoveDrag", () => ({
  useKnowledgeMoveDrag: () => ({}),
}));
jest.mock("../hooks/useKnowledgeMove", () => ({
  useKnowledgeMove: () => ({}),
}));
jest.mock("../hooks/useFileManager", () => ({
  dispatchKnowledgeSpaceFilesRefresh: () => mockNoop(),
}));
jest.mock("~/components/CopyShareLinkButton", () => ({
  buildClientShareUrl: (value: string) => value,
}));
jest.mock("~/utils", () => ({
  getFullWidthLength: (value: string) => value.length,
}));
jest.mock("./LoadMore", () => ({ LoadMore: () => null }));
jest.mock("./KnowledgeSpacePresentation", () => ({
  KnowledgeSpacePresentation: ({ model }: { model: KnowledgeSpaceModel }) => (
    <div onDragEnter={model.handleDragEnter} onDrop={model.handleDrop}>
      <input type="file" aria-label="Upload" accept={model.fileInputAccept} onChange={model.handleFileChange} />
      <input
        aria-label="Search"
        value={model.searchQuery}
        onChange={(event) =>
          model.handleSearch({
            keyword: event.target.value,
            tagIds: [],
            scope: "current",
          })
        }
      />
      <button onClick={() => model.handleSelectFile("1", true)}>
        Select file
      </button>
      <output>
        {model.selectedFiles.size}:{model.isH5 ? "narrow" : "wide"}
      </output>
    </div>
  ),
}));

function makeProps(): KnowledgeSpaceContentProps {
  return {
    space: { id: "10", name: "Space" } as never,
    files: [{ id: "1", name: "File", type: "file" }] as never,
    hasMore: false,
    loading: false,
    currentPath: [],
    onLoadMore: mockNoop,
    onSearch: mockNoop,
    onFilterStatus: mockNoop,
    onSort: mockNoop,
    onNavigateFolder: mockNoop,
    onUploadFile: jest.fn(),
    onUploadFolder: mockNoop,
    onCreateFolder: mockNoop,
    onRenameFile: mockNoop,
    onRefreshFiles: mockNoop,
    onEditTags: mockNoop,
  };
}

it("accepts MP3 from the picker and drag-and-drop when media uploads are enabled", () => {
  const props = makeProps();
  const onDragStateChange = jest.fn();
  render(<KnowledgeSpaceContent {...props} onDragStateChange={onDragStateChange} />);
  const picker = screen.getByLabelText("Upload");
  expect(picker.getAttribute("accept")?.split(",")).toContain(".mp3");
  const audio = new File(["sample"], "voice.MP3", { type: "audio/mpeg" });
  fireEvent.change(picker, { target: { files: [audio] } });
  expect(props.onUploadFile).toHaveBeenCalledWith([audio]);
  const dataTransfer = { types: ["Files"], files: [audio], items: [{ kind: "file", type: audio.type }] };
  fireEvent.dragEnter(picker, { dataTransfer });
  expect(onDragStateChange).toHaveBeenCalledWith(true, null);
  fireEvent.drop(picker, { dataTransfer });
  expect(props.onUploadFile).toHaveBeenCalledTimes(2);
});

it("preserves search and selection through narrow/wide layout without rechecking grants", async () => {
  const props = makeProps();
  const view = render(<KnowledgeSpaceContent {...props} />);
  await act(async () => {});
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "Keep search" },
  });
  fireEvent.click(screen.getByText("Select file"));
  expect(screen.getByText("1:narrow")).toBeInTheDocument();
  const checks = mockPermissions.mock.calls.length;
  mockNarrow = false;
  view.rerender(<KnowledgeSpaceContent {...props} />);
  expect(screen.getByRole("textbox")).toHaveValue("Keep search");
  expect(screen.getByText("1:wide")).toBeInTheDocument();
  mockNarrow = true;
  view.rerender(<KnowledgeSpaceContent {...props} />);
  expect(screen.getByText("1:narrow")).toBeInTheDocument();
  expect(mockPermissions).toHaveBeenCalledTimes(checks);
});
