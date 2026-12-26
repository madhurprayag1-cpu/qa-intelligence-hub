import { vi } from "vitest";

/**
 * jsdom has no HTMLDialogElement.showModal() or close(). These stand-ins cover
 * what the views rely on: the open attribute, focus on the first button, and
 * the close event. Position, focus hold and Escape are checked in Playwright.
 */
export function stubDialogMethods(): void {
  const proto = HTMLDialogElement.prototype;
  Object.assign(proto, {
    showModal: vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute("open", "");
      this.querySelector("button")?.focus();
    }),
    close: vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute("open");
      this.dispatchEvent(new Event("close"));
    }),
  });
}
