import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { KeyboardShortcutsDialog } from "./KeyboardShortcutsDialog";

it("keeps Tab and Shift+Tab inside the modal reference", async () => {
  render(
    <>
      <button>Background action</button>
      <KeyboardShortcutsDialog onClose={vi.fn()} />
    </>,
  );
  const close = screen.getByRole("button", { name: "Close" });
  await userEvent.tab();
  expect(close).toHaveFocus();
  await userEvent.tab({ shift: true });
  expect(close).toHaveFocus();
});

it("renders an accessible shortcut reference and closes with Escape", () => {
  const onClose = vi.fn();
  render(<KeyboardShortcutsDialog onClose={onClose} />);

  const dialog = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
  expect(dialog).toHaveAttribute("aria-modal", "true");
  expect(screen.getByText("Full-image SAM proposals")).toBeInTheDocument();
  expect(screen.getByText(/ReefVision internal clipboard/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();

  fireEvent.keyDown(window, { key: "Escape" });
  expect(onClose).toHaveBeenCalledTimes(1);
});
