# Jev plan

Use Jev only for typed, bounded routing where deterministic rules cannot decide: regulatory evidence-vs-review triage, uncertain-applicability reviewer assignment, and remediation review tier. Never use Jev to verify citations, authorize remediation, alter tenant scope, or mark closure.

Every decision must validate the offered choice and confidence threshold, record model/probabilities/usage/state hash, and fall back conservatively to human review. Configure a pinned `JEV_MODEL` and an approved `JEV_API_URL`; send only minimized, non-PII routing metadata.
