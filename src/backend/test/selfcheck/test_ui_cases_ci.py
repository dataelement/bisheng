"""CI entry for the UI smoke cases (F001 design decision 12): the product's own case functions
run against a test deployment. Skipped unless ``SELFCHECK_UI_BASE_URL`` is set.

Environment:
- ``SELFCHECK_UI_BASE_URL``: the address a user opens, e.g. ``http://192.0.2.10:3001``.
- ``SELFCHECK_UI_USER`` / ``SELFCHECK_UI_PASSWORD``: an ordinary user (plays ``selfcheck_bot``).
- ``SELFCHECK_UI_ADMIN`` / ``SELFCHECK_UI_ADMIN_PASSWORD``: a super administrator.
- ``SELFCHECK_UI_ARTIFACTS``: optional folder for failure screenshots.

The deployment must have the login captcha off. Steps that read or prepare platform data
directly (``ui.call``) exist only inside the product, so those cases are skipped here, and
the cleanups the cases register cannot run: their data keeps the ``selfcheck_ci`` prefix.
"""

import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from bisheng.selfcheck.domain import registry
from bisheng.selfcheck.ui_checks import CASES
from bisheng.selfcheck.ui_checks import ctx as ui

BASE_URL = os.environ.get("SELFCHECK_UI_BASE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not BASE_URL, reason="SELFCHECK_UI_BASE_URL is not set")

registry.load_all()


@pytest.fixture(scope="module")
def logins():
    user = ui.ci_login(BASE_URL, os.environ["SELFCHECK_UI_USER"], os.environ["SELFCHECK_UI_PASSWORD"])
    admin = ui.ci_login(BASE_URL, os.environ["SELFCHECK_UI_ADMIN"], os.environ["SELFCHECK_UI_ADMIN_PASSWORD"])
    return user, admin


@pytest.mark.parametrize("item_id", sorted(CASES))
def test_ui_case(item_id, logins):
    user, admin = logins
    leftovers = []
    env = ui.BrowserEnv(
        base_url=BASE_URL,
        prefix=f"selfcheck_ci{datetime.now():%Y%m%d%H%M%S}",
        bot_cookies=user,
        deadline=time.monotonic() + registry.get_check(item_id).timeout,
        admin_cookies=lambda: admin,
        register_cleanup=lambda kind, ref, fn: leftovers.append(f"{kind}:{ref}"),
    )
    result = ui.run_in_browser(CASES[item_id], env)
    if result.screenshot and os.environ.get("SELFCHECK_UI_ARTIFACTS"):
        folder = Path(os.environ["SELFCHECK_UI_ARTIFACTS"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{item_id}.png").write_bytes(result.screenshot)
    if leftovers:
        print(f"{item_id} left data that only the product cleanup removes: {leftovers}")
    if result.status == "skip":
        pytest.skip(result.reason)
    assert result.status == "pass", f"{CASES[item_id].e2e} failed at step {result.failed_step}: {result.reason}"
