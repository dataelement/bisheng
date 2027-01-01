import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ChangeEvent, KeyboardEvent, ReactNode } from "react";

jest.mock("@bisheng/ui", () => ({
    Modal: ({ open, title, description, children, footer }: {
        open?: boolean; title?: ReactNode; description?: ReactNode; children?: ReactNode; footer?: ReactNode;
    }) => open ? (
        <div role="dialog" aria-label={String(title)}>
            <p>{description}</p>
            {children}
            {footer}
        </div>
    ) : null,
    Button: ({ children, onClick, disabled, loading }: {
        children?: ReactNode; onClick?: () => void; disabled?: boolean; loading?: boolean;
    }) => <button type="button" disabled={disabled || loading} onClick={onClick}>{children}</button>,
    Textarea: ({ value, onChange, onKeyDown, placeholder, disabled, "aria-label": ariaLabel }: {
        value?: string;
        onChange?: (event: ChangeEvent<HTMLTextAreaElement>) => void;
        onKeyDown?: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
        placeholder?: string;
        disabled?: boolean;
        "aria-label"?: string;
    }) => (
        <textarea
            aria-label={ariaLabel}
            value={value}
            onChange={onChange}
            onKeyDown={onKeyDown}
            placeholder={placeholder}
            disabled={disabled}
        />
    ),
}));
jest.mock("~/hooks/useLocalize", () => ({ __esModule: true, default: () => (key: string) => key }));

import { MessageEditModal } from "./MessageEditModal";

function openModal(
    onSubmit: (text: string) => Promise<{ ok: boolean; error?: string }>,
    onOpenChange = jest.fn(),
    initialText = "old question",
) {
    render(<MessageEditModal open initialText={initialText} onOpenChange={onOpenChange} onSubmit={onSubmit} />);
    return { onOpenChange, textarea: screen.getByRole("textbox", { name: "dshChat.editMessage" }) };
}

it("submits the trimmed edit and closes on success", async () => {
    const onSubmit = jest.fn().mockResolvedValue({ ok: true });
    const { onOpenChange, textarea } = openModal(onSubmit);
    fireEvent.change(textarea, { target: { value: "  new question  " } });
    await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "dshChat.editSend" }));
    });
    expect(onSubmit).toHaveBeenCalledWith("new question");
    expect(onOpenChange).toHaveBeenCalledWith(false);
});

it("stays open with the failure message when the edit is rejected", async () => {
    const onSubmit = jest.fn().mockResolvedValue({ ok: false, error: "The conversation is still replying" });
    const { onOpenChange, textarea } = openModal(onSubmit);
    fireEvent.change(textarea, { target: { value: "new question" } });
    await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "dshChat.editSend" }));
    });
    expect(screen.getByRole("alert")).toHaveTextContent("The conversation is still replying");
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
});

it("disables an empty edit and submits on Ctrl+Enter", async () => {
    const onSubmit = jest.fn().mockResolvedValue({ ok: true });
    const { textarea } = openModal(onSubmit, jest.fn(), "");
    expect(screen.getByRole("button", { name: "dshChat.editSend" })).toBeDisabled();
    fireEvent.change(textarea, { target: { value: "edited" } });
    await act(async () => {
        fireEvent.keyDown(textarea, { key: "Enter", ctrlKey: true });
    });
    expect(onSubmit).toHaveBeenCalledWith("edited");
});

it("resets the draft when reopened", () => {
    const { rerender } = render(<MessageEditModal open initialText="first" onOpenChange={jest.fn()} onSubmit={jest.fn()} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "changed" } });
    rerender(<MessageEditModal open={false} initialText="first" onOpenChange={jest.fn()} onSubmit={jest.fn()} />);
    rerender(<MessageEditModal open initialText="second" onOpenChange={jest.fn()} onSubmit={jest.fn()} />);
    expect(screen.getByRole("textbox")).toHaveValue("second");
});
