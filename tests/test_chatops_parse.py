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


def test_parse_natural_language_orgs_window_and_archived() -> None:
    p1 = parse_comment("/activity for OrgAlpha and OrgBeta last 30 days include archived")
    assert p1.triggered is True
    assert p1.org == "OrgAlpha,OrgBeta"
    assert p1.lookback_days == "30"
    assert p1.include_archived is True

    p2 = parse_comment("/dora across OrgOne, OrgTwo past 2 weeks")
    assert p2.org == "OrgOne,OrgTwo"
    assert p2.lookback_days == "14"
    assert p2.include_archived is False

    p3 = parse_comment("/runners last 3 months")
    assert p3.org == ""
    assert p3.lookback_days == "90"

    p4 = parse_comment("/bypass full history for Adithya-Meda")
    assert p4.org == "Adithya-Meda"
    assert p4.lookback_days == "0"

    p5 = parse_comment("/all past year")
    assert p5.lookback_days == "365"


def test_parse_natural_language_repo_scope() -> None:
    p1 = parse_comment("/audit for Adithya-Meda/repo360")
    assert p1.repos == "Adithya-Meda/repo360"
    assert p1.org == "Adithya-Meda"

    p2 = parse_comment("/activity on Adithya-Meda/repo360 and Adithya-Meda/wisebizops last 30 days")
    assert p2.repos == "Adithya-Meda/repo360,Adithya-Meda/wisebizops"
    assert p2.org == "Adithya-Meda"
    assert p2.lookback_days == "30"

    p3 = parse_comment("/dora for repos repo360, wisebizops past 2 weeks")
    assert p3.repos == "repo360,wisebizops"
    assert p3.org == ""
    assert p3.lookback_days == "14"


def test_parse_comment_detects_unsupported_slash_command_without_matching_paths():
    bad = parse_comment("/abypass for MyOrg")
    assert bad.triggered is False
    assert bad.unsupported_command == "abypass"

    path_comment = parse_comment("/usr/bin/python script.py")
    assert path_comment.triggered is False
    assert path_comment.unsupported_command == ""

    plain = parse_comment("Looks good to me!")
    assert plain.triggered is False
    assert plain.unsupported_command == ""


def test_parse_comment_supports_help_without_triggering_scan():
    help_cmd = parse_comment("/help")
    assert help_cmd.triggered is False
    assert help_cmd.mode == "help"
    assert help_cmd.command == "help"
    assert help_cmd.unsupported_command == ""
