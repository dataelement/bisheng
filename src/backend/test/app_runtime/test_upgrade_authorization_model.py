"""Legacy upgrade commands must never retain an in-place SQL mutation path."""

from unittest.mock import Mock

import pytest

from scripts import upgrade_f048_authorization_model as cli


@pytest.mark.parametrize(
    "args,forwarded",
    [
        ([], []),
        (["plan"], []),
        (["verify"], ["--verify"]),
        (["apply", "--operator-id", "7"], ["--apply", "--operator-id", "7"]),
    ],
)
def test_legacy_commands_use_the_complete_publisher(monkeypatch, args, forwarded):
    execute = Mock(return_value=3)
    monkeypatch.setattr(cli.publisher, "main", execute)
    assert cli.main(args) == 3
    execute.assert_called_once_with(forwarded)


@pytest.mark.parametrize("args", [["rollback"], ["apply", "--allow-live"], ["plan", "--apply"]])
def test_unsafe_legacy_modes_fail_before_any_mutation(monkeypatch, args):
    execute = Mock()
    monkeypatch.setattr(cli.publisher, "main", execute)
    assert cli.main(args) == cli.publisher.EXIT_BLOCKED
    execute.assert_not_called()


def test_legacy_apply_requires_the_same_confirmations_as_publisher():
    with pytest.raises(SystemExit) as exc:
        cli.main(["apply"])
    assert exc.value.code == 2
