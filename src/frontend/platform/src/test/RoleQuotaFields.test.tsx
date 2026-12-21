import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { RoleQuotaFields } from "@/pages/SystemPage/components/RoleQuotaFields";
import { buildRoleQuotaConfig, parseRoleQuota } from "@/pages/SystemPage/components/roleQuotaConfig";

function QuotaEditor({ saved }: { saved: Record<string, number> }) {
  const [quota, setQuota] = useState(() => parseRoleQuota(saved));
  return <>
    <RoleQuotaFields value={quota} onChange={setQuota} />
    <output data-testid="payload">{JSON.stringify(buildRoleQuotaConfig(quota))}</output>
  </>;
}

function joinField() {
  return within(screen.getByText("system.channelSubscribeQuotaLimit").parentElement!);
}

describe("channel join quota field", () => {
  it("loads the default and edits channel joins independently of info sources", () => {
    render(<QuotaEditor saved={{ info_source_subscribe: 123 }} />);
    expect(joinField().getByRole("spinbutton")).toHaveValue(20);
    fireEvent.change(joinField().getByRole("spinbutton"), { target: { value: "200" } });
    expect(JSON.parse(screen.getByTestId("payload").textContent!)).toMatchObject({
      channel_subscribe: 200,
      info_source_subscribe: 123,
    });
  });

  it("loads a saved limit and can switch between a count and unlimited", () => {
    render(<QuotaEditor saved={{ channel_subscribe: 200 }} />);
    expect(joinField().getByRole("spinbutton")).toHaveValue(200);
    fireEvent.click(joinField().getByRole("checkbox"));
    expect(joinField().queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(JSON.parse(screen.getByTestId("payload").textContent!)).toMatchObject({ channel_subscribe: -1 });
    fireEvent.click(joinField().getByRole("checkbox"));
    expect(joinField().getByRole("spinbutton")).toHaveValue(200);
  });

  it("loads a saved unlimited setting", () => {
    render(<QuotaEditor saved={{ channel_subscribe: -1 }} />);
    expect(joinField().getByRole("checkbox")).toBeChecked();
    expect(joinField().queryByRole("spinbutton")).not.toBeInTheDocument();
  });
});
