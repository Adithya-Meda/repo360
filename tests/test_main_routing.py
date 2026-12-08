"""Tests for main CLI subcommand routing."""

import sys
from unittest.mock import MagicMock, patch
import pytest
from repo360.main import _print_root_help, main


def test_print_root_help(capsys):
    ret = _print_root_help()
    assert ret == 0
    captured = capsys.readouterr()
    assert "audit" in captured.out
    assert "setup" in captured.out
    assert "activity" in captured.out
    assert "runners" in captured.out
    assert "upgrade" in captured.out


def test_main_bare_invocation(capsys):
    with patch.object(sys, "argv", ["repo360"]):
        ret = main()
        assert ret == 0
        captured = capsys.readouterr()
        assert "repo360 <command>" in captured.out


def test_main_help_flag(capsys):
    with patch.object(sys, "argv", ["repo360", "--help"]):
        ret = main()
        assert ret == 0
        captured = capsys.readouterr()
        assert "repo360 <command>" in captured.out


def test_main_route_activity():
    with patch.object(sys, "argv", ["repo360", "activity", "--help"]):
        with patch("repo360.activity.cli.run_activity_cli", return_value=0) as mock_act:
            ret = main()
            assert ret == 0
            assert mock_act.called


def test_main_route_runners():
    with patch.object(sys, "argv", ["repo360", "runners", "--help"]):
        with patch("repo360.runners.cli.run_runners_cli", return_value=0) as mock_run:
            ret = main()
            assert ret == 0
            assert mock_run.called


def test_main_route_finops():
    with patch.object(sys, "argv", ["repo360", "finops", "--help"]):
        with patch("repo360.finops.cli.run_finops_cli", return_value=0) as mock_fin:
            ret = main()
            assert ret == 0
            assert mock_fin.called


def test_main_route_dora():
    with patch.object(sys, "argv", ["repo360", "dora", "--help"]):
        with patch("repo360.dora.cli.run_dora_cli", return_value=0) as mock_dor:
            ret = main()
            assert ret == 0
            assert mock_dor.called


def test_main_route_bypass():
    with patch.object(sys, "argv", ["repo360", "bypass", "--help"]):
        with patch("repo360.bypass.cli.run_bypass_cli", return_value=0) as mock_byp:
            ret = main()
            assert ret == 0
            assert mock_byp.called


def test_main_route_upgrade():
    with patch.object(sys, "argv", ["repo360", "upgrade"]):
        with patch("repo360.upgrade.run_upgrade_cli", return_value=0) as mock_up:
            ret = main()
            assert ret == 0
            assert mock_up.called

    with patch.object(sys, "argv", ["repo360", "update"]):
        ret = main()
        assert ret == 1


def test_main_route_health(capsys):
    with patch.object(sys, "argv", ["repo360", "health"]):
        with patch("repo360.credentials.resolve_runtime_credentials", return_value={"app_id": 12345, "private_key": "dummy", "api_base_url": "https://api.github.com"}):
            with patch("repo360.auth.github_app_auth.GitHubAppAuth._load_private_key", return_value="mock-pem"):
                with patch("repo360.auth.github_app_auth.GitHubAppAuth.discover_installations", return_value=[{"id": 1}]):
                    with patch("repo360.ai.init_ai_engine") as mock_ai:
                        mock_ai.return_value.is_available.return_value = True
                        ret = main()
                        assert ret == 0
                        captured = capsys.readouterr()
                        assert '"status": "HEALTHY"' in captured.out


def test_main_unknown_command(capsys):
    with patch.object(sys, "argv", ["repo360", "nonexistent"]):
        ret = main()
        assert ret == 1
        captured = capsys.readouterr()
        assert "Unknown command" in captured.out


