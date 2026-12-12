# Security Policy

## Scope
The supported code line is the latest commit on `main`. This is a public portfolio project; use synthetic data and do not test against third-party systems or real customer data.

## Reporting a vulnerability
**Do not disclose exploitable vulnerabilities in public issues or pull requests.**

1. Use GitHub's **Report a vulnerability / Private vulnerability reporting** feature from the repository Security tab when it is enabled.
2. If private reporting is not enabled, contact the maintainer privately through the GitHub profile before disclosing technical details.
3. Include the affected commit/version, impact, reproduction steps, prerequisites, and a suggested mitigation. Redact secrets and personal data.

Do not publish a proof of concept that exposes users or systems before coordinated disclosure.

## Response and handling
Reports are triaged by severity, exploitability, affected scope, and available evidence. Acknowledgement and remediation timing depend on severity and maintainer availability; no fixed response SLA is promised.

Never commit API keys, passwords, access tokens, certificates, private keys, production credentials, or unredacted personal/customer data. Rotate any exposed credential immediately. Removing it from the latest commit does not remove copies from Git history, forks, logs, or artifacts.

DAST and CodeQL are automated signals, not a guarantee that the application is vulnerability-free. Triage findings rather than suppressing alerts simply to obtain a green check.
