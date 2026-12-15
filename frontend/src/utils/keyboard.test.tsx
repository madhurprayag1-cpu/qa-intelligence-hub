import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { onActivationKey } from "./keyboard";

function Target({ action }: { action: () => void }) {
  return (
    <div role="button" tabIndex={0} onClick={action} onKeyDown={onActivationKey(action)}>
      Pick
    </div>
  );
}

describe("onActivationKey", () => {
  it("runs the action on Enter and Space, like a click", () => {
    const action = vi.fn();
    render(<Target action={action} />);
    const target = screen.getByRole("button", { name: "Pick" });

    fireEvent.keyDown(target, { key: "Enter" });
    fireEvent.keyDown(target, { key: " " });

    expect(action).toHaveBeenCalledTimes(2);
  });

  it("stops Space from scrolling the page and ignores other keys", () => {
    const action = vi.fn();
    render(<Target action={action} />);
    const target = screen.getByRole("button", { name: "Pick" });

    const spaceAllowed = fireEvent.keyDown(target, { key: " " });
    fireEvent.keyDown(target, { key: "a" });
    fireEvent.keyDown(target, { key: "Tab" });

    expect(spaceAllowed).toBe(false);
    expect(action).toHaveBeenCalledTimes(1);
  });
});
