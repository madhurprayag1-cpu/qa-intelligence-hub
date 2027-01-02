import { request } from "../../api";
import type { ApiSchema } from "../../apiContract";
import { useApiResource } from "../../hooks/useApiResource";
import "./DeliveryFlow.css";
import { FLOW_STEPS, REPO, SHA_PATTERN, WALKTHROUGH_SHA } from "./deliveryFlowSteps";

/** Public, read-only walkthrough of one real requirement, from issue to live. */
export function DeliveryFlow() {
  const ready = useApiResource("delivery-flow-live", (signal) =>
    request<ApiSchema<"ReadinessResponse">>("/health/ready", { signal, cache: "no-store" }),
  );
  const liveSha = ready.data?.revision;
  const validLive = liveSha && SHA_PATTERN.test(liveSha) ? liveSha : null;
  const sameAsWalkthrough = validLive === WALKTHROUGH_SHA;

  return (
    <div className="card fade-in dfl-flow" data-testid="delivery-flow">
      <h2 className="card-title">Full delivery flow: one real requirement, from issue to live</h2>
      <p className="card-subtitle">
        Every step below links to the real record on GitHub. Nothing here can change the site.
      </p>
      <p className="dfl-honest" data-testid="delivery-flow-honesty">
        What is automatic and what is not: an AI agent wrote this change as an ordinary pull request, and a person
        started several steps by hand (the dry run, the pull request and the staging rehearsal). The fully automatic
        requirement-to-production flow is not switched on yet. The release itself did start and run by itself.
      </p>
      <ol className="dfl-steps">
        {FLOW_STEPS.map((step) => (
          <li key={step.id} className="dfl-step" data-testid={`flow-step-${step.id}`}>
            <h3 className="dfl-step-title">{step.title}</h3>
            <span className="dfl-how">{step.how}</span>
            <p className="dfl-text">{step.text}</p>
            <p className="dfl-links">
              {step.links.map((link) => (
                <a key={link.href} href={link.href} target="_blank" rel="noreferrer">
                  {link.label}
                </a>
              ))}
            </p>
          </li>
        ))}
        <li className="dfl-step" data-testid="flow-step-live">
          <h3 className="dfl-step-title">7. Live now</h3>
          <span className="dfl-how">Automatic</span>
          <p className="dfl-text" data-testid="flow-live-revision">
            {validLive
              ? sameAsWalkthrough
                ? `This site is serving commit ${validLive.slice(0, 7)}, the commit from this walkthrough.`
                : `This site is serving commit ${validLive.slice(0, 7)}, a later release than the one walked through above.`
              : ready.loading
                ? "Checking which version is live…"
                : "The live version could not be read right now."}
          </p>
          <p className="dfl-links">
            {validLive ? (
              <a href={`${REPO}/commit/${validLive}/checks`} target="_blank" rel="noreferrer">
                CI checks of the live commit
              </a>
            ) : (
              <a href={`${REPO}/actions`} target="_blank" rel="noreferrer">
                All workflow runs
              </a>
            )}
          </p>
        </li>
      </ol>
    </div>
  );
}
