"""Knowledge base and file processing checks (KB-001 to KB-026, F001 T017).

Smoke checks act as ``selfcheck_bot`` through the service layer and only create data named
``selfcheck_<run_no>_*``. KB-009 creates one knowledge space that the later space checks
share; KB-019 creates one QA knowledge base. Every object registers its own cleanup.
"""

from bisheng.selfcheck.domain.checks.kb import dataset_mark, probes, qa, space  # noqa: F401
