"""Scripted pipeline runner: a fixed task list run by rule-based steps (no language model).

Follows docs/ENGINEERING_PRINCIPLES.md:
- Standard Agent Contract
- Goal Engine (.qa/goals/ & .qa/autonomous/goals/)
- Dependency Task Graph
- Persistent Resumable Execution State (.qa/autonomous/)
- Central Tool Registry with Role-Based Permissions
- Task retries (max 3), failure analysis, template patch check, and regression
- Five-domain test runs and the RAG benchmark (scores are read, never assumed)
- Multi-Signal Quality Gate Integration (PRODUCTION_STRICT)
"""

__version__ = "1.0.0"
