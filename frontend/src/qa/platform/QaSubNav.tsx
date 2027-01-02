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
  const groups: { name: string; items: Item[] }[] = [
    {
      name: "Start",
      items: [
        { tab: "overview", testId: "qa-subtab-overview", label: "🏛️ Architecture Overview" },
        { tab: "flow", testId: "qa-subtab-flow", label: "🧭 See the full flow" },
      ],
    },
    {
      name: "Results",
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
      items: [
        { tab: "gate", testId: "qa-subtab-gate", label: "🛡️ Quality Gate Simulation" },
        { tab: "value", testId: "qa-subtab-value", label: "📈 QA Value" },
        { tab: "engineering", testId: "qa-subtab-engineering", label: "Engineering & Release" },
      ],
    },
    {
      name: "AI & tools",
      items: [
        { tab: "ai", testId: "qa-subtab-ai", label: "🤖 AI & Rule-based Assistants" },
        { tab: "runner", testId: "qa-subtab-runner", label: "⚡ Test Runner & Impact Simulator" },
        { tab: "self-heal", testId: "qa-subtab-self-heal", label: "🩺 Locator Suggestion & Benchmark" },
      ],
    },
  ];
  return (
    <div className="qpv-subnav-groups">
      {groups.map((group) => (
        <div className="qpv-subnav-group" role="group" aria-label={group.name} key={group.name}>
          <span className="qpv-subnav-group-label" aria-hidden="true">{group.name}</span>
          <div className="subnav-tabs qpv-subnav qpv-subnav-row">
            {group.items.map((item) => (
              <button
                key={item.tab}
                type="button"
                className={`subnav-btn ${qaSubTab === item.tab ? "active" : ""}`}
                aria-current={qaSubTab === item.tab ? "true" : undefined}
                onClick={() => setQaSubTab(item.tab as QaSubTabId)}
                data-testid={item.testId}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
