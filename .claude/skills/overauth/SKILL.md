---
name: overauth
description: Run a source-guided authorization audit against an application the user owns or is authorized to test. Use when asked to assess IDOR/BOLA, tenant isolation, object ownership, or function/property authorization.
argument-hint: "<source directory> <authorized test URL>"
---

# Overauth authorization audit

Use the Overauth CLI as the deterministic audit and evidence engine. Keep the user-facing Agent as the main controller: understand scope, ensure the target and test identities are explicit, invoke Overauth, then summarize only what its report supports.

## Before execution

1. Confirm the source directory and the exact application origin are the intended code and an authorized test environment. Use loopback for local development. For a non-loopback host, pass `--allow-host` for that hostname only after the user has authorized it.
2. Check that the repository contains no credentials or private data that should not be sent to the configured model. Use `--exclude` and `--redact` where needed. The tool keeps credentials and object IDs local, but source files are sent to the selected model backend.
3. Ensure a local config has at least two real test accounts and a non-production object owned by one of them. For object read confirmation, configure a unique marker that appears in that object's response. Function-level read confirmation needs a marker under `route_markers` keyed by `METHOD /path`. Without a marker, a successful response remains a manual-review candidate. If setup is absent, run `overauth init-config`, explain which fields the user must fill, and stop before the audit. Never invent credentials or IDs.
4. Record the expected permission and its independent basis in the local fixture for each actor, resource, and action. Use a separate snapshot for each sharing state.
5. Treat the config as secret material. Do not print it, include it in prompts, or save it with reports.

## Run

Use the installed command:

```bash
overauth audit \
  --source-root <application-source> \
  --target-url <authorized-origin> \
  --config <private-test-config.json> \
  --output <report-directory>/overauth-report.json
```

Choose the configured model backend explicitly when needed. `claude_cli` uses the local Claude CLI configuration; `ollama` and `openai_compatible` require a model name and their configured local endpoint or API environment variable.

The CLI itself performs source analysis, dynamically groups work for temporary workers, creates owner-versus-other test plans, executes in-scope requests, and rejects findings that lack executor evidence. Do not replace this flow with a static-only model opinion.

The executor limits requests to source-discovered routes, does not follow redirects, and enforces the configured request budget. Response excerpts are omitted from reports unless `--include-response-excerpts` is explicitly supplied. Existing report files are not overwritten unless `--force` is supplied.

## Mutation policy

Read tests are the default. Do not enable mutations on production or shared user data. A mutation audit requires the user’s test environment and `allow_mutations: true`; the only write request is sent by the lower-privilege identity, between an owner GET baseline and an owner GET read-back. Updates can be cleaned only by restoring configured `original_values`; deleting a newly created probe requires `allow_cleanup_delete: true` and a delete path containing that unique probe. Report any cleanup that was not completed.

## Reporting

Read the generated JSON report and summarize:

- source routes found and how many received dynamic cases;
- confirmed read or write authorization failures, with endpoint and executor evidence;
- candidates, blocked cases, inconclusive cases, and unassigned routes separately;
- cleanup status and configuration gaps.

Only `dynamically_confirmed_count` and corresponding executor receipts represent confirmed issues. A static candidate, HTTP success status, or model claim alone is not a confirmed vulnerability. If no account/object setup is configured, explain that dynamic verification did not run; do not report “zero vulnerabilities.”
