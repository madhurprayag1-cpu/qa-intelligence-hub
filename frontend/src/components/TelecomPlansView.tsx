import type { TelecomPlan } from "../types";
import { onActivationKey } from "../utils/keyboard";
import { LoadError, LoadingSkeleton } from "./DataState";

type TelecomPlansViewProps = {
  plans: TelecomPlan[];
  plansLoading: boolean;
  plansError: string | null;
  selectedPlanId: string;
  onSelectPlan: (planId: string) => void;
  onRetry: () => void;
};

export function TelecomPlansView({
  plans,
  plansLoading,
  plansError,
  selectedPlanId,
  onSelectPlan,
  onRetry,
}: TelecomPlansViewProps) {
  return (
    <section className="form-card" data-testid="plans-section">
      <div className="card-header-styled">
        <span className="step-num">1</span>
        <div>
          <h3>5G Tariff & Mobile Data Plans</h3>
          <p className="subtext">Select enterprise or consumer subscription plans with allowances</p>
        </div>
      </div>

      {plansLoading && plans.length === 0 && (
        <LoadingSkeleton rows={3} label="Loading plans…" testId="plans-loading" />
      )}
      {plansError && (
        <LoadError title="Plans unavailable" message={plansError} onRetry={onRetry} testId="plans-load-error" />
      )}
      <div className="plan-cards-grid mt-2" data-testid="plans-list">
        {plans.map((p) => (
          <div
            key={p.plan_id}
            className={`plan-card ${selectedPlanId === p.plan_id ? "selected-plan" : ""}`}
            role="button"
            tabIndex={0}
            aria-pressed={selectedPlanId === p.plan_id}
            onClick={() => onSelectPlan(p.plan_id)}
            onKeyDown={onActivationKey(() => onSelectPlan(p.plan_id))}
            data-testid={`plan-card-${p.plan_id}`}
          >
            <div className="plan-card-top">
              <strong className="plan-name">{p.name}</strong>
            <span className="status-badge badge-active">{p.plan_type}</span>
            </div>
            <div className="plan-price mt-1">
              ${p.monthly_fee.toFixed(2)} <span className="text-xs text-secondary">/ month</span>
            </div>
            <div className="plan-features text-sm mt-2">
              <div>📶 <strong>{p.data_gb_included} GB</strong> 5G Data</div>
              <div>📞 <strong>{p.voice_minutes_included}</strong> Voice Minutes</div>
              <div>💬 <strong>{p.sms_included}</strong> SMS Allowance</div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