def test_run_audit_concurrent_execution():
    """Verify that run_audit executes across multiple repositories concurrently and prefetches trees."""
    from repo360.main import run_audit
    from repo360.validator import RepoTarget

    mock_inspector = MagicMock()
    mock_inspector.detect_tech_stack.return_value = {"languages": ["Python"]}
    mock_inspector.prefetch_repo_tree.return_value = {"README.md"}

    targets = [
        RepoTarget(org_name="fintech-core", repo_name="repo-1", target_personas={"all"}),
        RepoTarget(org_name="fintech-core", repo_name="repo-2", target_personas={"all"}),
        RepoTarget(org_name="fintech-core", repo_name="repo-3", target_personas={"all"}),
    ]

    config = {
        "enabled_checks": {"codeowners_validation": True},
        "policy_thresholds": {},
    }

    results = run_audit(
        inspector=mock_inspector,
        targets=targets,
        advisory_config=config,
        ai_engine=None,
        max_workers=3,
    )

    assert mock_inspector.prefetch_repo_tree.call_count == 3
    assert len(results) >= 3


def test_run_audit_keyboard_interrupt_stops_immediately():
    """Verify that KeyboardInterrupt during run_audit cancels executor and raises cleanly."""
    from repo360.main import run_audit
    from repo360.validator import RepoTarget

    mock_inspector = MagicMock()
    mock_inspector.prefetch_repo_tree.side_effect = KeyboardInterrupt()

    targets = [
        RepoTarget(org_name="fintech-core", repo_name="repo-1", target_personas={"all"}),
    ]

    with pytest.raises(KeyboardInterrupt):
        run_audit(
            inspector=mock_inspector,
            targets=targets,
            advisory_config={"enabled_checks": {}, "policy_thresholds": {}},
            ai_engine=None,
            max_workers=2,
        )


def test_log_repo_banner_advances_smoothly():
    """Verify that _log_repo_banner dynamically advances bar indicator and percentage without freezing."""
    import re
    from repo360.main import _log_repo_banner, logger
    from repo360.validator import RepoTarget

    ansi_re = re.compile(r"\x1b\[[0-9;]*m")
    logged_messages = []
    with patch.object(logger, "info", side_effect=lambda msg, *args: logged_messages.append(msg % args if args else msg)):
        t = RepoTarget(org_name="org", repo_name="repo", target_personas={"all"})

        _log_repo_banner(1, 700, t)
        first_banner = ansi_re.sub("", logged_messages[1])
        assert "0.1%" in first_banner
        assert "[.-------------------]" in first_banner

        logged_messages.clear()
        _log_repo_banner(35, 700, t)
        mid_banner = ansi_re.sub("", logged_messages[1])
        assert "5.0%" in mid_banner
        assert "[=.------------------]" in mid_banner

        logged_messages.clear()
        _log_repo_banner(700, 700, t)
        final_banner = ansi_re.sub("", logged_messages[1])
        assert "100.0%" in final_banner
        assert "[====================]" in final_banner


def test_repo_inspector_seed_repo_metadata():
    """Verify that seed_repo_metadata eliminates network round trips for repository metadata."""
    from repo360.collector.repo_inspector import RepoInspector

    mock_client = MagicMock()
    inspector = RepoInspector(client=mock_client)

    dummy_meta = {"name": "cached-repo", "language": "Go", "default_branch": "main"}
    inspector.seed_repo_metadata("my-org", "cached-repo", dummy_meta)

    res = inspector.get_repo_metadata("my-org", "cached-repo")
    assert res == dummy_meta
    assert mock_client.get.call_count == 0


def test_run_audit_parallel_ai_enrichment_decoupled():
    """Verify that AI recommendations are dispatched and synthesized asynchronously without blocking repo audits."""
    from repo360.main import run_audit
    from repo360.validator import RepoTarget

    mock_inspector = MagicMock()
    mock_inspector.detect_tech_stack.return_value = {"languages": ["Python"]}
    mock_inspector.prefetch_repo_tree.return_value = {"README.md"}

    mock_ai = MagicMock()
    mock_ai.is_available.return_value = True
    mock_ai.is_circuit_active.return_value = False
    mock_ai.is_eligible_for_remediation.return_value = True

    def fake_enrich(result, tech_stack):
        result.remediation_snippet_after = "```yaml\n# Auto Enriched In Background\n```"
        result.extra_details["ai_enriched"] = True

    mock_ai.enrich_remediation.side_effect = fake_enrich

    targets = [
        RepoTarget(org_name="org1", repo_name="repo-a", target_personas={"all"}),
        RepoTarget(org_name="org1", repo_name="repo-b", target_personas={"all"}),
    ]

    config = {
        "enabled_checks": {"codeowners_validation": True},
        "policy_thresholds": {},
    }

    results = run_audit(
        inspector=mock_inspector,
        targets=targets,
        advisory_config=config,
        ai_engine=mock_ai,
        max_workers=2,
    )

    assert len(results) >= 2
    assert mock_ai.enrich_remediation.call_count >= 1
    repo_results = [r for r in results if r.repo_name in ("repo-a", "repo-b") and r.check_id == "codeowners_validation"]
    assert len(repo_results) == 2
    for r in repo_results:
        assert r.extra_details.get("ai_enriched") is True
        assert "# Auto Enriched In Background" in r.remediation_snippet_after



