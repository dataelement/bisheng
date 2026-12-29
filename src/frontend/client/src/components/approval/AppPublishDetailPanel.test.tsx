import { fireEvent, render, screen } from "@testing-library/react";
import type { ApprovalTaskDetail } from "~/api/approval";
import {
  AppPublishDetailPanel,
  isAppPublishScenario,
} from "./AppPublishDetailPanel";
import type { LocalizeFn } from "./approvalPresentation";
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));

/** Echoes the key back so assertions read as the contract, plus the interpolated value. */
const localize: LocalizeFn = (key, options) =>
  options && "value" in options
    ? `${String(key)}:${String(options.value)}`
    : String(key);

/** What app_publish_scenario_handler.build_detail ships (18 keys, no tenant field). */
function buildDetail(
  overrides: Partial<ApprovalTaskDetail> = {},
): ApprovalTaskDetail {
  return {
    task_id: 7,
    instance_id: 42,
    scenario_code: "app_publish_request",
    scenario_name: "app publish",
    business_name: "form-survey",
    status: "pending",
    instance_status: "pending",
    applicant_user_name: "alice",
    create_time: "2026-08-19T10:00:00",
    detail_snapshot: {
      scenario_code: "app_publish_request",
      app_name: "form-survey",
      release_kind_text: "raw-backend-text",
      tier_name: "light",
      app_id: "17",
      app_slug: "form-survey",
      owner_user_id: 3,
      owner_user_name: "alice",
      source: "cli",
      release_kind: "initial",
      version_id: "v-1",
      version_no: 3,
      submitted_at: "2026-08-19T10:00:00",
      tier: {
        code: "light",
        name: "Light",
        cpu_millicores: 500,
        memory_mb: 512,
      },
      capabilities: [],
      visibility_snapshot: [],
      schema_change: null,
      approver_note: "no_department_admin_source",
    },
    // Also delivered by the API and deliberately never rendered by this panel.
    payload_snapshot: {
      tenant_id: 99,
      deployment_id: 1234,
      app_name: "form-survey",
    },
    ...overrides,
  };
}

