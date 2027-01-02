export const REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
const RUN = (id: number) => `${REPO}/actions/runs/${id}`;
export const SHA_PATTERN = /^[0-9a-f]{40}$/;

/** Released by the requirement walked through below (merge commit of PR 431). */
export const WALKTHROUGH_SHA = "1aae796745ea44dae65c008f9836614b863ab41d";

export interface FlowStep {
  id: string;
  title: string;
  how: "Automatic" | "Started by hand" | "Human";
  text: string;
  links: { label: string; href: string }[];
}

export const FLOW_STEPS: FlowStep[] = [
  {
    id: "requirement",
    title: "1. A requirement is written",
    how: "Human",
    text: "Issue 426: warn when the QA Value numbers are more than 7 days old. It has a problem statement, the wanted behaviour, 5 acceptance criteria written as Given/When/Then and a risk note (low risk, frontend only).",
    links: [{ label: "Issue 426", href: `${REPO}/issues/426` }],
  },
  {
    id: "dry-run",
    title: "2. The requirement is checked (dry run)",
    how: "Started by hand",
    text: "The requirement-delivery workflow read the issue and planned the change without writing any code. It succeeded and stopped there: a plan, no publish.",
    links: [{ label: "Dry run 53297196321", href: RUN(53297196321) }],
  },
  {
    id: "change",
    title: "3. The change is written and tested",
    how: "Started by hand",
    text: "An AI agent wrote the change as an ordinary pull request (PR 431: the warning, four new tests and a pinned clock in one screenshot test). The fully automatic requirement-to-code step is not switched on yet, so a person started this one.",
    links: [{ label: "PR 431", href: `${REPO}/pull/431` }],
  },
  {
    id: "merge",
    title: "4. The change is merged after the checks pass",
    how: "Human",
    text: "On the last commit of the PR, 22 checks passed and 5 were skipped; none failed. The owner approved the merge. Merge commit 1aae796, 2 January 2027.",
    links: [{ label: "Commit 1aae796", href: `${REPO}/commit/${WALKTHROUGH_SHA}` }],
  },
  {
    id: "rehearsal",
    title: "5. A staging rehearsal, including a rollback test",
    how: "Started by hand",
    text: "Before going live, the same commit was rehearsed on staging, including a rollback test. It succeeded.",
    links: [{ label: "Release Rehearsal 53326560432", href: RUN(53326560432) }],
  },
  {
    id: "release",
    title: "6. The release run: stopped once, then passed",
    how: "Automatic",
    text: "The release started by itself when the merge landed. Attempt 1 stopped before any change, because the deploy token was missing in the release environment (a safe stop). After the owner added the token, attempt 2 passed every gate: green CI on the exact commit, the database check, promotion and the live smoke test.",
    links: [{ label: "Release run 53324931120", href: RUN(53324931120) }],
  },
];

