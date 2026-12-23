"""Switches that are on until a role turns them off (F011 upload, F017 create data source)."""

import pytest

from bisheng.role.domain.menu import public_role_menu, stored_role_menu

ADMIN = ["admin", "knowledge"]


def test_role_from_before_the_upgrade_gets_the_switch():
    assert set(public_role_menu(ADMIN)) == {"admin", "knowledge", "create_data_source"}


def test_opt_out_survives_storage_and_is_never_public():
    stored = stored_role_menu(ADMIN)
    assert "create_data_source" not in stored
    assert set(public_role_menu(stored)) == set(ADMIN)
    assert set(public_role_menu(stored_role_menu([*ADMIN, "create_data_source"]))) == {*ADMIN, "create_data_source"}


@pytest.mark.parametrize("menu", [["admin"], ["knowledge"], ["admin", "create_data_source"]])
def test_no_switch_without_its_parent(menu):
    assert "create_data_source" not in public_role_menu(menu)


def test_the_two_switches_do_not_affect_each_other():
    stored = stored_role_menu([*ADMIN, "workstation", "home", "upload_personal_skill"])
    assert "upload_personal_skill" in public_role_menu(stored)
    assert "create_data_source" not in public_role_menu(stored)
