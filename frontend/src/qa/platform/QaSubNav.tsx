import { NavMenu } from "../../components/NavMenu";
import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";
import type { QaSubTab as QaSubTabId } from "../../navigation";

type Item = { tab: string; testId: string; label: string };

/** Sub-tabs in four labelled groups, so they fit on fewer lines. */
export function QaSubNav({ qa }: { qa: QaPlatformState }) {
  const {
    qaSubTab,
    setQaSubTab,
    catalogSummary,
    catalogSummaryState,
    defectsState,
    defectsList,
  } = qa;
  const groups: { name: string; key: string; items: Item[] }[] = [
    {
      name: "Start",
      key: "start",
      items: [
        { tab: "overview", testId: "qa-subtab-overview", label: "🏛️ Architecture Overview" },
        { tab: "flow", testId: "qa-subtab-flow", label: "🧭 See the full flow" },
      ],
    },
    {
      name: "Results",
      key: "results",
      items: [
        { tab: "tests", testId: "qa-subtab-tests", label: "📋 Test Explorer & History" },
        { tab: "runs", testId: "qa-subtab-runs", label: "🚀 Run Explorer" },
        {
          tab: "catalog",
          testId: "qa-subtab-catalog",
          label: `📚 Test Catalog (${displayCount(catalogSummary?.total_capabilities, catalogSummaryState)})`,
        },
        {
          tab: "defects",
          testId: "qa-subtab-defects",
          label: `🐛 Defect Engineering (${displayCount(defectsState === "ok" ? defectsList.length : null, defectsState)})`,
        },
      ],
    },
    {
      name: "Quality",
      key: "quality",
      items: [
        { tab: "gate", testId: "qa-subtab-gate", label: "🛡️ Quality Gate Simulation" },
        { tab: "value", testId: "qa-subtab-value", label: "📈 QA Value" },
        { tab: "engineering", testId: "qa-subtab-engineering", label: "Engineering & Release" },
      ],
    },
    {
      name: "AI & tools",
      key: "ai",
      items: [
        { tab: "ai", testId: "qa-subtab-ai", label: "🤖 AI & Rule-based Assistants" },
        { tab: "runner", testId: "qa-subtab-runner", label: "⚡ Test Runner & Impact Simulator" },
        { tab: "self-heal", testId: "qa-subtab-self-heal", label: "🩺 Locator Suggestion & Benchmark" },
      ],
    },
  ];
  return (
    <nav className="qpv-subnav-menus" aria-label="QA sections">
      {groups.map((group) => (
        <NavMenu
          key={group.name}
          label={group.name}
          testId={`qa-menu-${group.key}`}
          currentId={group.items.some((item) => item.tab === qaSubTab) ? qaSubTab : null}
          items={group.items.map((item) => ({
            id: item.tab,
            label: item.label,
            testId: item.testId,
            onSelect: () => setQaSubTab(item.tab as QaSubTabId),
          }))}
        />
      ))}
    </nav>
  );
}
