# Complyr: Team 3 - Remediation Agent & Human Review Gate

Welcome to **Team 3** of the Complyr Engineering & Product Cohort.

## Team 3 Responsibilities
- **Verifier Agent**: Checks every conclusion against exact source text spans and rejects ungrounded claims (Dual-Rail verification).
- **Remediation Agent (Your Focus)**: Turns abstract regulatory gaps into concrete, actionable operational fixes (policy redlines, Jira tickets, control specs, test cases, vendor questionnaires).
- **Human Review Agent**: Routes high-risk decisions and remediation plans to named human approvers (CRO, CISO, GC, Head of Compliance) before any action is executed.

## Directory Structure
```
complyr/
└── team3_remediation/
    ├── __init__.py           # Package exports
    ├── schemas.py            # Pydantic v2 data contracts (Inputs & Outputs)
    ├── remediation_agent.py  # Core Remediation Engine
    ├── human_review.py       # Governance state machine & audit hash generator
    └── example_run.py        # End-to-end runnable simulation
```

## Running the Simulation
```bash
python team3_remediation/example_run.py
```
