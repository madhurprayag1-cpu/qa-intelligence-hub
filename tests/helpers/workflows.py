"""Reading GitHub Actions workflow files as text in tests (import-only)."""

import re


def workflow_jobs(workflow_text: str) -> dict[str, str]:
    """Map each job id to its block of text (jobs are 2-space keys under jobs:)."""
    body = workflow_text.split("\njobs:\n", 1)[1]
    jobs: dict[str, str] = {}
    current = None
    for line in body.splitlines():
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if match:
            current = match.group(1)
            jobs[current] = ""
        elif current is not None:
            jobs[current] += line + "\n"
    return jobs
