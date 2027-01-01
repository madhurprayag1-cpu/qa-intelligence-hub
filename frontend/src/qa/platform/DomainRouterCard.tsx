import { useRef, useState } from "react";
import { request } from "../../api";
import type { ApiResponse } from "../../apiContract";
import type { SUTDomain } from "../../navigation";

const DOMAINS: { id: SUTDomain; label: string }[] = [
  { id: "airline", label: "Airline" },
  { id: "healthcare", label: "Healthcare" },
  { id: "fintech", label: "FinTech" },
  { id: "ecommerce", label: "E-Commerce" },
  { id: "telecom", label: "Telecom" },
];

type DomainSuggestion = ApiResponse<"/qa/requirements/route/suggest", "post">;
type RoutingDecision = ApiResponse<"/qa/requirements/route/lock", "post">;

function sameDomains(left: SUTDomain[], right: SUTDomain[]) {
  return left.length === right.length && left.every(domain => right.includes(domain));
}

function domainName(id: SUTDomain) {
  return DOMAINS.find(domain => domain.id === id)?.label ?? id;
}

export function DomainRouterCard() {
  const [requirement, setRequirement] = useState("");
  const [primary, setPrimary] = useState<SUTDomain | "">("");
  const [secondary, setSecondary] = useState<SUTDomain[]>([]);
  const [suggestion, setSuggestion] = useState<DomainSuggestion | null>(null);
  const [receipt, setReceipt] = useState<RoutingDecision | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const generation = useRef(0);
  const preferredPrimary = useRef(false);
  const inFlight = useRef<AbortController | null>(null);

  function invalidate() {
    generation.current += 1;
    inFlight.current?.abort();
    inFlight.current = null;
    setBusy(false);
    setError("");
    setReceipt(null);
  }

  function beginRequest() {
    invalidate();
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    return { id: generation.current, signal: controller.signal };
  }

  const override = suggestion !== null && (suggestion.status !== "suggested" ||
    primary !== suggestion.primary_domain || !sameDomains(secondary, suggestion.secondary_domains));

  async function suggest() {
    const { id, signal } = beginRequest();
    setSuggestion(null);
    try {
      const result = await request<DomainSuggestion>("/qa/requirements/route/suggest", {
        method: "POST", auth: "required", json: { requirement }, signal,
      });
      if (id !== generation.current) return;
      setSuggestion(result);
      if (!preferredPrimary.current) {
        setPrimary(result.primary_domain ?? "");
        setSecondary(result.secondary_domains);
      }
    } catch {
      if (id === generation.current) setError("Could not suggest domains. Please try again.");
    } finally {
      if (id === generation.current) setBusy(false);
    }
  }

  async function lock() {
    if (!suggestion || !primary) return;
    const { id, signal } = beginRequest();
    try {
      const result = await request<RoutingDecision>("/qa/requirements/route/lock", {
        method: "POST", auth: "required", signal,
        json: {
          requirement, suggestion_digest: suggestion.digest, primary_domain: primary,
          secondary_domains: secondary, override,
        },
      });
      if (id !== generation.current) return;
      setReceipt(result);
    } catch {
      if (id === generation.current) {
        setSuggestion(null);
        setError("Could not lock routing. Please suggest again and review your selection.");
      }
    } finally {
      if (id === generation.current) setBusy(false);
    }
  }

  return (
    <section className="card" aria-label="Domain Router">
      <h3 className="card-title">Domain Router</h3>
      <p>Use synthetic requirements only. Get deterministic domain recommendations and confirm the routing for an owner-reviewed development request. Confirmation does not run agents, create a pull request or authorize deployment.</p>
      <label htmlFor="domain-router-requirement">Synthetic requirement</label>
      <textarea
        id="domain-router-requirement" className="form-input" rows={4} maxLength={5000}
        value={requirement}
        onChange={event => {
          invalidate();
          setRequirement(event.target.value);
          setSuggestion(null);
          setPrimary("");
          setSecondary([]);
          preferredPrimary.current = false;
        }}
      />
      <label htmlFor="domain-router-primary">Primary domain</label>
      <select
        id="domain-router-primary" className="form-input" value={primary}
        onChange={event => {
          invalidate();
          const selected = event.target.value as SUTDomain | "";
          preferredPrimary.current = Boolean(selected);
          setPrimary(selected);
          setSecondary(previous => previous.filter(domain => domain !== selected));
        }}
      >
        <option value="">Choose automatically</option>
        {DOMAINS.map(domain => <option key={domain.id} value={domain.id}>{domain.label}</option>)}
      </select>
      <fieldset>
        <legend>Secondary domains</legend>
        {DOMAINS.map(domain => (
          <label key={domain.id} className="checkbox-label">
            <input id={`domain-router-secondary-${domain.id}`} type="checkbox" aria-label={`Secondary ${domain.label}`}
              checked={secondary.includes(domain.id)} disabled={primary === domain.id}
              onChange={event => {
                invalidate();
                preferredPrimary.current = true;
                setSecondary(previous => event.target.checked ? [...previous, domain.id] : previous.filter(item => item !== domain.id));
              }}
            />
            {domain.label}{" "}
          </label>
        ))}
      </fieldset>
      <button type="button" className="btn btn-primary" disabled={busy || requirement.trim().length < 5} onClick={() => { void suggest(); }}>Suggest domains</button>
      {busy && <p role="status">Checking routing…</p>}
      {error && <p role="alert">{error}</p>}
      {suggestion && (
        <div>
          <h4>Suggested routing</h4>
          <p>{suggestion.status === "ambiguous" ? "Ambiguous routing: choose explicitly." :
            suggestion.status === "unknown" ? "Unknown routing: choose explicitly." :
            `Primary: ${suggestion.primary_domain ? domainName(suggestion.primary_domain) : "None"}`}</p>
          <p>Suggested secondary: {suggestion.secondary_domains.map(domainName).join(", ") || "None"}</p>
          {suggestion.candidates.map(candidate => (
            <div key={candidate.domain_id}>
              <h5>{domainName(candidate.domain_id)} (score {candidate.score})</h5>
              <ul>{candidate.evidence.map(evidence => <li key={evidence}>{evidence}</li>)}</ul>
              <p>Components: {candidate.component_ids.join(", ") || "None"}</p>
              <p>Tests: {candidate.test_ids.join(", ") || "None"}</p>
            </div>
          ))}
          <button type="button" className="btn btn-primary" disabled={busy || !primary || receipt !== null} onClick={() => { void lock(); }}>
            {override ? "Override route" : "Confirm route"}
          </button>
        </div>
      )}
      {receipt && (
        <div>
          <p role="status">Routing confirmed. The receipt binds this requirement to the chosen domains for owner review; it does not authenticate the repository owner or authorize execution or release.</p>
          <h4>Owner development handoff</h4>
          <p>Only the authenticated repository owner can submit a trusted feature request and approve exact development paths. Do not enter customer data or secrets.</p>
          <label htmlFor="domain-router-problem">Owner issue Problem statement</label>
          <textarea id="domain-router-problem" className="form-input" rows={4} readOnly value={requirement.replace(/\r\n?/g, "\n").normalize("NFC")} />
          <label htmlFor="domain-router-receipt">Locked routing receipt</label>
          <textarea id="domain-router-receipt" className="form-input" rows={8} readOnly value={JSON.stringify(receipt, null, 2)} />
          <ol>
            <li><a href="https://github.com/madhurprayag1-cpu/qa-intelligence-hub/issues/new?template=feature_request.yml" target="_blank" rel="noopener noreferrer">Open feature request form</a>, copy the Problem statement exactly, and add proposed behavior, testable acceptance criteria and risks.</li>
            <li><a href="https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/requirement-delivery.yml" target="_blank" rel="noopener noreferrer">Open owner delivery workflow</a>. Dispatch external-plan with the open issue number, current main SHA, owner-approved paths and this exact receipt.</li>
            <li>After verifying the external-plan digest, dispatch external-task with those same inputs and the approved requirement digest. This produces a scoped task for a trusted external development worker; it does not itself run that worker or merge or deploy changes.</li>
          </ol>
        </div>
      )}
    </section>
  );
}
