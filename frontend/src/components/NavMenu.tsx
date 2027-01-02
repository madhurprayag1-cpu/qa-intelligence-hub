import { useEffect, useId, useRef, useState } from "react";

export type NavMenuItem = {
  id: string;
  label: string;
  testId: string;
  onSelect: () => void;
};

type Props = {
  /** Visible name of the menu, e.g. "Results". */
  label: string;
  items: NavMenuItem[];
  /** id of the open page when it is in this menu, otherwise null. */
  currentId: string | null;
  testId: string;
  /** Element id of the trigger button (lets a panel name itself by it). */
  triggerId?: string;
  className?: string;
};

/**
 * A dropdown of navigation buttons (WAI-ARIA disclosure pattern): the trigger
 * shows the open page, Enter/Space/click opens the list, Arrow keys, Home and
 * End move through it, Escape closes and returns focus to the trigger, and a
 * click or Tab outside closes it. Closed lists stay in the DOM but are hidden.
 */
/** Splits a leading emoji from a label so the emoji can be hidden from screen readers. */
function Label({ text }: { text: string }) {
  const match = /^(\p{Extended_Pictographic}\uFE0F?)\s+(.*)$/u.exec(text);
  if (!match) return <>{text}</>;
  return (
    <>
      <span aria-hidden="true">{match[1]}</span> {match[2]}
    </>
  );
}

export function NavMenu({ label, items, currentId, testId, triggerId, className = "" }: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const current = items.find((item) => item.id === currentId);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  const buttons = () => Array.from(rootRef.current?.querySelectorAll<HTMLButtonElement>(".nav-menu-item") ?? []);

  const openAndFocus = (which: "first" | "last") => {
    setOpen(true);
    // The list is unhidden on the next render; focus after it.
    requestAnimationFrame(() => {
      const list = buttons();
      (which === "first" ? list[0] : list[list.length - 1])?.focus();
    });
  };

  const onTriggerKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      openAndFocus("first");
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      openAndFocus("last");
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  };

  const onListKeyDown = (event: React.KeyboardEvent) => {
    const list = buttons();
    const index = list.indexOf(document.activeElement as HTMLButtonElement);
    let next = -1;
    if (event.key === "ArrowDown") next = (index + 1) % list.length;
    else if (event.key === "ArrowUp") next = (index - 1 + list.length) % list.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = list.length - 1;
    else if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (next >= 0) {
      event.preventDefault();
      list[next]?.focus();
    }
  };

  return (
    <div
      ref={rootRef}
      className={`nav-menu ${open ? "open" : ""} ${className}`}
      onBlur={(event) => {
        if (!rootRef.current?.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        id={triggerId}
        className={`nav-menu-trigger ${current ? "active" : ""}`}
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={onTriggerKeyDown}
        data-testid={testId}
      >
        <span className="nav-menu-name">{label}</span>
        {current && <span className="nav-menu-current"><Label text={current.label} /></span>}
        <span className="nav-menu-caret" aria-hidden="true">▾</span>
      </button>
      <div id={listId} className="nav-menu-list" hidden={!open}>
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`nav-menu-item subnav-btn ${item.id === currentId ? "active" : ""}`}
            aria-current={item.id === currentId ? "true" : undefined}
            onClick={() => {
              item.onSelect();
              setOpen(false);
              triggerRef.current?.focus();
            }}
            onKeyDown={onListKeyDown}
            data-testid={item.testId}
          >
            <Label text={item.label} />
          </button>
        ))}
      </div>
    </div>
  );
}
