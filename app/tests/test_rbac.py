"""The RBAC permission table: which role may do which action."""

from app.auth.rbac import is_permitted


def test_sales_can_search_customer():
    assert is_permitted("sales_user", "search_customer") is True


def test_sales_can_read_customer_profile():
    assert is_permitted("sales_user", "read_customer_profile") is True


def test_sales_can_read_issues():
    assert is_permitted("sales_user", "read_issues") is True


def test_sales_cannot_update_issue():
    assert is_permitted("sales_user", "update_issue") is False


def test_sales_cannot_create_next_action():
    assert is_permitted("sales_user", "create_next_action") is False


def test_support_can_update_issue():
    assert is_permitted("support_user", "update_issue") is True


def test_support_can_read_customer_context_only():
    assert is_permitted("support_user", "read_customer_context") is True
    assert is_permitted("support_user", "read_customer_profile") is False


def test_support_cannot_create_next_action():
    assert is_permitted("support_user", "create_next_action") is False


def test_admin_can_create_next_action():
    assert is_permitted("admin", "create_next_action") is True


def test_admin_can_update_customer():
    assert is_permitted("admin", "update_customer") is True


def test_admin_can_update_next_action():
    assert is_permitted("admin", "update_next_action") is True


def test_admin_can_read_all_issues():
    assert is_permitted("admin", "read_all_issues") is True


def test_sales_cannot_read_all_issues():
    assert is_permitted("sales_user", "read_all_issues") is False


def test_unknown_role_denied():
    assert is_permitted("unknown_role", "search_customer") is False


def test_unknown_action_denied():
    assert is_permitted("admin", "delete_everything") is False
