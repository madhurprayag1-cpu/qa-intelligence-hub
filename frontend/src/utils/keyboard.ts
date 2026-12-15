import type { KeyboardEvent } from "react";

/**
 * onKeyDown for an element that is not a native button but acts like one
 * (role="button" / "radio" with tabIndex=0): Enter or Space runs the action,
 * as a click would. Space does not scroll the page.
 */
export function onActivationKey(action: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    action();
  };
}
