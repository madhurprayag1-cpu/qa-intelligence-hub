import React, { Suspense, lazy, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ensureAuthSession, fetchAIProvidersStatus, fetchHealth, onHealthAnswer } from "./api";
import type { AIProviderStatusData, HealthStatus } from "./types";
import { StartHerePanel } from "./components/StartHerePanel";
import { MAIN_CONTENT_ID, focusOpenedPanel, useStartHere } from "./components/startHere";
import type { TourStepId } from "./components/startHere";
import { DemoWritesContext, ReadOnlyDemoContext } from "./components/ReadOnlyDemoContext";
import { StatusBanner } from "./components/SectionBanners";
import { useAirlineBooking } from "./airline/useAirlineBooking";
import { useManageBooking } from "./airline/useManageBooking";
import { useQaPlatform } from "./qa/useQaPlatform";
import { NotFoundView } from "./components/NotFoundView";
import { isAppPath, useUrlNavigation } from "./navigation";
import type { MainTab, SUTDomain } from "./navigation";

export type { SUTDomain } from "./navigation";
export type Theme = "dark" | "light";

// Every view loads its own code the first time it is shown (code splitting).
const AirlineView = lazy(() => import("./airline/AirlineView"));
const ManageBookingView = lazy(() => import("./airline/ManageBookingView"));
const QaPlatformView = lazy(() => import("./qa/QaPlatformView"));
const HealthcareView = lazy(() =>
  import("./components/HealthcareView").then((m) => ({ default: m.HealthcareView }))
);
const FinTechView = lazy(() => import("./components/FinTechView").then((m) => ({ default: m.FinTechView })));
const EcommerceView = lazy(() =>
  import("./components/EcommerceView").then((m) => ({ default: m.EcommerceView }))
);
const TelecomView = lazy(() => import("./components/TelecomView").then((m) => ({ default: m.TelecomView })));

const THEME_STORAGE_KEY = "qa_hub_theme";
const LIGHT_SCHEME_QUERY = "(prefers-color-scheme: light)";

/** The theme the user picked with the toggle, or null if they never picked one. */
function getSavedTheme(): Theme | null {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // Ignore storage errors in restricted contexts
  }
  return null;
}

/** The OS / browser colour scheme; dark when the browser cannot tell. */
function getSystemTheme(): Theme {
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia(LIGHT_SCHEME_QUERY).matches ? "light" : "dark";
  }
  return "dark";
}

/** Subscribe to OS colour changes. React rechecks the snapshot after
 * subscribing, so a preference change during initial render is not lost. */
