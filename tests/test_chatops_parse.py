"""Unit tests for Repo360 ChatOps slash-command parsing."""

from repo360.chatops.parse_command import parse_comment


def test_parse_finops_command() -> None:
    parsed = parse_comment("/finops")
    assert parsed.triggered is True
    assert parsed.mode == "audit"
    assert parsed.command == "finops"
    assert parsed.flags["collect_finops"] == "true"
    assert parsed.flags["collect_dora"] == "false"


def test_parse_all_with_org_flag() -> None:
    parsed = parse_comment("/all --org OrgAlpha,OrgBeta\nPlease run full audit.")
    assert parsed.triggered is True
    assert parsed.mode == "audit"
    assert parsed.command == "all"
    assert parsed.org == "OrgAlpha,OrgBeta"
    assert all(val == "true" for val in parsed.flags.values())


def test_parse_go_command() -> None:
    parsed = parse_comment("/go add codeowners for repo360-chatops")
    assert parsed.triggered is True
    assert parsed.mode == "go"
    assert parsed.command == "go"
    assert parsed.comment_rest == "add codeowners for repo360-chatops"
    assert all(val == "false" for val in parsed.flags.values())


def test_parse_go_with_owners_and_paths() -> None:
    parsed = parse_comment("/go add codeowners for repo360-chatops: * @Adithya-Meda, /scripts/ @alice")
    assert parsed.triggered is True
    assert parsed.mode == "go"
    assert "* @Adithya-Meda, /scripts/ @alice" in parsed.comment_rest


def test_reject_non_command_or_injection() -> None:
    assert parse_comment("Can we run /finops later?").triggered is False
    parsed = parse_comment("/dora --org $(rm -rf /)")
    assert parsed.triggered is True
    assert parsed.org == ""


def test_parse_admin_command() -> None:
    parsed = parse_comment("/admin retention --repo Adithya-Meda/repo360-chatops --days 14 --dry-run")
    assert parsed.triggered is True
    assert parsed.mode == "admin"
    assert parsed.command == "admin"
    assert "retention --repo Adithya-Meda/repo360-chatops --days 14 --dry-run" == parsed.comment_rest
    assert all(val == "false" for val in parsed.flags.values())