def test_main_route_version_and_reject_aliases(monkeypatch, capsys) -> None:
    """Verify only canonical commands are accepted and extra aliases/flags are rejected."""
    from unittest.mock import MagicMock
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "version"])
    mock_version = MagicMock(return_value=0)
    monkeypatch.setattr("repo360.upgrade.run_version_cli", mock_version)
    assert main_mod.main() == 0
    assert mock_version.called

    removed_cmds = (
        "--version",
        "-V",
        "-v",
        "install-app",
        "users",
        "user-activity",
        "metrics",
        "runner-metrics",
        "storage",
        "artifacts",
        "flow",
        "dora-metrics",
        "bypasses",
        "push-protection",
        "update",
        "remove",
        "healthcheck",
        "status",
    )
    for alias in removed_cmds:
        monkeypatch.setattr(sys, "argv", ["repo360", alias])
        assert main_mod.main() == 1
        assert f"Unknown command '{alias}'" in capsys.readouterr().out


def test_main_route_health_help(monkeypatch) -> None:
    """Verify 'repo360 health --help' displays help and exits cleanly."""
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "health", "--help"])
    with pytest.raises(SystemExit) as exc:
        main_mod.main()
    assert exc.value.code == 0


def test_main_route_health_includes_commit_metadata(monkeypatch, capsys) -> None:
    """Verify 'repo360 health' output includes installed version and commit metadata."""
    import json
    from unittest.mock import MagicMock
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "health"])
    monkeypatch.setattr("repo360.credentials.resolve_runtime_credentials", lambda: {"app_id": "123", "private_key": "pem"})
    monkeypatch.setattr("repo360.auth.github_app_auth.GitHubAppAuth", lambda **kw: MagicMock(discover_installations=lambda: [{"id": 1}]))
    monkeypatch.setattr("repo360.ai.init_ai_engine", lambda: MagicMock(is_available=lambda: True))
    monkeypatch.setattr("repo360.upgrade.get_installation_details", lambda: {
        "version": "1.0.0",
        "commit_short": "cdfeb814",
        "commit_source": "direct_url.json",
    })

    rc = main_mod.main()
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "HEALTHY"
    assert payload["version"] == "1.0.0"
    assert payload["installed_commit"] == "cdfeb814"
    assert "commit_source" not in payload


def test_main_route_uninstall_only(monkeypatch) -> None:
    """Verify 'uninstall' routes cleanly to run_uninstall_cli while 'remove' is rejected."""
    from unittest.mock import MagicMock
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "uninstall", "--dry-run"])
    mock_uninstall = MagicMock(return_value=0)
    monkeypatch.setattr("repo360.uninstall.run_uninstall_cli", mock_uninstall)
    assert main_mod.main() == 0
    assert mock_uninstall.called

    monkeypatch.setattr(sys, "argv", ["repo360", "remove"])
    assert main_mod.main() == 1


