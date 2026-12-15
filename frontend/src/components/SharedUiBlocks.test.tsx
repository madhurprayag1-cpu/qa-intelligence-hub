import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PUBLIC_DEMO_FRIENDLY_MESSAGE } from "../api";
import { AsyncBoundary, EmptyState } from "./DataState";
import { SectionBanners, StatusBanner } from "./SectionBanners";

describe("StatusBanner", () => {
  it.each([
    ["danger", "alert", "⚠️"],
    ["info", "status", "ℹ️"],
    ["success", "status", "✅"],
    ["warning", "status", "⚠️"],
  ] as const)("%s banner defaults to role=%s and the %s icon", (tone, role, icon) => {
    render(
      <StatusBanner tone={tone} testId="banner">
        Message text
      </StatusBanner>,
    );
    const banner = screen.getByTestId("banner");
    expect(banner).toHaveAttribute("role", role);
    expect(banner).toHaveClass("alert", `alert-${tone}`, "fade-in");
    expect(banner).toHaveTextContent(`${icon}Message text`);
    // The icon is decorative: hidden from screen readers.
    expect(banner.firstElementChild).toHaveAttribute("aria-hidden", "true");
    expect(banner.firstElementChild).toHaveTextContent(icon);
  });

  it("keeps the role tied to the tone, even if a caller still passes liveRole", () => {
    render(
      <>
        <StatusBanner tone="success" liveRole="alert" testId="success-asks-alert">
          Saved
        </StatusBanner>
        <StatusBanner tone="danger" liveRole="none" testId="danger-asks-none">
          Failed
        </StatusBanner>
      </>,
    );
    expect(screen.getByTestId("success-asks-alert")).toHaveAttribute("role", "status");
    expect(screen.getByTestId("danger-asks-none")).toHaveAttribute("role", "alert");
  });

  it("lets a caller drop the icon and the fade", () => {
    render(
      <StatusBanner tone="success" icon={null} fade={false} className="mt-2" testId="plain">
        Saved
      </StatusBanner>,
    );
    const plain = screen.getByTestId("plain");
    expect(plain).toHaveAttribute("role", "status");
    expect(plain).toHaveClass("alert", "alert-success", "mt-2");
    expect(plain).not.toHaveClass("fade-in");
    expect(plain.querySelector('[aria-hidden="true"]')).toBeNull();
    expect(plain).toHaveTextContent(/^Saved$/);
  });
});

describe("SectionBanners", () => {
  it("shows an error as an alert and hides the success message", () => {
    render(<SectionBanners error="Boom" successMsg="Done" readOnlyBannerShown={false} />);
    expect(screen.getByTestId("error-banner")).toHaveAttribute("role", "alert");
    expect(screen.getByTestId("error-banner")).toHaveTextContent("Boom");
    expect(screen.queryByTestId("success-banner")).not.toBeInTheDocument();
  });

  it("shows the read-only demo message as a status notice unless the page banner is already shown", () => {
    const { rerender } = render(
      <SectionBanners error={PUBLIC_DEMO_FRIENDLY_MESSAGE} successMsg={null} readOnlyBannerShown={false} />,
    );
    expect(screen.getByTestId("readonly-demo-notice")).toHaveAttribute("role", "status");
    expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();

    rerender(<SectionBanners error={PUBLIC_DEMO_FRIENDLY_MESSAGE} successMsg={null} readOnlyBannerShown />);
    expect(screen.queryByTestId("readonly-demo-notice")).not.toBeInTheDocument();
  });

  it("announces the success banner politely (role=status), like every other success banner", () => {
    render(<SectionBanners error={null} successMsg="Booked" readOnlyBannerShown={false} />);
    const banner = screen.getByTestId("success-banner");
    expect(banner).toHaveAttribute("role", "status");
    expect(banner).toHaveTextContent("Booked");
  });
});

describe("EmptyState", () => {
  it("renders an inline line of secondary text by default", () => {
    render(<EmptyState testId="empty">Nothing here.</EmptyState>);
    const empty = screen.getByTestId("empty");
    expect(empty.tagName).toBe("P");
    expect(empty).toHaveClass("text-secondary", "text-sm", "mt-2");
    expect(empty).toHaveTextContent("Nothing here.");
  });

  it("renders a card with an action", async () => {
    const onReset = vi.fn();
    render(
      <EmptyState
        variant="card"
        testId="empty-card"
        action={
          <button type="button" onClick={onReset}>
            Reset Filters
          </button>
        }
      >
        No matches.
      </EmptyState>,
    );
    const card = screen.getByTestId("empty-card");
    expect(card).toHaveClass("card");
    expect(card).toHaveTextContent("No matches.");
    await userEvent.click(screen.getByRole("button", { name: "Reset Filters" }));
    expect(onReset).toHaveBeenCalledOnce();
  });
});

describe("AsyncBoundary", () => {
  it("shows the loading skeleton first, even when an error or empty flag is set", () => {
    const content = vi.fn(() => <p>content</p>);
    render(
      <AsyncBoundary loading error="Boom" empty loadingTestId="loading" loadingLabel="Loading things…">
        {content}
      </AsyncBoundary>,
    );
    expect(screen.getByTestId("loading")).toHaveAttribute("role", "status");
    expect(screen.getByTestId("loading")).toHaveTextContent("Loading things…");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // The content function is not called before the data is ready.
    expect(content).not.toHaveBeenCalled();
  });

  it("shows a failed load as an error with a retry, never as an empty list", async () => {
    const onRetry = vi.fn();
    render(
      <AsyncBoundary
        loading={false}
        error="Server down"
        empty
        errorTitle="Things unavailable"
        errorTestId="err"
        onRetry={onRetry}
        emptyFallback={<p>Nothing yet</p>}
      >
        <p>content</p>
      </AsyncBoundary>,
    );
    const error = screen.getByTestId("err");
    expect(error).toHaveAttribute("role", "alert");
    expect(error).toHaveTextContent("Things unavailable");
    expect(error).toHaveTextContent("Server down");
    expect(screen.queryByText("Nothing yet")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("err-retry"));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("shows the empty fallback when the data loaded but is empty", () => {
    render(
      <AsyncBoundary loading={false} empty emptyFallback={<EmptyState testId="empty">Nothing yet</EmptyState>}>
        <p>content</p>
      </AsyncBoundary>,
    );
    expect(screen.getByTestId("empty")).toHaveTextContent("Nothing yet");
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });

  it("renders the content once loaded, and custom fallbacks when given", () => {
    const { rerender } = render(
      <AsyncBoundary loading={false} error={null}>
        {() => <p>content</p>}
      </AsyncBoundary>,
    );
    expect(screen.getByText("content")).toBeInTheDocument();

    rerender(
      <AsyncBoundary loading loadingFallback={<p>custom loading</p>}>
        <p>content</p>
      </AsyncBoundary>,
    );
    expect(screen.getByText("custom loading")).toBeInTheDocument();

    rerender(
      <AsyncBoundary loading={false} error="x" errorFallback={<p>custom error</p>}>
        <p>content</p>
      </AsyncBoundary>,
    );
    expect(screen.getByText("custom error")).toBeInTheDocument();
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });
});