function subscribeSystemTheme(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(LIGHT_SCHEME_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

// Keyboard support for role="tablist" (WAI-ARIA tabs pattern, manual activation):
// arrow keys move focus between tabs (wrapping), Home/End jump to the ends,
// Enter/Space (native button behaviour) selects the focused tab. The handler
// sits on each focusable tab; the tablist itself stays out of the tab order.
function handleTabKeyDown(event: React.KeyboardEvent<HTMLElement>) {
  const { key } = event;
  if (key !== "ArrowRight" && key !== "ArrowLeft" && key !== "Home" && key !== "End") return;
  const tablist = event.currentTarget.closest('[role="tablist"]');
  if (!tablist) return;
  const tabs = Array.from(tablist.querySelectorAll<HTMLElement>('[role="tab"]'));
  const current = tabs.indexOf(event.currentTarget);
  if (current === -1) return;
  event.preventDefault();
  let next: number;
  if (key === "ArrowRight") next = (current + 1) % tabs.length;
  else if (key === "ArrowLeft") next = (current - 1 + tabs.length) % tabs.length;
  else if (key === "Home") next = 0;
  else next = tabs.length - 1;
  tabs[next]?.focus();
}

const DOMAIN_TABS: { id: SUTDomain; icon: string; label: string }[] = [
  { id: "airline", icon: "✈️", label: "Airline (NDC-inspired)" },
  { id: "healthcare", icon: "🏥", label: "Healthcare (FHIR-inspired)" },
  { id: "fintech", icon: "💳", label: "FinTech (Ledger)" },
  { id: "ecommerce", icon: "🛒", label: "E-Commerce (Retail)" },
  { id: "telecom", icon: "📡", label: "Telecom (5G/BSS)" },
];

/** What each demo is, for the header line and the browser tab title. */
const DOMAIN_DEMOS: Record<SUTDomain, string> = {
  airline: "Airline booking demo",
  healthcare: "Healthcare records demo",
  fintech: "Banking ledger demo",
  ecommerce: "Online retail demo",
  telecom: "Mobile telecom demo",
};

const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
const FEEDBACK_URL = `${REPO_URL}/issues/new`;

/**
 * The app shell: header, theme, domain and tab navigation (kept in the URL),
 * and the section that is open. Each section owns its state in its own hook;
 * the shell holds one instance of each so a section keeps its place when the
 * user switches away and back.
 */
function AppShell() {
  // An explicit choice (the saved toggle) wins; otherwise follow the OS setting.
  const [savedTheme, setSavedTheme] = useState<Theme | null>(getSavedTheme);
  const systemTheme = useSyncExternalStore(subscribeSystemTheme, getSystemTheme);
  const theme: Theme = savedTheme ?? systemTheme;

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  const toggleTheme = () => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setSavedTheme(next);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage errors
    }
  };
  // Navigation & Multi-Domain (in the URL: ?domain=…&tab=…)
  const { nav, navigate } = useUrlNavigation();
  const activeDomain = nav.domain;
  const activeTab = nav.tab;
  const setActiveTab = (tab: MainTab) => navigate({ domain: activeDomain, tab });
  const selectDomain = (domain: SUTDomain) =>
    navigate({ domain, tab: activeTab === "qa-platform" ? "flights" : activeTab });

  // Health: undefined until /health answers, null when the check failed.
  const [health, setHealth] = useState<HealthStatus | null | undefined>(undefined);
  // The public Vercel demo blocks state-changing requests (see production_safety.py).
  const readOnlyConfirmed = health?.public_demo_read_only === true;
  // Fail-safe: steps that save data stay off until /health says the backend is writable,
  // so forms are never briefly enabled on the public demo (gap review N8).
  const healthUnknown = health === undefined || health === null;
  const readOnlyDemo = readOnlyConfirmed || healthUnknown;

  // Live AI Provider Status (footer status line)
  const [aiProviderStatus, setAiProviderStatus] = useState<AIProviderStatusData | null>(null);
  const [aiStatusFailed, setAiStatusFailed] = useState(false);

  // Section state (each with its own loading, error and success messages)
  // On the confirmed read-only public site, booking steps run as browser-only demo actions.
  // Not while /health is unknown: the fail-safe keeps them off until it answers.
  const airlineBooking = useAirlineBooking(readOnlyConfirmed);
  const manageBooking = useManageBooking(readOnlyConfirmed);
  const qaPlatform = useQaPlatform();

  const loadHealth = useCallback(() => {
    // A good answer arrives through onHealthAnswer below; a late failure does not undo it.
    fetchHealth().catch(() => setHealth((current) => current ?? null));
  }, []);
  const loadAiStatus = useCallback(() => {
    fetchAIProvidersStatus()
      .then(setAiProviderStatus)
      .catch(() => setAiStatusFailed(true));
  }, []);
  const retryBackend = () => {
    setHealth(undefined);
    setAiStatusFailed(false);
    loadHealth();
    loadAiStatus();
  };

  // Take every good /health answer, also one that the Retry of a view asked for.
  useEffect(() => onHealthAnswer(setHealth), []);

  // Initial load: only what the shell shows. QA data loads when its tab opens.
  useEffect(() => {
    // Acquire safe server-side controlled demo identity for friction-free demo flow
    ensureAuthSession().catch(() => {});

    loadHealth();
    loadAiStatus();
  }, [loadHealth, loadAiStatus]);

  // Start here panel: first-visit intro with a short tour (gap review M15).
  const { open: startHereOpen, dismiss: dismissStartHere, reopen: reopenStartHere, focusRequest: startHereFocus } =
    useStartHere();
  const { qaSubTab, setQaSubTab } = qaPlatform;
  // Each tour click asks the shell to bring the opened panel into view.
  const mainPanelRef = useRef<HTMLDivElement>(null);
  const [tourRequest, setTourRequest] = useState(0);
  useEffect(() => {
    if (tourRequest === 0 || !mainPanelRef.current) return;
    return focusOpenedPanel(mainPanelRef.current);
  }, [tourRequest]);
  const goToTourStep = (step: TourStepId) => {
    setTourRequest((n) => n + 1);
    switch (step) {
      case "flights":
        navigate({ domain: "airline", tab: "flights" });
        break;
      case "manage":
        navigate({ domain: "airline", tab: "manage" });
        break;
      case "domains":
        navigate({ domain: "healthcare", tab: "flights" });
        break;
      case "qa-overview":
      case "qa-tests":
        // Set the sub-tab first: the QA view writes it into the URL when it opens.
        setQaSubTab(step === "qa-tests" ? "tests" : "overview");
        navigate({ domain: activeDomain, tab: "qa-platform" });
        break;
    }
  };
  const currentTourStep: TourStepId | null =
    activeTab === "qa-platform"
      ? qaSubTab === "overview"
        ? "qa-overview"
        : qaSubTab === "tests"
        ? "qa-tests"
        : null
      : activeDomain !== "airline"
      ? "domains"
      : activeTab === "manage"
      ? "manage"
      : "flights";

  const { setLookupQuery } = manageBooking;
  const openInTracker = (reference: string) => {
    setLookupQuery(reference);
    setActiveTab("manage");
  };

  // Which main tab is selected; non-airline domains show one workflow tab.
  const activeMainTab: "flights" | "manage" | "domain-workflow" | "qa-platform" =
    activeTab === "qa-platform" ? "qa-platform" : activeDomain === "airline" ? activeTab : "domain-workflow";

  const domainIcon = DOMAIN_TABS.find((domain) => domain.id === activeDomain)?.icon ?? "📡";

  const domainDemo = DOMAIN_DEMOS[activeDomain];
  useEffect(() => {
    const section = activeTab === "qa-platform" ? "QA platform" : domainDemo;
    document.title = `${section} | QA Intelligence Hub`;
  }, [activeTab, domainDemo]);

  const healthLabel = health
    ? `Backend: ${health.status.toUpperCase()}`
    : health === null
    ? "Backend: UNAVAILABLE"
    : "Connecting...";
  const aiLive = aiProviderStatus?.current_mode === "LIVE_PROVIDER";
  const aiLabel = aiProviderStatus
    ? `AI: ${aiProviderStatus.active_provider.toUpperCase()} (${aiLive ? "LIVE" : "HERMETIC"})`
    : aiStatusFailed
    ? "AI: UNAVAILABLE"
    : "AI: checking...";
  const aiTitle = !aiProviderStatus
    ? "The AI provider status comes from the backend."
    : aiLive
    ? "LIVE: answers come from a real AI provider."
    : "HERMETIC: offline mock mode. Answers come from built-in mock responses; no external AI service is called.";

  return (
    <ReadOnlyDemoContext.Provider value={readOnlyDemo}>
      <DemoWritesContext.Provider value={readOnlyConfirmed}>
      <a className="skip-link" href={`#${MAIN_CONTENT_ID}`}>Skip to main content</a>
      {/* Header */}
      <header className="app-header">
        <div className="header-inner">
          <div className="brand">
            <div className="brand-icon" aria-hidden="true">{domainIcon}</div>
            <div>
              <h1 className="brand-title">
                QA Intelligence Hub
                <span className="brand-badge">Platform v0.1</span>
              </h1>
              <div className="brand-subtitle">
                Quality engineering portfolio · {domainDemo}
              </div>
            </div>
          </div>

          <div className="header-status" style={{ display: "flex", gap: "10px", alignItems: "center" }}>
            <button
              type="button"
              className="theme-toggle-btn"
              data-testid="theme-toggle-btn"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            >
              {theme === "dark" ? (
                <>
                  <span className="theme-toggle-icon" aria-hidden="true">☀️</span>
                  <span className="theme-toggle-text">Light Mode</span>
                </>
              ) : (
                <>
                  <span className="theme-toggle-icon" aria-hidden="true">🌙</span>
                  <span className="theme-toggle-text">Dark Mode</span>
                </>
              )}
            </button>
          </div>
        </div>
      </header>

      {/* Persistent Multi-Domain Workspace Selector */}
      <nav className="domain-selector-bar" role="region" aria-label="System Under Test Domain Selector" data-testid="domain-selector">
        <div className="domain-selector-group">
          <span className="domain-selector-label" id="domain-selector-label">
            Domain <abbr title="System under test">SUT</abbr>:
          </span>
          <div
            className="domain-selector-tabs"
            role="tablist"
            aria-label="Domain Selection"
            aria-describedby="domain-selector-help"
          >
            {DOMAIN_TABS.map((domain) => {
              const selected = activeDomain === domain.id;
              return (
                <button
                  key={domain.id}
                  type="button"
                  role="tab"
                  onKeyDown={handleTabKeyDown}
                  id={`domain-tab-${domain.id}`}
                  aria-selected={selected}
                  aria-controls="domain-tabpanel"
                  tabIndex={selected ? 0 : -1}
                  className={`domain-tab-btn ${selected ? "active" : ""}`}
                  onClick={() => selectDomain(domain.id)}
                  data-testid={`domain-select-${domain.id}`}
                >
                  <span aria-hidden="true">{domain.icon}</span> {domain.label}
                </button>
              );
            })}
          </div>
          <span className="jargon-help" id="domain-selector-help" data-testid="domain-selector-help">
            System under test: the demo app the tests run against. Pick one to explore.
          </span>
        </div>
      </nav>

      {/* Main Content */}
      <main className="app-container" id={MAIN_CONTENT_ID} tabIndex={-1}>
        <div role="tabpanel" id="domain-tabpanel" aria-labelledby={`domain-tab-${activeDomain}`}>
        <StartHerePanel
          open={startHereOpen}
          onDismiss={dismissStartHere}
          onTourStep={goToTourStep}
          currentStep={currentTourStep}
          focusRequest={startHereFocus}
        />

        {/* Navigation Tabs (WAI-ARIA tabs: roving tabindex, arrow keys move focus) */}
        <div className="nav-tabs" role="tablist" aria-label="Main Navigation">
          {activeDomain === "airline" ? (
            <>
              <button
                type="button"
                role="tab"
                onKeyDown={handleTabKeyDown}
                id="main-tab-flights"
                aria-selected={activeMainTab === "flights"}
                aria-controls="main-tabpanel"
                tabIndex={activeMainTab === "flights" ? 0 : -1}
                className={`tab-btn ${activeTab === "flights" ? "active" : ""}`}
                onClick={() => setActiveTab("flights")}
                data-testid="tab-flights"
              >
                <span aria-hidden="true">✈️</span> Flight Booking & 3DS
              </button>
              <button
                type="button"
                role="tab"
                onKeyDown={handleTabKeyDown}
                id="main-tab-manage"
                aria-selected={activeMainTab === "manage"}
                aria-controls="main-tabpanel"
                tabIndex={activeMainTab === "manage" ? 0 : -1}
                className={`tab-btn ${activeTab === "manage" ? "active" : ""}`}
                onClick={() => setActiveTab("manage")}
                data-testid="tab-manage"
              >
                <span aria-hidden="true">🔍</span> Track Booking
              </button>
            </>
          ) : (
            <button
              type="button"
              role="tab"
              onKeyDown={handleTabKeyDown}
              id="main-tab-domain-workflow"
              aria-selected={activeMainTab === "domain-workflow"}
              aria-controls="main-tabpanel"
              tabIndex={activeMainTab === "domain-workflow" ? 0 : -1}
              className={`tab-btn ${activeTab !== "qa-platform" ? "active" : ""}`}
              onClick={() => setActiveTab("flights")}
              data-testid="tab-domain-workflow"
            >
              <span aria-hidden="true">{domainIcon}</span>{" "}
              {activeDomain === "healthcare" && "Clinical Patient & RX Workflow"}
              {activeDomain === "fintech" && "Banking Ledger & Transfers Workflow"}
              {activeDomain === "ecommerce" && "Retail Catalog & Checkout Workflow"}
              {activeDomain === "telecom" && "5G Provisioning & Rating Workflow"}
            </button>
          )}
          <button
            type="button"
            role="tab"
            onKeyDown={handleTabKeyDown}
            id="main-tab-qa-platform"
            aria-selected={activeMainTab === "qa-platform"}
            aria-controls="main-tabpanel"
            tabIndex={activeMainTab === "qa-platform" ? 0 : -1}
            className={`tab-btn ${activeTab === "qa-platform" ? "active" : ""}`}
            onClick={() => setActiveTab("qa-platform")}
            data-testid="tab-qa-platform"
          >
            <span aria-hidden="true">🛡️</span> QA Architecture & Quality Gates
          </button>
        </div>

        <div role="tabpanel" id="main-tabpanel" ref={mainPanelRef} aria-labelledby={`main-tab-${activeMainTab}`}>

        {/* Until /health answers (or when it fails) saving is off: say why. */}
        {healthUnknown && activeTab !== "qa-platform" && (
          <StatusBanner tone="info" testId="readonly-pending-banner">
            {health === undefined ? (
              "Checking the backend… steps that save data stay switched off until it answers."
            ) : (
              <>
                The backend health check failed, so steps that save data stay switched off.{" "}
                <button type="button" className="btn btn-secondary btn-sm" onClick={retryBackend} data-testid="health-retry-btn">
                  Retry
                </button>
              </>
            )}
          </StatusBanner>
        )}

        {/* Read-only public demo notice */}
        {readOnlyConfirmed && activeTab !== "qa-platform" && (
          <StatusBanner tone="info" testId="readonly-demo-banner">
            You&apos;re viewing the live demo. Searching and browsing work. Saving data (bookings, payments,
            cancellations, new records) is turned off to keep the demo safe for everyone. Explore real test results
            and follow a real requirement to production: see QA Architecture &amp; Quality Gates → See the full flow.
          </StatusBanner>
        )}

        {/* Each section loads its code on first use and keeps its own banners. */}
        <Suspense fallback={null}>
          {/* TAB 1: FLIGHT BOOKING & 3DS PAYMENT */}
          {activeTab === "flights" && activeDomain === "airline" && (
            <AirlineView booking={airlineBooking} onViewInTracker={openInTracker} />
          )}

          {/* TAB 2: TRACK / LOOKUP BOOKING */}
          {activeTab === "manage" && activeDomain === "airline" && (
            <ManageBookingView manage={manageBooking} />
          )}

          {/* DOMAIN VIEW: HEALTHCARE */}
          {activeTab !== "qa-platform" && activeDomain === "healthcare" && (
            <HealthcareView />
          )}

          {/* DOMAIN VIEW: FINTECH */}
          {activeTab !== "qa-platform" && activeDomain === "fintech" && (
            <FinTechView />
          )}

          {/* DOMAIN VIEW: E-COMMERCE */}
          {activeTab !== "qa-platform" && activeDomain === "ecommerce" && (
            <EcommerceView />
          )}

          {/* DOMAIN VIEW: TELECOM */}
          {activeTab !== "qa-platform" && activeDomain === "telecom" && (
            <TelecomView />
          )}

          {/* TAB 3: QA ARCHITECTURE & QUALITY GATES */}
          {activeTab === "qa-platform" && <QaPlatformView qa={qaPlatform} aiProviderStatus={aiProviderStatus} />}
        </Suspense>
        </div>
        </div>
      </main>

      {/* Footer */}
      <footer className="app-footer" data-testid="app-footer">
        <p>QA Intelligence Hub: Production-Oriented Quality Engineering & Architecture Portfolio</p>
        <p className="footer-links">
          <a href={REPO_URL} target="_blank" rel="noopener noreferrer" data-testid="footer-github-link">
            Source code on GitHub
          </a>
          {" · "}
          <a href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer" data-testid="footer-feedback-link">
            Send feedback
          </a>
          {" · "}
          <a href="/THIRD_PARTY_NOTICES.txt" data-testid="footer-notices-link">
            Third-party notices
          </a>
          {" · "}
          <button type="button" className="footer-link-btn" data-testid="start-here-open" onClick={reopenStartHere}>
            Start here
          </button>
        </p>
        {/* Service status: kept out of the header so that stays clean, but still on every page. */}
        <p className="footer-status">
          <span className="footer-status-item" data-testid="health-status-pill">
            <span className={`status-dot ${health?.status === "healthy" ? "online" : "offline"}`} />
            <span>{healthLabel}</span>
          </span>
          <span className="footer-status-item" data-testid="ai-provider-pill" title={aiTitle}>
            <span className={`status-dot ${aiProviderStatus ? "online status-dot-ai" : ""}`} />
            <span>{aiLabel}</span>
          </span>
        </p>
        <details className="footer-glossary" data-testid="footer-glossary">
          <summary>Terms used on this site</summary>
          <dl>
            <dt>SUT (Domain SUT)</dt>
            <dd>System under test: the demo app that the tests run against (airline, healthcare, fintech, e-commerce or telecom).</dd>
            <dt>HERMETIC</dt>
            <dd>Offline mock mode: the AI features answer with built-in mock responses, so no external AI service is called.</dd>
            <dt>Rule-based QA assistants</dt>
            <dd>The five QA assistants (for example root cause analysis) follow fixed rules. They do not call an LLM.</dd>
            <dt>RAG</dt>
            <dd>Retrieval-augmented generation: find matching policy text first, then answer from it.</dd>
            <dt>NDC</dt>
            <dd>New Distribution Capability: an airline industry standard for selling flights and extras.</dd>
            <dt>3DS</dt>
            <dd>3-D Secure: the extra check a bank asks for when a card pays online. Here it is simulated.</dd>
            <dt>FHIR</dt>
            <dd>Fast Healthcare Interoperability Resources: the HL7 format for health records.</dd>
            <dt>BSS, CDR, CPNI</dt>
            <dd>
              Telecom terms: business support systems (plans and billing), call detail record (one call or data session),
              and customer proprietary network information (private usage data).
            </dd>
            <dt>FSM</dt>
            <dd>
              Finite state machine: a fixed list of allowed status changes. The shop and telecom demos use one to decide
              which status an order or a phone line can move to next.
            </dd>
            <dt>pain.001.001.09</dt>
            <dd>The ISO 20022 message type a bank customer sends to start a credit transfer (a payment instruction).</dd>
            <dt>Synthetic data</dt>
            <dd>All names, accounts, patients and payments here are made up. Never enter real personal details.</dd>
          </dl>
        </details>
      </footer>
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>
  );
}

/**
 * The app, or NotFoundView when the page was opened at a path that is not the
 * app's (gap review S29: no soft 200 for unknown paths). The path never changes
 * while the app runs, since navigation only rewrites the query string.
 */
export function App() {
  const { pathname } = window.location;
  if (!isAppPath(pathname)) return <NotFoundView pathname={pathname} />;
  return <AppShell />;
}

export default App;
