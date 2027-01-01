import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QaOverviewTab } from "./QaOverviewTab";

const digest = "a".repeat(64);
const suggestion = {
  policy_version: "v1", requirement_digest: "b".repeat(64), status: "suggested",
  primary_domain: "airline", secondary_domains: ["fintech"],
  candidates: [{ domain_id: "airline", score: 4, evidence: ["booking"], component_ids: ["flight"], test_ids: ["test-booking"] }],
  digest,
};
const decision = {
  policy_version: "v1", requirement_digest: suggestion.requirement_digest,
  primary_domain: "airline", secondary_domains: ["fintech"], decision_type: "confirmed",
  suggestion_digest: digest, digest: "c".repeat(64), component_ids: ["flight"], test_ids: ["test-booking"],
};
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const req = "Synthetic airline booking and payment retry";
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;

beforeEach(() => {
  window.localStorage.setItem("qa_auth_token", "synthetic-token");
  fetchMock = vi.fn<typeof fetch>();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});
const input = () => screen.getByLabelText("Synthetic requirement");
const suggest = () => screen.getByRole("button", { name: "Suggest domains" });
const primary = () => screen.getByLabelText("Primary domain");
function enter() { fireEvent.change(input(), { target: { value: req } }); }
function sentRequest(index: number) {
  const call = fetchMock.mock.calls[index];
  if (!call) throw new Error("Expected HTTP request");
  const [url, init] = call;
  if (typeof url !== "string" || typeof init?.body !== "string") throw new Error("Expected JSON HTTP request");
  const payload: unknown = JSON.parse(init.body);
  return { url, payload };
}

describe("Domain Router", () => {
  it("submits a synthetic requirement, shows evidence and confirms the exact suggestion", async () => {
    fetchMock.mockResolvedValueOnce(response(suggestion)).mockResolvedValueOnce(response(decision));
    render(<QaOverviewTab />);
    enter();
    expect(screen.queryByRole("button", { name: "Confirm route" })).not.toBeInTheDocument();
    fireEvent.click(suggest());
    expect(await screen.findByText("booking", { exact: true })).toBeInTheDocument();
    expect(primary()).toHaveValue("airline");
    expect(screen.getByLabelText("Secondary FinTech")).toBeChecked();
    expect(sentRequest(0).url).toMatch(/\/qa\/requirements\/route\/suggest$/);
    expect(sentRequest(0).payload).toEqual({ requirement: req });
    fireEvent.click(screen.getByRole("button", { name: "Confirm route" }));
    await waitFor(() => expect(JSON.parse(screen.getByLabelText<HTMLTextAreaElement>("Locked routing receipt").value)).toEqual(decision));
    expect(screen.getByLabelText("Owner issue Problem statement")).toHaveValue(req);
    expect(screen.getByRole("link", { name: "Open feature request form" })).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/issues/new?template=feature_request.yml");
    expect(screen.getByRole("link", { name: "Open owner delivery workflow" })).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/requirement-delivery.yml");
    expect(screen.getByText(/Dispatch external-plan/)).toBeInTheDocument();
    expect(screen.getByText(/external-task/)).toBeInTheDocument();
    expect(sentRequest(1).url).toMatch(/\/qa\/requirements\/route\/lock$/);
    expect(sentRequest(1).payload).toEqual({
      requirement: req, suggestion_digest: digest, primary_domain: "airline", secondary_domains: ["fintech"], override: false,
    });
    fireEvent.change(input(), { target: { value: req + " changed" } });
    expect(screen.queryByLabelText("Locked routing receipt")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Owner issue Problem statement")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm route" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it("offers every domain and requires an explicit override for ambiguous routing", async () => {
    fetchMock.mockResolvedValueOnce(response({ ...suggestion, status: "ambiguous", primary_domain: null, secondary_domains: [] }))
      .mockResolvedValueOnce(response({ ...decision, primary_domain: "telecom", secondary_domains: [], decision_type: "override" }));
    render(<QaOverviewTab />);
    enter();
    fireEvent.click(suggest());
    expect(await screen.findByText(/ambiguous routing/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Override route" })).toBeDisabled();
    expect([...primary().querySelectorAll("option")].map(o => o.value)).toEqual(["", "airline", "healthcare", "fintech", "ecommerce", "telecom"]);
    fireEvent.change(primary(), { target: { value: "telecom" } });
    fireEvent.click(screen.getByRole("button", { name: "Override route" }));
    await waitFor(() => expect(JSON.parse(screen.getByLabelText<HTMLTextAreaElement>("Locked routing receipt").value)).toEqual({ ...decision, primary_domain: "telecom", secondary_domains: [], decision_type: "override" }));
    expect(sentRequest(1).payload).toMatchObject({ primary_domain: "telecom", override: true });
    fireEvent.change(primary(), { target: { value: "healthcare" } });
    expect(screen.queryByLabelText("Locked routing receipt")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Owner issue Problem statement")).not.toBeInTheDocument();
  });
  it("discards a stale suggestion when text changes while the request is in flight", async () => {
    let resolve!: (res: Response) => void;
    const pending = new Promise<Response>(r => { resolve = r; });
    fetchMock.mockReturnValueOnce(pending);
    render(<QaOverviewTab />);
    enter();
    fireEvent.click(suggest());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.change(input(), { target: { value: "Different synthetic requirement" } });
    await act(async () => {
      resolve(response(suggestion));
      await pending;
    });
    expect(screen.queryByRole("button", { name: "Confirm route" })).not.toBeInTheDocument();
    expect(screen.queryByText("booking", { exact: true })).not.toBeInTheDocument();
  });
  it("rejects a failed lock and requires a fresh suggestion after stale input", async () => {
    fetchMock.mockResolvedValueOnce(response(suggestion)).mockResolvedValueOnce(response({ detail: "stale digest" }, 409));
    render(<QaOverviewTab />);
    enter();
    fireEvent.click(suggest());
    fireEvent.click(await screen.findByRole("button", { name: "Confirm route" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/suggest again/i);
    expect(screen.queryByLabelText("Locked routing receipt")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Owner issue Problem statement")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm route" })).not.toBeInTheDocument();
  });
});