@pytest.mark.parametrize(
    "module_path,fn_name",
    [
        ("repo360.activity.cli", "run_activity_cli"),
        ("repo360.runners.cli", "run_runners_cli"),
        ("repo360.finops.cli", "run_finops_cli"),
        ("repo360.dora.cli", "run_dora_cli"),
        ("repo360.bypass.cli", "run_bypass_cli"),
    ],
)
@pytest.mark.parametrize(
    "cli_args,expected_enable_ai",
    [
        ([], False),
        (["--require-ai", "no"], False),
        (["--require-ai", "NO"], False),
        (["--require-ai", "yes"], True),
        (["--require-ai", "YES"], True),
        (["--require-ai"], True),
    ],
)
def test_subcommand_clis_support_require_ai_yes_no_default_no(
    monkeypatch,
    module_path: str,
    fn_name: str,
    cli_args: list[str],
    expected_enable_ai: bool,
) -> None:
    """Verify every analytics subcommand defaults --require-ai to 'no' and accepts 'yes'/'no'."""
    import importlib

    cli_mod = importlib.import_module(module_path)
    runner = getattr(cli_mod, fn_name)
    captured = {}

    def _fake_init_ai_engine(**kwargs):
        captured.update(kwargs)
        return MagicMock(enabled=kwargs.get("enable_ai", False), is_available=lambda: False)

    monkeypatch.setattr(
        cli_mod,
        "resolve_runtime_credentials",
        lambda: {"app_id": "123", "private_key": "pem", "llm_api_key": "sk-test", "llm_enabled": True},
    )
    monkeypatch.setattr(
        cli_mod,
        "GitHubAppAuth",
        lambda **kw: MagicMock(api_base_url="https://api.github.com"),
    )
    monkeypatch.setattr(cli_mod, "ResilientGitHubClient", lambda **kw: MagicMock())
    monkeypatch.setattr(cli_mod, "discover_app_organizations", lambda **kw: [])
    monkeypatch.setattr("repo360.ai.init_ai_engine", _fake_init_ai_engine)

    rc = runner(cli_args)
    assert rc == 1
    assert captured["enable_ai"] is expected_enable_ai


@pytest.mark.parametrize(
    "cli_args,expected_enable_ai",
    [
        (["repo360", "audit", "--mock-mode"], False),
        (["repo360", "audit", "--mock-mode", "--require-ai", "no"], False),
        (["repo360", "audit", "--mock-mode", "--require-ai", "yes"], True),
        (["repo360", "audit", "--mock-mode", "--require-ai"], True),
    ],
)
def test_audit_cli_supports_require_ai_yes_no_default_no(
    monkeypatch,
    tmp_path,
    cli_args: list[str],
    expected_enable_ai: bool,
) -> None:
    """Verify 'repo360 audit' defaults --require-ai to 'no' and honors 'yes'/'no'."""
    from repo360 import main as main_mod

    captured = {}

    def _fake_init_ai_engine(**kwargs):
        captured.update(kwargs)
        return MagicMock(
            enabled=kwargs.get("enable_ai", False),
            disabled_by_cli=not kwargs.get("enable_ai", False),
            is_available=lambda: False,
            model_name="gemini-3.5-flash",
        )

    monkeypatch.setattr(sys, "argv", [*cli_args, "--output-dir", str(tmp_path)])
    monkeypatch.setattr(
        "repo360.credentials.resolve_runtime_credentials",
        lambda: {
            "app_id": "",
            "installation_id": "",
            "private_key": "",
            "api_base_url": "https://api.github.com",
            "llm_provider": "gemini",
            "llm_model": "gemini-3.5-flash",
            "llm_api_key": "sk-test",
            "llm_enabled": True,
        },
    )
    monkeypatch.setattr("repo360.ai.init_ai_engine", _fake_init_ai_engine)

    rc = main_mod.main()
    assert rc == 0
    assert captured["enable_ai"] is expected_enable_ai
    assert captured["verify"] is False


def test_audit_cli_rejects_invalid_require_ai_value(monkeypatch) -> None:
    """Verify 'repo360 audit --require-ai invalid' fails fast with parser exit code 2."""
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "audit", "--require-ai", "invalid"])
    with pytest.raises(SystemExit) as exc:
        main_mod.main()
    assert exc.value.code == 2


