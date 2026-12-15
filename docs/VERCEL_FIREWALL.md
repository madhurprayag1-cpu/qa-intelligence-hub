# Vercel Firewall (WAF) rules: current state and proposal

Docs only. Nothing here has been applied; the owner applies it in the Vercel
dashboard (Project > Firewall) or with the Vercel CLI.

## Current state

| Rule | Type | Settings |
| --- | --- | --- |
| `qa-hub-api-rate-limit` (active) | custom rule, `rate_limit` | `fixed_window`, key `ip`, **100 requests / 60 s**, path regex below |
| OWASP Core Ruleset (CRS) | managed ruleset | groups `gen`, `rce`, `sqli`, `xss` in **log** mode |

General rule path regex (all API routes):

```
^/(health|auth|airlines|airports|flights|search|bookings|orders|ancillaries|payments|ai|defects|quality-gate|qa|healthcare|fintech|ecommerce|telecom|docs|redoc|openapi\.json|api)(/|$)
```

## Proposed new rules

### (a) `qa-hub-ai-rate-limit`: `/ai/*`, 20 requests / 60 s per IP

`/ai/*` routes call the LLM provider, which costs quota, so they get a
stricter limit than the general API rule.

```json
{
  "name": "qa-hub-ai-rate-limit",
  "description": "Stricter limit for /ai/* (each call uses LLM quota): 20 requests per 60 s per IP.",
  "active": true,
  "conditionGroup": [
    {
      "conditions": [
        { "type": "path", "op": "re", "value": "^/ai(/|$)" }
      ]
    }
  ],
  "action": {
    "mitigate": {
      "action": "rate_limit",
      "rateLimit": {
        "algo": "fixed_window",
        "window": 60,
        "limit": 20,
        "keys": ["ip"],
        "action": "rate_limit"
      },
      "actionDuration": null
    }
  }
}
```

### (b) `qa-hub-qa-post-rate-limit`: `POST /qa/*`, 30 requests / 60 s per IP

`POST /qa/*` starts QA runs and other heavy work; reads (`GET`) stay under the
general rule.

```json
{
  "name": "qa-hub-qa-post-rate-limit",
  "description": "POST /qa/* (runs, heavy work): 30 requests per 60 s per IP. GET stays on the general rule.",
  "active": true,
  "conditionGroup": [
    {
      "conditions": [
        { "type": "path", "op": "re", "value": "^/qa(/|$)" },
        { "type": "method", "op": "eq", "value": "POST" }
      ]
    }
  ],
  "action": {
    "mitigate": {
      "action": "rate_limit",
      "rateLimit": {
        "algo": "fixed_window",
        "window": 60,
        "limit": 30,
        "keys": ["ip"],
        "action": "rate_limit"
      },
      "actionDuration": null
    }
  }
}
```

`rateLimit.action: "rate_limit"` answers over-limit requests with HTTP 429.
Conditions inside one group are ANDed (path AND method in rule b).

## Order matters

Custom rules run top to bottom. Both new rules must sit **above**
`qa-hub-api-rate-limit`; otherwise the general 100/60 s rule handles `/ai` and
`/qa` first and the stricter limits never apply. Target order:

1. `qa-hub-ai-rate-limit`
2. `qa-hub-qa-post-rate-limit`
3. `qa-hub-api-rate-limit`

## How to apply (owner)

Safest path: start each new rule with `"action": "log"` inside `rateLimit`
(counts, blocks nothing), check the traffic for a day, then switch it to
`"rate_limit"`.

Dashboard: Project > Firewall > Configure > New Rule, enter the same fields,
save, drag the rule above `qa-hub-api-rate-limit`, then **Review Changes >
Publish**.

CLI (staged as a draft until you publish):

```bash
vercel firewall rules add --data '<rule (a) JSON>'
vercel firewall rules add --data '<rule (b) JSON>'
vercel firewall rules move "qa-hub-qa-post-rate-limit" --first --confirm-name <rule-b-id>
vercel firewall rules move "qa-hub-ai-rate-limit" --first --confirm-name <rule-a-id>
vercel firewall diff        # check the draft: order and conditions
vercel firewall publish     # makes it live
```

Rule IDs (`rule_...`) are shown by `vercel firewall rules list --json`.

Notes:

- Counters are per Vercel region, so a client hitting several regions can
  exceed the limit a little. Fine for this project.
- Vercel does not bill for requests the firewall rate-limits or blocks.

## Rollback

Deactivate the rule; nothing else changes.

- Dashboard: Firewall > the rule > toggle **off** > Publish.
- CLI: `vercel firewall rules disable "qa-hub-ai-rate-limit"` (or the other
  rule name), then `vercel firewall publish`.

Do not use a persistent `actionDuration` here: a persistent action keeps
blocking a client for its duration even after the rule is turned off.

## OWASP CRS: log -> deny later

Keep `gen`, `rce`, `sqli`, `xss` in **log** mode for now. Switch a group to
**deny** only after checking Firewall > Traffic logs for at least a week and
confirming no real requests match (for example QA payloads, code snippets or
prompts sent to `/ai` and `/qa` can look like SQLi/XSS). Switch one group at a
time, `sqli` and `rce` first, and keep the dashboard open for the first day so
you can set it back to **log** quickly.
