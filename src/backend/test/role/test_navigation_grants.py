from bisheng.approval.domain.services.user_menu_access_service import UserMenuAccessService
from bisheng.role.domain.menu import UPLOAD, public_role_menu, stored_role_menu


def test_independent_grants_never_grant_upload_or_home():
    for key in ("capabilities", "square"):
        assert set(UserMenuAccessService.expand_menu_keys_with_dependencies([key])) == {key, "workstation"}


def test_home_does_not_implicitly_upload_and_parent_reenable_requires_consent():
    assert UPLOAD not in public_role_menu(["home", "workstation"])
    assert UPLOAD not in public_role_menu(stored_role_menu(["workstation", "capabilities"]))
    assert UPLOAD in public_role_menu(stored_role_menu(["workstation", "capabilities", UPLOAD]))
    assert UPLOAD not in public_role_menu(stored_role_menu(["home", "workstation", UPLOAD]))