def test_action_yml_defines_chatops_inputs_and_subcommands() -> None:
    """Verify ChatOps action.yml exposes core inputs and passes --require-ai no to all subcommands."""
    from pathlib import Path

    action_text = Path(__file__).resolve().parent.parent.joinpath("action.yml").read_text(encoding="utf-8")
    for key in ("app_id:", "private_key:", "github_token:", "copilot_model:"):
        assert key in action_text
    assert "--require-ai no" in action_text
    for subcmd in ("audit", "activity", "runners", "finops", "dora", "bypass"):
        assert f"repo360 {subcmd}" in action_text


def test_action_yml_wires_all_chatops_modules() -> None:
    """Verify ChatOps action.yml invokes all four ChatOps modules."""
    from pathlib import Path

    action_text = Path(__file__).resolve().parent.parent.joinpath("action.yml").read_text(encoding="utf-8")
    for mod in (
        "repo360.chatops.parse_command",
        "repo360.chatops.summarize_with_copilot",
        "repo360.chatops.go_remediate",
        "repo360.chatops.admin_actions",
    ):
        assert mod in action_text


@pytest.mark.parametrize(
    "subcmd,has_lookback",
    [
        ("audit", False),
        ("activity", True),
        ("runners", True),
        ("finops", False),
        ("dora", True),
        ("bypass", True),
    ],
)
def test_all_scan_commands_share_consistent_flags_and_reject_max_workers(
    monkeypatch, capsys, subcmd: str, has_lookback: bool
) -> None:
    """Verify all scan commands expose unified --workers wording and reject legacy --max-workers."""
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", subcmd, "--help"])
    with pytest.raises(SystemExit) as exc_help:
        main_mod.main()
    assert exc_help.value.code == 0
    help_text = capsys.readouterr().out
    for shared_flag in ("--org", "--output-dir", "--include-archived", "--workers", "--external-ai"):
        assert shared_flag in help_text
    assert "--max-workers" not in help_text
    assert "--repos" not in help_text
    assert "--repos-file" not in help_text
    if has_lookback:
        assert "--lookback-days" in help_text
    assert "(0=auto, 1-32" in help_text

    monkeypatch.setattr(sys, "argv", ["repo360", subcmd, "--max-workers", "4"])
    with pytest.raises(SystemExit) as exc_old:
        main_mod.main()
    assert exc_old.value.code == 2

    monkeypatch.setattr(sys, "argv", ["repo360", subcmd, "--workers", "-1"])
    with pytest.raises(SystemExit) as exc_neg:
        main_mod.main()
    assert exc_neg.value.code == 2

    monkeypatch.setattr(sys, "argv", ["repo360", subcmd, "--workers", "33"])
    with pytest.raises(SystemExit) as exc_over:
        main_mod.main()
    assert exc_over.value.code == 2


