import { fireEvent, render, screen, waitFor } from "@/test/test-utils";
import type { ModelPricing } from "@/controllers/API/modelPricing";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { ModelItem } from "./ModelItem";
import { ModelPriceFields } from "./ModelPriceFields";
import type { ModelItemConfig } from "./modelAdvancedParams";
import { PRICE_FIELDS, PRICE_FIELD_LABELS } from "./modelPricing";

const { getCreditSettings } = vi.hoisted(() => ({ getCreditSettings: vi.fn() }));
vi.mock("@/controllers/API/modelPricing", () => ({
    getCreditSettings,
    matchPriceCatalog: vi.fn(async () => ({ matched: false, entry: null })),
}));

const ORIGINAL: ModelPricing = {
    currency: "CNY", input: "2.4", cache_read: "0.48", cache_write: "3", output: "9.6", revision: 1,
};
const field = (name: string) => screen.getByRole("textbox", { name });
const prices = () => PRICE_FIELDS.map(name => (field(PRICE_FIELD_LABELS[name]) as HTMLInputElement).value);
const expand = () => fireEvent.click(screen.getByRole("button", { name: "model.configureModel" }));
const collapse = () => fireEvent.click(screen.getByRole("button", { name: "model.collapseConfiguration" }));
const currency = (name: "CNY" | "USD") => screen.getByRole("radio", { name: `model.pricing.currency${name}` });

interface PriceHarnessProps {
    initial: ModelPricing;
}

function PriceHarness({ initial }: PriceHarnessProps) {
    const [value, setValue] = useState(initial);
    return <ModelPriceFields value={value} providerType="qwen" modelName="" onChange={setValue} />;
}

function ModelHarness() {
    const [config, setConfig] = useState<ModelItemConfig>({ pricing: ORIGINAL });
    return <ModelItem type="qwen" data={{ name: "Qwen", model_name: "qwen-max", model_type: "llm", config }}
        onConfig={setConfig} onDelete={() => undefined} onInput={() => undefined} />;
}

beforeEach(() => {
    getCreditSettings.mockReset().mockResolvedValue({ usd_cny_rate: "6.72" });
});

it.each(PRICE_FIELDS)("preserves the original currency and all prices when converted %s exceeds the limit", async name => {
    const original: ModelPricing = { currency: "USD", input: "1", cache_read: "1", cache_write: "1", output: "1", revision: 1, [name]: "150000" };
    render(<PriceHarness initial={original} />);
    await waitFor(() => expect(currency("CNY")).toBeEnabled());
    fireEvent.click(currency("CNY"));
    expect(currency("USD")).toBeChecked();
    expect(prices()).toEqual(PRICE_FIELDS.map(key => original[key]));
    expect(screen.getByRole("alert")).toHaveTextContent("model.pricing.conversionOutOfRange");
    // Correcting the price clears the error and makes the next switch possible.
    fireEvent.change(field(PRICE_FIELD_LABELS[name]), { target: { value: "1" } });
    fireEvent.click(currency("CNY"));
    expect(currency("CNY")).toBeChecked();
    expect(prices()).toEqual(["6.72", "6.72", "6.72", "6.72"]);
    expect(screen.queryByRole("alert")).toBeNull();
});

it("restores all original numbers after collapsing and reopening the model configuration", async () => {
    render(<ModelHarness />);
    expect(getCreditSettings).not.toHaveBeenCalled();
    expand();
    await waitFor(() => expect(currency("USD")).toBeEnabled());
    fireEvent.click(currency("USD"));
    expect(prices()).toEqual(["0.357143", "0.071429", "0.446429", "1.428571"]);
    collapse();
    expect(screen.queryByRole("textbox", { name: "model.pricing.input" })).toBeNull();
    expand();
    await waitFor(() => expect(currency("CNY")).toBeEnabled());
    fireEvent.click(currency("CNY"));
    expect(prices()).toEqual(["2.4", "0.48", "3", "9.6"]);
});

it("converts an edited number after collapsing instead of restoring the earlier original", async () => {
    render(<ModelHarness />);
    expand();
    await waitFor(() => expect(currency("USD")).toBeEnabled());
    fireEvent.click(currency("USD"));
    fireEvent.change(field("model.pricing.input"), { target: { value: "1" } });
    collapse();
    expand();
    await waitFor(() => expect(currency("CNY")).toBeEnabled());
    fireEvent.click(currency("CNY"));
    expect(field("model.pricing.input")).toHaveValue("6.72");
});
