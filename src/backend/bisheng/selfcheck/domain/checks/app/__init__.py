"""APP domain (应用构建与发布) checks; importing the package registers them."""

from bisheng.selfcheck.domain.checks.app import apps, runtime, tools  # noqa: F401