def test_subcommand_clis_pass_workers_flag_to_config(monkeypatch, tmp_path) -> None:
    """Verify '--workers 4' cleanly populates worker configuration across scan CLIs."""
    import importlib

    cases = [
        ("repo360.activity.cli", "run_activity_cli", []),
        ("repo360.runners.cli", "run_runners_cli", []),
        ("repo360.finops.cli", "run_finops_cli", []),
        ("repo360.dora.cli", "run_dora_cli", []),
        ("repo360.bypass.cli", "run_bypass_cli", []),
    ]
    for module_path, fn_name, extra in cases:
        cli_mod = importlib.import_module(module_path)
        runner = getattr(cli_mod, fn_name)
        monkeypatch.setattr(
            cli_mod,
            "resolve_runtime_credentials",
            lambda: {"app_id": "123", "private_key": "pem"},
        )
        monkeypatch.setattr(
            cli_mod,
            "GitHubAppAuth",
            lambda **kw: MagicMock(api_base_url="https://api.github.com"),
        )
        monkeypatch.setattr(cli_mod, "ResilientGitHubClient", lambda **kw: MagicMock())
        monkeypatch.setattr(cli_mod, "discover_app_organizations", lambda **kw: [])
        monkeypatch.setattr("repo360.ai.init_ai_engine", lambda **kw: MagicMock(enabled=False, is_available=lambda: False))
        rc = runner([*extra, "--workers", "4", "--output-dir", str(tmp_path)])
        assert rc == 1

    for module_path, fn_name, _ in cases:
        if "finops" in module_path:
            continue
        cli_mod = importlib.import_module(module_path)
        for bad_days in ("-1", "-5", "not_an_int"):
            with pytest.raises(SystemExit) as exc_lb:
                getattr(cli_mod, fn_name)(["--lookback-days", bad_days])
            assert exc_lb.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["runners", "--max-runs", "-1"],
        ["runners", "--max-runs", "1001"],
        ["activity", "--active-min-days", "366"],
        ["activity", "--moderate-min-days", "0"],
        ["activity", "--active-min-days", "5", "--moderate-min-days", "10"],
        ["setup", "--app-name", "a" * 35],
    ],
)
def test_bounded_cli_flag_limits_and_cross_field_validation(
    monkeypatch, argv: list[str]
) -> None:
    """Verify out-of-range flag values and inconsistent thresholds exit cleanly with code 2."""
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", *argv])
    with pytest.raises(SystemExit) as exc:
        main_mod.main()
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "subcmd,target_attr",
    [
        ("audit", "repo360.main._run_cli"),
        ("setup", "repo360.setup_app.main"),
        ("version", "repo360.upgrade.run_version_cli"),
        ("upgrade", "repo360.upgrade.run_upgrade_cli"),
        ("uninstall", "repo360.uninstall.run_uninstall_cli"),
        ("health", "repo360.main._run_health_cli"),
        ("activity", "repo360.activity.cli.run_activity_cli"),
        ("runners", "repo360.runners.cli.run_runners_cli"),
        ("finops", "repo360.finops.cli.run_finops_cli"),
        ("dora", "repo360.dora.cli.run_dora_cli"),
        ("bypass", "repo360.bypass.cli.run_bypass_cli"),
    ],
)
def test_ctrl_c_exits_silently_with_130_across_all_subcommands(
    monkeypatch, capsys, subcmd: str, target_attr: str
) -> None:
    """Verify Ctrl+C exits silently with code 130 and zero banners across all commands."""
    from repo360 import main as main_mod

    monkeypatch.setattr(target_attr, MagicMock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(sys, "argv", ["repo360", subcmd])
    rc = main_mod.main()
    assert rc == 130
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_health_cli_reports_online_for_copilot_provider(monkeypatch, capsys) -> None:
    """Verify repo360 health reports ONLINE (GitHub Copilot) without Gemini offline warnings."""
    import json
    from types import SimpleNamespace
    from repo360 import main as main_mod

    monkeypatch.setattr(sys, "argv", ["repo360", "health"])
    monkeypatch.setattr(
        "repo360.credentials.resolve_runtime_credentials",
        lambda: {
            "app_id": "6040949",
            "private_key": "pem",
            "api_base_url": "https://api.github.com",
            "llm_provider": "copilot",
            "llm_model": "",
            "llm_api_key": "",
            "llm_enabled": True,
        },
    )
    monkeypatch.setattr(
        "repo360.auth.github_app_auth.GitHubAppAuth",
        lambda **kw: SimpleNamespace(discover_installations=lambda: [{"id": 1}]),
    )
    monkeypatch.setattr("repo360.chatops.summarize_with_copilot.ensure_copilot_cli", lambda: "copilot")
    monkeypatch.setitem(sys.modules, "copilot", SimpleNamespace())

    rc = main_mod.main()
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "HEALTHY"
    assert out["ai_engine"] == "ONLINE (GitHub Copilot)"


def test_format_ai_engine_status_for_copilot(monkeypatch) -> None:
    """Verify scorecard AI status shows COPILOT SUMMARY instead of NOT ENABLED when Copilot is active."""
    from types import SimpleNamespace
    from repo360.common.concurrency import format_ai_scorecard_status

    status = format_ai_scorecard_status(SimpleNamespace(provider="copilot", is_available=lambda: False))
    assert "COPILOT SUMMARY" in status
    assert "NOT ENABLED" not in status

    monkeypatch.setenv("REPO360_COPILOT_SUMMARY_ACTIVE", "1")
    status_env = format_ai_scorecard_status(None)
    assert "COPILOT SUMMARY" in status_env