describe("AppPublishDetailPanel", () => {
  it.each(["task", "instance"] as const)(
    "shows frozen plain-text release notes for %s",
    (scope) => {
      const notes = "<script>evil()</script>\n  **New feature**";
      const detail = buildDetail();
      detail.detail_snapshot = {
        ...detail.detail_snapshot,
        release_notes: notes,
      };
      detail.payload_snapshot = { release_notes: "Never render this fallback" };
      const { container } = render(
        <AppPublishDetailPanel
          detail={detail}
          scope={scope}
          localize={localize}
        />,
      );
      expect(screen.getByText(/evil/).textContent).toBe(notes);
      expect(container.querySelector("script")).toBeNull();
      expect(
        screen.queryByText("Never render this fallback"),
      ).not.toBeInTheDocument();
    },
  );

  it("shows the release-note empty state for an old snapshot", () => {
    render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );
    expect(
      screen.getByText("approval.app_release_notes.empty"),
    ).toBeInTheDocument();
  });

  it("recognises only the app publish scenario code", () => {
    expect(isAppPublishScenario("app_publish_request")).toBe(true);
    expect(isAppPublishScenario("APP_PUBLISH_REQUEST")).toBe(true);
    expect(isAppPublishScenario("menu_access_request")).toBe(false);
    expect(isAppPublishScenario(undefined)).toBe(false);
  });

  it("renders the four regions and unpacks the tier instead of stringifying it", () => {
    const { container } = render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );

    // Region 1 — basic information, with the release kind localized from the code
    // rather than trusting the backend's pre-rendered text.
    expect(
      screen.getByText("com_approval_section_basic_info"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_kind_initial"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_source_cli"),
    ).toBeInTheDocument();
    expect(screen.getByText("v3")).toBeInTheDocument();
    expect(container.textContent).not.toContain("raw-backend-text");

    // Regions 2 and 3 — empty this round, so they say so instead of rendering nothing.
    expect(
      screen.getByText("com_approval_app_publish_capabilities_empty"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("approval.current_visibility.unavailable"),
    ).toBeInTheDocument();

    // Region 4 — the tier dict expanded into name / cpu / memory.
    expect(screen.getByText("Light")).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_cpu_cores:0.5"),
    ).toBeInTheDocument();
    expect(screen.getByText("512 MB")).toBeInTheDocument();
    expect(container.textContent).not.toContain("[object Object]");
  });

  it("never spills payload_snapshot onto the card", () => {
    const { container } = render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );
    expect(container.textContent).not.toContain("99");
    expect(container.textContent).not.toContain("1234");
    expect(container.textContent).not.toContain("tenant");
  });

  it("explains a skipped department node without naming an administrator role", () => {
    render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );
    expect(
      screen.getByText("com_approval_app_publish_note_no_department_admin"),
    ).toBeInTheDocument();
  });

  // AC-69, AC-72, AC-84: names and submission-time state only.
  it("shows environment reference names and submission-time missing state", () => {
    const detail = buildDetail();
    detail.detail_snapshot = {
      ...detail.detail_snapshot,
      capabilities: [
        {
          kind: "secret",
          name: "COLOR",
          revoked: false,
          reason: "missing_value",
        },
      ],
    };
    render(
      <AppPublishDetailPanel
        detail={detail}
        scope="task"
        localize={localize}
      />,
    );
    expect(screen.getByText("COLOR")).toBeInTheDocument();
    expect(
      screen.getByText(
        "approval.app_environment.type · approval.app_environment.missing",
      ),
    ).toBeInTheDocument();
  });

  it("lists frozen capabilities and current visibility instead of the old snapshot", () => {
    const detail = buildDetail();
    detail.detail_snapshot = {
      ...detail.detail_snapshot,
      capabilities: [
        { type: "model", name: "qwen-max", description: "chat model" },
      ],
      visibility_snapshot: [{ type: "department", name: "R&D" }],
    };
    detail.current_visibility = { state: 'available', owner_only: false, subjects: [{ type: 'department', id: '12', name: 'Current department', userset_relation: 'member' }] };
    const { container } = render(
      <AppPublishDetailPanel
        detail={detail}
        scope="task"
        localize={localize}
      />,
    );
    expect(screen.getByText("qwen-max")).toBeInTheDocument();
    expect(screen.getByText("model · chat model")).toBeInTheDocument();
    expect(screen.getByText(/Current department/)).toBeInTheDocument();
    expect(screen.queryByText('R&D')).not.toBeInTheDocument();
    expect(container.textContent).not.toContain("[object Object]");
  });

  it("adds the structure-change row only when the release changes the declared tables", () => {
    // Default fixture: schema_change is null — the row must not exist at all.
    const { container, unmount } = render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );
    expect(
      container.querySelector('[data-testid="app-publish-schema-change"]'),
    ).toBeNull();
    expect(container.textContent).not.toContain(
      "com_approval_app_publish_field_schema_change",
    );
    unmount();

    const detail = buildDetail();
    detail.detail_snapshot = {
      ...detail.detail_snapshot,
      schema_change: {
        has_breaking: true,
        items: [
          { table: "orders", column: "amount", op: "modify_column" },
          { table: "orders", column: "note", op: "drop_column" },
          { table: "settings", column: null, op: "add_table" },
        ],
      },
    };
    render(
      <AppPublishDetailPanel
        detail={detail}
        scope="task"
        localize={localize}
      />,
    );

    expect(screen.getByTestId("app-publish-schema-change")).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_field_schema_change"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_schema_breaking"),
    ).toBeInTheDocument();
    expect(screen.getByText("orders.amount")).toBeInTheDocument();
    expect(screen.getByText("orders.note")).toBeInTheDocument();
    expect(screen.getByText("settings")).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_schema_op_modify_column"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("com_approval_app_publish_schema_op_add_table"),
    ).toBeInTheDocument();
    // Two breaking rows, one additive: the tag appears exactly twice.
    expect(
      screen.getAllByText("com_approval_app_publish_schema_breaking_tag"),
    ).toHaveLength(2);
    expect(
      screen.getByTestId("app-publish-schema-change").textContent,
    ).not.toContain("[object Object]");
  });

  it("offers the review-view entry only when there is a release to open and a handler to open it", () => {
    const onOpenReview = jest.fn();

    // No handler wired: the review view is not reachable, so no button.
    const { unmount } = render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
      />,
    );
    expect(
      screen.queryByTestId("app-publish-open-review"),
    ).not.toBeInTheDocument();
    unmount();

    // Handler wired but the snapshot names no version: a dead button is worse
    // than none, so it stays away.
    const noVersion = buildDetail();
    noVersion.detail_snapshot = {
      ...noVersion.detail_snapshot,
      version_id: "",
    };
    const second = render(
      <AppPublishDetailPanel
        detail={noVersion}
        scope="task"
        localize={localize}
        onOpenReview={onOpenReview}
      />,
    );
    expect(
      screen.queryByTestId("app-publish-open-review"),
    ).not.toBeInTheDocument();
    second.unmount();

    render(
      <AppPublishDetailPanel
        detail={buildDetail()}
        scope="task"
        localize={localize}
        onOpenReview={onOpenReview}
      />,
    );
    fireEvent.click(screen.getByTestId("app-publish-open-review"));

    // The card is the one place `detail_snapshot` is parsed; the review view is
    // handed the result rather than parsing it a second time.
    expect(onOpenReview).toHaveBeenCalledWith({
      appId: "17",
      versionId: "v-1",
      appName: "form-survey",
      versionNo: 3,
      releaseKindText: "com_approval_app_publish_kind_initial",
      capabilities: [],
    });
  });

  it("falls back to placeholders when the tier is missing", () => {
    const detail = buildDetail();
    detail.detail_snapshot = {
      ...detail.detail_snapshot,
      tier: {},
      tier_name: "",
    };
    const { container } = render(
      <AppPublishDetailPanel
        detail={detail}
        scope="task"
        localize={localize}
      />,
    );
    expect(container.textContent).not.toContain("NaN");
    expect(container.textContent).not.toContain("[object Object]");
  });
});

it("shows the submitted external URL without hosted deployment controls", () => {
  const external_url = "http://10.0.0.1:8080/path?x=1#tab";
  const detail = buildDetail({ detail_snapshot: { kind: "external", external_url } });
  render(<AppPublishDetailPanel detail={detail} scope="task" localize={localize} />);
  expect(screen.getByText(external_url)).toBeInTheDocument();
  expect(screen.queryByText("com_approval_review_open")).not.toBeInTheDocument();
});

it.each(["failed", "maintenance"] as const)("shows the deployment result separately from approval (%s)", (release_outcome) => {
  const detail = buildDetail({ instance_status: "executed", release_outcome });
  render(<AppPublishDetailPanel detail={detail} scope="task" localize={localize} />);
  expect(screen.getByText(`com_approval_release_${release_outcome}`)).toBeInTheDocument();
});
