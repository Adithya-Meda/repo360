"""Unit tests for the Enterprise AI Synthesis & Remediation Engine."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from repo360.ai.engine import AIEngine
from repo360.checks.base import CheckResult, CheckSeverity, CheckStatus, Persona


def test_ai_disabled_when_no_api_key() -> None:
    """Verify AI Engine disables cleanly when API key is missing."""
    engine = AIEngine(api_key="", enabled=True)
    assert not engine.is_available()
    assert engine.generate_executive_summary([], "test-org") == ""


def test_ai_disabled_when_toggle_false() -> None:
    """Verify AI Engine disables when master enabled toggle is False."""
    engine = AIEngine(api_key="dummy_key", enabled=False)
    assert not engine.is_available()


def test_sanitize_text() -> None:
    """Verify credential and token sanitization regex."""
    engine = AIEngine(api_key="", enabled=False)

    text_with_ghp = "Found leaked token: ghp_123456789012345678901234567890123456 in repo"
    sanitized = engine.sanitize_text(text_with_ghp)
    assert "ghp_" not in sanitized
    assert "[REDACTED_CREDENTIAL]" in sanitized

    text_with_bearer = "Authorization: Bearer my-secret-jwt-token-value"
    sanitized_bearer = engine.sanitize_text(text_with_bearer)
    assert "my-secret-jwt-token-value" not in sanitized_bearer
    assert "[REDACTED_CREDENTIAL]" in sanitized_bearer


@pytest.mark.parametrize(
    "secret",
    [
        "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789",
        "gho_" + "a" * 36,
        "ghu_" + "b" * 36,
        "AKIAIOSFODNN7EXAMPLE",
        "xoxb-1234567890-abcdefghij",
        "sk-proj-" + "c" * 32,
        "eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiIxMjMifQ.c2lnbmF0dXJlLXZhbHVl",
        "password=Sup3rS3cret!",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_sanitize_text_redacts_common_credential_formats(secret: str) -> None:
    """Bypass justifications and audit text may contain live secrets; none may reach a third-party LLM."""
    sanitized = AIEngine(api_key="", enabled=False).sanitize_text(f"justification: {secret} end")
    assert secret not in sanitized
    assert "[REDACTED_CREDENTIAL]" in sanitized


def test_provider_endpoint_rejects_plain_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provider API keys and audit data must never be sent over plain HTTP to remote hosts."""
    engine = AIEngine(api_key="k", model_name="gpt-4o", provider="openai", enabled=True)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://proxy.example.com/v1")
    assert engine._provider_endpoint("OPENAI_BASE_URL", "https://api.openai.com/v1", "chat/completions") is None
    with patch("requests.post") as mock_post:
        assert engine.verify_connection()[0] is False
        mock_post.assert_not_called()
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example.com/v1")
    assert engine._provider_endpoint("OPENAI_BASE_URL", "x", "chat/completions") == "https://proxy.example.com/v1/chat/completions"


@patch("google.genai.Client")
def test_generate_executive_summary_success(mock_client_cls: MagicMock) -> None:
    """Verify executive summary generation with mocked Gemini client."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client

    mock_response = MagicMock()
    mock_response.text = "### Executive Risk Briefing\nOverall posture is strong with 1 critical gap."
    mock_client.models.generate_content.return_value = mock_response

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)
    assert engine.is_available()

    results = [
        CheckResult(
            check_id="branch_rulesets",
            check_name="Branch Protection Rulesets",
            category="Security",
            persona=Persona.REPO_ADMIN,
            severity=CheckSeverity.CRITICAL,
            status=CheckStatus.FAIL,
            org_name="my-org",
            repo_name="core-service",
            current_state="No ruleset",
            recommended_state="Require 2 approvals",
            explanation="Add branch ruleset",
        ),
        CheckResult(
            check_id="copilot_instructions",
            check_name="GitHub Copilot Instructions",
            category="Developer Experience",
            persona=Persona.CONTRIBUTOR,
            severity=CheckSeverity.LOW,
            status=CheckStatus.WARN,
            org_name="my-org",
            repo_name="core-service",
            current_state="Missing",
            recommended_state="Add instructions",
            explanation="Create .github/copilot-instructions.md",
        ),
    ]

    summary = engine.generate_executive_summary(results, org_name="my-org")
    assert "Executive Risk Briefing" in summary
    assert mock_client.models.generate_content.called


@patch("google.genai.Client")
def test_enrich_remediation_success(mock_client_cls: MagicMock) -> None:
    """Verify remediation enrichment tailoring for specific tech stack."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client

    mock_response = MagicMock()
    mock_response.text = "```markdown\n# Custom Copilot Instructions for Python / FastAPI\n- Use type hints\n```"
    mock_client.models.generate_content.return_value = mock_response

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)

    result = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.WARN,
        org_name="my-org",
        repo_name="fastapi-backend",
        current_state="Missing",
        recommended_state="Add instructions",
        explanation="Create .github/copilot-instructions.md",
    )

    tech_stack = {
        "languages": ["Python"],
        "frameworks": ["FastAPI", "Pydantic"],
        "manifests": ["pyproject.toml"],
    }

    engine.enrich_remediation(result, tech_stack)
    assert result.extra_details.get("ai_enriched") is True
    assert "Custom Copilot Instructions" in result.remediation_snippet_after
    assert "# [AI Tailored" not in result.remediation_snippet_after
    assert "# ADVISORY ONLY:" not in result.remediation_snippet_after


def test_enrich_remediation_skips_passing_or_unsupported() -> None:
    """Verify enrichment does nothing for PASS checks or checks outside AI scope."""
    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)

    passing_result = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.PASS,
        org_name="my-org",
        repo_name="test-repo",
        current_state="Present",
        recommended_state="Present",
        explanation="None",
    )
    engine.enrich_remediation(passing_result, {"languages": ["Python"]})
    assert "ai_enriched" not in passing_result.extra_details

    org_result = CheckResult(
        check_id="organization_rulesets",
        check_name="Organization-wide Rulesets",
        category="Governance",
        persona=Persona.ORG_ADMIN,
        severity=CheckSeverity.HIGH,
        status=CheckStatus.FAIL,
        org_name="my-org",
        repo_name="N/A",
        current_state="Missing",
        recommended_state="Configure ruleset",
        explanation="Configure in org settings",
    )
    engine.enrich_remediation(org_result, {})
    assert "ai_enriched" not in org_result.extra_details


@patch("google.genai.Client", side_effect=RuntimeError("Client failed to init"))
def test_ai_client_init_exception_fallback(mock_client_cls: MagicMock) -> None:
    """Verify AI Engine falls back gracefully if client init fails."""
    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)
    assert not engine.is_available()


@patch("google.genai.Client")
def test_generate_executive_summary_api_error_fallback(mock_client_cls: MagicMock) -> None:
    """Verify summary generation returns empty string when API error occurs."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_client.models.generate_content.side_effect = RuntimeError("API quota exceeded")

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)
    summary = engine.generate_executive_summary([], "test-org")
    assert summary == ""


@patch("google.genai.Client")
def test_enrich_remediation_api_error_handled(mock_client_cls: MagicMock) -> None:
    """Verify remediation enrichment fails silently when API error occurs."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_client.models.generate_content.side_effect = RuntimeError("API timeout")

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)
    result = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.WARN,
        org_name="my-org",
        repo_name="fastapi-backend",
        current_state="Missing",
        recommended_state="Add instructions",
        explanation="Create .github/copilot-instructions.md",
    )
    engine.enrich_remediation(result, {"languages": ["Python"]})
    assert "ai_enriched" not in result.extra_details


@patch("google.genai.Client")
def test_verify_connection_success(mock_client_cls: MagicMock) -> None:
    """Verify pre-flight healthcheck succeeds when API responds."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_client.models.generate_content.return_value = MagicMock(text="pong")

    engine = AIEngine(api_key="valid-key", model_name="gemini-2.5-flash", enabled=True)
    is_ok, reason = engine.verify_connection()
    assert is_ok is True
    assert reason == "OK"


@patch("google.genai.Client")
def test_verify_connection_failure(mock_client_cls: MagicMock) -> None:
    """Verify pre-flight healthcheck detects invalid API key upfront."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_client.models.generate_content.side_effect = Exception("API_KEY_INVALID: Key not found")

    engine = AIEngine(api_key="bad-key", model_name="gemini-2.5-flash", enabled=True)
    is_ok, reason = engine.verify_connection()
    assert is_ok is False
    assert "Invalid" in reason
    assert not engine.is_available()


def test_provider_auto_inference() -> None:
    """Verify provider inference based on model identifier."""
    engine_openai = AIEngine(api_key="key", model_name="gpt-4o", provider="auto", enabled=True)
    assert engine_openai.provider == "openai"
    assert engine_openai.is_available()

    engine_anthropic = AIEngine(api_key="key", model_name="claude-3-5-sonnet-20241022", provider="auto", enabled=True)
    assert engine_anthropic.provider == "anthropic"
    assert engine_anthropic.is_available()

    engine_gemini = AIEngine(api_key="key", model_name="gemini-3.5-flash", provider="auto", enabled=False)
    assert engine_gemini.provider == "gemini"


@patch("requests.post")
def test_openai_generation_and_verification(mock_post: MagicMock) -> None:
    """Verify OpenAI REST API call and connectivity verification."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": "### OpenAI Executive Risk Briefing"}}]
    }
    mock_post.return_value = mock_resp

    engine = AIEngine(api_key="sk-mock-key", model_name="gpt-4o", provider="openai", enabled=True)
    assert engine.is_available()

    is_ok, reason = engine.verify_connection()
    assert is_ok is True
    assert reason == "OK"

    summary = engine.generate_executive_summary([], "fintech-org")
    assert "OpenAI Executive Risk Briefing" in summary


@patch("requests.post")
def test_anthropic_generation_and_verification(mock_post: MagicMock) -> None:
    """Verify Anthropic Messages REST API call and connectivity verification."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "content": [{"text": "### Claude Executive Risk Briefing"}]
    }
    mock_post.return_value = mock_resp

    engine = AIEngine(
        api_key="sk-ant-mock-key",
        model_name="claude-3-5-sonnet-20241022",
        provider="anthropic",
        enabled=True,
    )
    assert engine.is_available()

    is_ok, reason = engine.verify_connection()
    assert is_ok is True
    assert reason == "OK"

    summary = engine.generate_executive_summary([], "fintech-org")
    assert "Claude Executive Risk Briefing" in summary


@patch("google.genai.Client")
def test_enrich_remediation_uses_cache(mock_client_cls: MagicMock) -> None:
    """Verify that remediation generation caches by check_id and tech stack to avoid redundant API calls."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_response = MagicMock()
    mock_response.text = "```yaml\n# Cached Snippet\n```"
    mock_client.models.generate_content.return_value = mock_response

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)

    result1 = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.FAIL,
        org_name="my-org",
        repo_name="repo1",
        current_state="Missing",
        recommended_state="Present",
        explanation="Missing .github/copilot-instructions.md",
    )
    result2 = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.FAIL,
        org_name="my-org",
        repo_name="repo2",
        current_state="Missing",
        recommended_state="Present",
        explanation="Missing .github/copilot-instructions.md",
    )

    stack = {"languages": ["Python"], "frameworks": ["FastAPI"], "manifests": ["requirements.txt"]}
    engine.enrich_remediation(result1, stack)
    engine.enrich_remediation(result2, stack)

    assert mock_client.models.generate_content.call_count == 1
    assert result1.remediation_snippet_after == result2.remediation_snippet_after
    assert "# Cached Snippet" in result2.remediation_snippet_after


def test_analyze_push_protection_bypass_deterministic() -> None:
    """Verify deterministic fallback rules for push protection bypass risk assessment."""
    engine = AIEngine(enabled=False)

    risk, adv = engine.analyze_push_protection_bypass("GitHub Personal Access Token", "")
    assert risk == "Critical Risk"
    assert "zero justification" in adv

    risk, adv = engine.analyze_push_protection_bypass("AWS Access Key", "urgent prod hotfix")
    assert risk == "High Risk"
    assert "High-risk bypass justification" in adv

    risk, adv = engine.analyze_push_protection_bypass("Stripe API Key", "unit test fixture mock")
    assert risk == "Low Risk"
    assert "test/fixture" in adv


@patch.object(AIEngine, "_generate_text")
def test_analyze_push_protection_bypass_ai(mock_gen: MagicMock) -> None:
    """Verify AI model parsing for push protection bypass."""
    mock_gen.return_value = "RISK: High Risk\nADVISORY: Active credential committed to production branch; revoke in IAM immediately."
    engine = AIEngine(api_key="valid-key", model_name="gemini-2.5-flash", enabled=True)
    engine._available = True

    risk, adv = engine.analyze_push_protection_bypass("AWS Access Key", "testing in staging", actor="developer1", repo="core-api")
    assert risk == "High Risk"
    assert "Active credential committed" in adv


def test_diagnose_dora_flow_deterministic() -> None:
    """Verify deterministic rules for DORA delivery bottleneck diagnosis."""
    engine = AIEngine(enabled=False)

    diag = engine.diagnose_dora_flow(
        repo="org/repo",
        df_weekly=5.0,
        df_tier="High",
        lead_time_hours=2.0,
        lttc_tier="High",
        cfr_pct=35.0,
        cfr_tier="Low",
        mttr_hours=1.0,
        mttr_tier="High",
        composite_tier="Medium",
    )
    assert "change failure rate" in diag


def test_generate_finops_advisory_deterministic() -> None:
    """Verify deterministic FinOps recommendations for storage waste."""
    engine = AIEngine(enabled=False)

    adv = engine.generate_finops_advisory(
        repo="my-org/backend",
        disk_size_mb=250.0,
        artifact_mb=800.0,
        default_90d_count=12,
        stale_cache_count=3,
        optimization_status="High Waste",
    )
    assert "retention-days: 7" in adv
    assert "purge 3 stale caches" in adv


def test_generate_runner_fleet_advisory_deterministic() -> None:
    """Verify deterministic runner fleet sizing recommendations."""
    engine = AIEngine(enabled=False)

    adv = engine.generate_runner_fleet_advisory(
        total_runners=10,
        availability_pct=80.0,
        busy_count=8,
        avg_queue_wait_s=45.0,
        p95_queue_wait_s=95.0,
        sla_breaches=15,
        ephemeral_count=2,
    )
    assert "Actions Runner Controller (ARC)" in adv


def test_generate_activity_insights_deterministic() -> None:
    """Verify deterministic activity cadence summary."""
    engine = AIEngine(enabled=False)

    insight = engine.generate_activity_insights(
        org_name="fintech-core",
        total_contributors=25,
        active_contributors=18,
        total_activities=450,
        total_commits=200,
        prs_opened=40,
        prs_merged=35,
    )
    assert "fintech-core" in insight
    assert "18 active contributors" in insight


def test_init_ai_engine_overrides() -> None:
    """Verify init_ai_engine correctly processes --no-ai and --require-ai flags."""
    from repo360.ai import init_ai_engine

    eng = init_ai_engine(no_ai=True)
    assert eng.enabled is False

    with pytest.raises(RuntimeError, match="--external-ai"):
        init_ai_engine(require_ai=True, no_ai=True)


@patch("google.genai.Client")
def test_ai_circuit_breaker_on_rate_limit(mock_client_cls: MagicMock) -> None:
    """Verify that hitting a rate limit immediately trips the circuit breaker to avoid stalling."""
    mock_client = MagicMock()
    mock_client_cls.return_value = mock_client
    mock_client.models.generate_content.side_effect = Exception("429 RESOURCE_EXHAUSTED: quota exceeded")

    engine = AIEngine(api_key="valid-mock-key", model_name="gemini-2.5-flash", enabled=True)
    assert not engine.is_circuit_active()

    result = CheckResult(
        check_id="copilot_instructions",
        check_name="GitHub Copilot Instructions",
        category="Developer Experience",
        persona=Persona.CONTRIBUTOR,
        severity=CheckSeverity.LOW,
        status=CheckStatus.WARN,
        org_name="my-org",
        repo_name="fastapi-backend",
        current_state="Missing",
        recommended_state="Add instructions",
        explanation="Create .github/copilot-instructions.md",
    )

    engine.enrich_remediation(result, {"languages": ["Python"]})
    assert engine.is_circuit_active() is True

    mock_client.models.generate_content.reset_mock()
    engine.enrich_remediation(result, {"languages": ["Python"]})
    assert mock_client.models.generate_content.call_count == 0


def test_diagnose_dora_flow_grounding_markdown_strip_and_no_op_awareness(monkeypatch) -> None:
    """Verify DORA AI advisor grounds no-op/stalled signals, strips Markdown, and blocks hallucinations."""
    offline = AIEngine(enabled=False)
    noop_diag = offline.diagnose_dora_flow(
        repo="org/pages-site",
        df_weekly=0.0,
        df_tier="Low",
        lead_time_hours=None,
        lttc_tier="N/A",
        cfr_pct=0.0,
        cfr_tier="Elite",
        mttr_hours=None,
        mttr_tier="N/A",
        composite_tier="Medium",
        signal_mode="Production Workflows",
        code_change_deploys=0,
        no_op_deploys=11,
        total_deploys=11,
    )
    assert "same-SHA rebuilds" in noop_diag
    assert "11" in noop_diag

    stalled_diag = offline.diagnose_dora_flow(
        repo="org/broken-app",
        df_weekly=0.0,
        df_tier="Low",
        cfr_pct=100.0,
        cfr_tier="Low",
        composite_tier="Low",
        signal_mode="GitHub Deployments",
        code_change_deploys=0,
        no_op_deploys=0,
        stalled_deploys=14,
        collapsed_retries=3,
        total_deploys=12,
    )
    assert "3 duplicate retry" in stalled_diag
    assert "14 stalled IN_PROGRESS" in stalled_diag

    online = AIEngine(api_key="mock-key", model_name="gpt-4o", provider="openai", enabled=True)
    captured_prompts = []

    def _fake_generate_md(prompt: str, retry_on_rate_limit: bool = True) -> str:
        captured_prompts.append(prompt)
        return "- Increase **deployment frequency** (`0.2/wk`) via `GitHub Actions` triggers."

    monkeypatch.setattr(online, "_generate_text", _fake_generate_md)
    cleaned = online.diagnose_dora_flow(
        repo="org/svc",
        df_weekly=0.23,
        df_tier="Low",
        cfr_pct=0.0,
        cfr_tier="Elite",
        composite_tier="Medium",
        signal_mode="GitHub Releases",
        code_change_deploys=3,
        no_op_deploys=2,
        total_deploys=5,
    )
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert not cleaned.startswith("-")
    assert "GitHub Releases" in captured_prompts[0]
    assert "Unique Code-Change Deploys: 3, No-Op Same-SHA Rebuilds: 2" in captured_prompts[0]

    monkeypatch.setattr(
        online,
        "_generate_text",
        lambda prompt, retry_on_rate_limit=True: (
            "The primary delivery constraint is a complete absence of automated deployment pipelines."
        ),
    )
    grounded = online.diagnose_dora_flow(
        repo="org/pages-site",
        df_weekly=0.0,
        df_tier="Low",
        cfr_pct=0.0,
        cfr_tier="Elite",
        composite_tier="Medium",
        signal_mode="Production Workflows",
        code_change_deploys=0,
        no_op_deploys=11,
        total_deploys=11,
    )
    assert "absence of automated deployment pipelines" not in grounded
    assert "same-SHA rebuilds" in grounded


def test_gemini_rate_limit_fails_over_to_fallback_model_without_circuit_trip(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr("repo360.ai.engine.time.sleep", lambda *_args, **_kwargs: None)
    engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.5-flash", enabled=True)
    mock_client = MagicMock()

    seen_models = []

    def _side_effect(model, **_kwargs):
        seen_models.append(model)
        if model == "gemini-3.5-flash":
            raise Exception("429 RESOURCE_EXHAUSTED: Please retry in 30s")
        resp = MagicMock()
        resp.text = "Recovered via fallback model"
        return resp

    mock_client.models.generate_content.side_effect = _side_effect
    engine._client = mock_client

    result = engine._generate_text("Generate risk advisory for repo-alpha", retry_on_rate_limit=True)
    assert result == "Recovered via fallback model"
    assert engine.is_circuit_active() is False
    assert engine.model_name == "gemini-3.5-flash-lite"
    assert "gemini-3.5-flash" in engine._model_cooldown_until
    assert seen_models == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]

    seen_models.clear()
    result_next = engine._generate_text("Generate risk advisory for repo-beta", retry_on_rate_limit=True)
    assert result_next == "Recovered via fallback model"
    assert seen_models == ["gemini-3.5-flash-lite"]


def test_gemini_rate_limit_backoff_retry_recovers_on_same_model(monkeypatch):
    from unittest.mock import MagicMock

    sleep_durations = []
    monkeypatch.setattr("repo360.ai.engine.time.sleep", lambda sec: sleep_durations.append(sec))

    engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.5-flash", enabled=True)
    mock_client = MagicMock()
    calls = {"count": 0}

    def _side_effect(model, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise Exception("429 RESOURCE_EXHAUSTED: Please retry in 2s")
        resp = MagicMock()
        resp.text = f"Recovered on {model}"
        return resp

    mock_client.models.generate_content.side_effect = _side_effect
    engine._client = mock_client

    result = engine._generate_text("Backoff recovery prompt", retry_on_rate_limit=True)
    assert result == "Recovered on gemini-3.5-flash"
    assert calls["count"] == 2
    assert any(sec >= 2.0 for sec in sleep_durations)
    assert engine.is_circuit_active() is False


def test_openai_and_anthropic_429_retry_after_and_model_fallback(monkeypatch):
    from unittest.mock import MagicMock, patch

    monkeypatch.setattr("repo360.ai.engine.time.sleep", lambda *_args, **_kwargs: None)

    openai_engine = AIEngine(provider="openai", api_key="sk-test", model_name="gpt-4o", enabled=True)
    openai_calls = []

    def _mock_openai_post(_url, json=None, **_kwargs):
        model = json["model"]
        openai_calls.append(model)
        resp = MagicMock()
        if model == openai_engine.FALLBACK_MODELS_BY_PROVIDER["openai"][0] or len(openai_calls) == 1:
            if len(openai_calls) == 1:
                resp.status_code = 429
                resp.headers = {"Retry-After": "25"}
                resp.text = "rate limit"
                return resp
        resp.status_code = 200
        resp.json.return_value = {"choices": [{"message": {"content": f"OpenAI ok via {model}"}}]}
        return resp

    with patch("requests.post", side_effect=_mock_openai_post):
        out_openai = openai_engine._generate_text("OpenAI failover test", retry_on_rate_limit=True)

    assert out_openai is not None and out_openai.startswith("OpenAI ok via ")
    assert len(openai_calls) == 2
    assert openai_engine.is_circuit_active() is False

    anthropic_engine = AIEngine(
        provider="anthropic",
        api_key="anth-test",
        model_name="claude-3-7-sonnet-latest",
        enabled=True,
    )

    def _mock_anthropic_429(_url, **_kwargs):
        resp = MagicMock()
        resp.status_code = 529
        resp.headers = {"Retry-After": "90"}
        resp.text = "overloaded"
        return resp

    with patch("requests.post", side_effect=_mock_anthropic_429):
        out_anth = anthropic_engine._generate_text("Anthropic exhausted test", retry_on_rate_limit=False)

    assert out_anth is None
    assert anthropic_engine.is_circuit_active() is True


def test_prompt_cache_deduplicates_identical_generate_text_calls():
    from unittest.mock import MagicMock

    engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.5-flash", enabled=True)
    mock_client = MagicMock()
    resp = MagicMock()
    resp.text = "Cached deterministic-like output"
    mock_client.models.generate_content.return_value = resp
    engine._client = mock_client

    first = engine._generate_text("Identical governance briefing prompt")
    second = engine._generate_text("Identical governance briefing prompt")
    assert first == "Cached deterministic-like output"
    assert second == "Cached deterministic-like output"
    assert mock_client.models.generate_content.call_count == 1


def test_recommended_max_workers_and_run_concurrent_ai_throttling(monkeypatch):
    from repo360.common.concurrency import run_concurrent_ai

    monkeypatch.delenv("LLM_MAX_WORKERS", raising=False)
    monkeypatch.delenv("LLM_MIN_INTERVAL_SECONDS", raising=False)

    gemini_engine = AIEngine(provider="gemini", model_name="gemini-2.5-flash", api_key="test-key", enabled=True)
    assert gemini_engine.recommended_max_workers(8) == 3

    gemini_engine._bump_adaptive_pacing()
    assert gemini_engine.recommended_max_workers(8) == 1

    monkeypatch.setenv("LLM_MAX_WORKERS", "2")
    assert gemini_engine.recommended_max_workers(8) == 2

    processed = run_concurrent_ai(["r1", "r2", "r3"], lambda x: f"done:{x}", ai_engine=gemini_engine)
    assert processed == ["done:r1", "done:r2", "done:r3"]


def test_parse_yes_no_and_cli_helper_flags():
    """Verify --require-ai yes/no parsing, default 'no', and rejection of removed --no-ai alias."""
    import argparse
    import pytest
    from repo360.ai import add_ai_cli_arguments, parse_yes_no, resolve_ai_cli_flag

    assert parse_yes_no("yes") is True
    assert parse_yes_no("YES") is True
    assert parse_yes_no(" Yes ") is True
    assert parse_yes_no("no") is False
    assert parse_yes_no("NO") is False
    assert parse_yes_no(" No ") is False

    for bad in ("true", "false", "1", "0", "maybe", ""):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_yes_no(bad)

    def _parse(argv):
        parser = argparse.ArgumentParser(prog="repo360 test")
        add_ai_cli_arguments(parser)
        args = parser.parse_args(argv)
        return resolve_ai_cli_flag(args, parser)

    assert _parse([]) is False
    assert _parse(["--require-ai", "no"]) is False
    assert _parse(["--require-ai", "NO"]) is False
    assert _parse(["--require-ai=no"]) is False
    assert _parse(["--require-ai", "yes"]) is True
    assert _parse(["--require-ai", "YES"]) is True
    assert _parse(["--require-ai=yes"]) is True
    assert _parse(["--require-ai"]) is True

    with pytest.raises(SystemExit) as exc_invalid:
        _parse(["--require-ai", "invalid"])
    assert exc_invalid.value.code == 2

    with pytest.raises(SystemExit) as exc_removed:
        _parse(["--no-ai"])
    assert exc_removed.value.code == 2


@patch("google.genai.Client")
def test_init_ai_engine_enable_ai_flag_and_fallback(mock_client_cls: MagicMock) -> None:
    """Verify enable_ai=False disables AI even with a key, and enable_ai=True falls back when offline."""
    from repo360.ai import init_ai_engine

    creds_with_key = {
        "llm_provider": "gemini",
        "llm_model": "gemini-3.5-flash",
        "llm_api_key": "fake-key",
        "llm_enabled": True,
    }

    disabled_eng = init_ai_engine(enable_ai=False, creds=creds_with_key)
    assert disabled_eng.enabled is False
    assert disabled_eng.disabled_by_cli is True
    assert not disabled_eng.is_available()
    assert mock_client_cls.call_count == 0

    no_key_creds = {**creds_with_key, "llm_api_key": ""}
    fallback_no_key = init_ai_engine(enable_ai=True, creds=no_key_creds)
    assert fallback_no_key.enabled is False
    assert not fallback_no_key.is_available()

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = Exception("connection refused")
    mock_client_cls.return_value = mock_client
    fallback_offline = init_ai_engine(enable_ai=True, creds=creds_with_key)
    assert fallback_offline.enabled is False
    assert not fallback_offline.is_available()

    mock_client.models.generate_content.side_effect = None
    mock_client.models.generate_content.return_value = MagicMock(text="pong")
    online_eng = init_ai_engine(enable_ai=True, creds=creds_with_key)
    assert online_eng.enabled is True
    assert online_eng.is_available()


def test_verify_connection_marks_rate_limited_primary_and_promotes_fallback():
    from unittest.mock import MagicMock

    engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.5-flash", enabled=True)
    mock_client = MagicMock()

    def _verify_side_effect(model, **_kwargs):
        if model == "gemini-3.5-flash":
            raise Exception("429 RESOURCE_EXHAUSTED: Please retry in 40s")
        resp = MagicMock()
        resp.text = "ok"
        return resp

    mock_client.models.generate_content.side_effect = _verify_side_effect
    engine._client = mock_client

    ok, reason = engine.verify_connection()
    assert ok is True
    assert reason == "OK"
    assert engine.model_name == "gemini-3.5-flash-lite"
    assert "gemini-3.5-flash" in engine._model_cooldown_until

    all_429_engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.5-flash", enabled=True)
    mock_fail = MagicMock()
    mock_fail.models.generate_content.side_effect = Exception("429 RESOURCE_EXHAUSTED: quota exceeded")
    all_429_engine._client = mock_fail
    ok2, reason2 = all_429_engine.verify_connection()
    assert ok2 is False
    assert all_429_engine.enabled is False
    assert all_429_engine.init_error == reason2


def test_executive_summary_and_advisories_strip_markdown_cleanly(monkeypatch):
    from repo360.checks.base import CheckResult, CheckSeverity, CheckStatus, Persona

    results = [
        CheckResult(
            check_id="branch_rulesets",
            check_name="Branch Rulesets",
            persona=Persona.REPO_ADMIN,
            category="Governance",
            status=CheckStatus.FAIL,
            severity=CheckSeverity.CRITICAL,
            current_state="Missing",
            recommended_state="Enable",
            explanation="Require PR reviews.",
            org_name="acme",
            repo_name="api",
        ),
        CheckResult(
            check_id="codeowners_validation",
            check_name="CODEOWNERS",
            persona=Persona.REPO_ADMIN,
            category="Governance",
            status=CheckStatus.PASS,
            severity=CheckSeverity.HIGH,
            current_state="OK",
            recommended_state="OK",
            explanation="Verified.",
            org_name="acme",
            repo_name="api",
        ),
    ]

    det = AIEngine.build_deterministic_executive_summary(results, "acme")
    assert "50.0%" in det
    assert "Branch Rulesets" in det

    online = AIEngine(provider="openai", model_name="gpt-4o", api_key="sk-test", enabled=True)
    monkeypatch.setattr(
        online,
        "_generate_text",
        lambda *_args, **_kwargs: "### 1. Risk Summary\n**High risk** in `branch_rulesets`.\n\n2. Plan\nFix *now*.",
    )
    summary = online.generate_executive_summary(results, "acme")
    assert "**" not in summary
    assert "`" not in summary
    assert "###" not in summary
    assert "\n\n" in summary

    monkeypatch.setattr(
        online,
        "_generate_text",
        lambda *_args, **_kwargs: "- Use **`retention-days: 7`** across `.github/workflows`.",
    )
    fin_adv = online.generate_finops_advisory("acme/api", 10.0, 20.0, 2, 0, "Moderate")
    assert "**" not in fin_adv and "`" not in fin_adv and not fin_adv.startswith("-")


def test_is_ai_live_and_run_concurrent_ai_circuit_short_circuit():
    from concurrent.futures import ThreadPoolExecutor
    from repo360.common.concurrency import is_ai_live, run_concurrent_ai
    from repo360.main import _resolve_ai_pool_size

    engine = AIEngine(provider="gemini", model_name="gemini-2.5-flash", api_key="test-key", enabled=True)
    assert is_ai_live(engine) is True
    assert _resolve_ai_pool_size(engine, 8) == 3

    engine.trip_circuit_breaker(60.0, reason="429")
    assert is_ai_live(engine) is False
    assert _resolve_ai_pool_size(engine, 8) == 1

    with ThreadPoolExecutor(max_workers=1) as _unused:
        out = run_concurrent_ai(["x", "y"], lambda s: f"det:{s}", ai_engine=engine, max_workers=8)
    assert out == ["det:x", "det:y"]


def test_ai_engine_disabled_when_no_model_selected():
    """Verify AI Engine disables cleanly and records error when model is omitted."""
    engine = AIEngine(api_key="valid-key", enabled=True)
    assert not engine.is_available()
    assert engine.enabled is False
    assert "No AI model selected" in (engine.init_error or "")


def test_init_ai_engine_fails_fast_when_require_ai_without_model():
    """Verify init_ai_engine raises an informative error when --require-ai yes without model."""
    from repo360.ai import init_ai_engine

    creds_no_model = {
        "llm_provider": "gemini",
        "llm_model": "",
        "llm_api_key": "some-key",
        "llm_enabled": True,
    }
    with pytest.raises(RuntimeError, match="--external-ai was specified but no AI model is configured"):
        init_ai_engine(require_ai=True, creds=creds_no_model)


def test_cli_subcommand_ai_flags_only_accepts_require_ai():
    """Verify general subcommands only accept --require-ai yes/no without --ai-model."""
    import argparse
    from repo360.ai import add_ai_cli_arguments, resolve_ai_cli_flag

    parser = argparse.ArgumentParser(prog="repo360 test")
    add_ai_cli_arguments(parser)
    args = parser.parse_args(["--require-ai", "yes"])
    assert resolve_ai_cli_flag(args, parser) is True

    # --ai-model is rejected on standard scan subcommands
    with pytest.raises(SystemExit):
        parser.parse_args(["--require-ai", "yes", "--ai-model", "gpt-4o"])


def test_remediation_canonical_caching_and_cooldown_restoration(monkeypatch):
    """Verify canonical cache keys deduplicate LLM calls across diverse repo stacks and restore configured model."""
    from unittest.mock import MagicMock
    from repo360.checks.base import CheckResult, CheckSeverity, CheckStatus, Persona

    monkeypatch.setattr("repo360.ai.engine.time.sleep", lambda *_args, **_kwargs: None)
    engine = AIEngine(provider="gemini", api_key="test-key", model_name="gemini-3.6-flash", enabled=True)
    mock_client = MagicMock()
    resp = MagicMock()
    resp.text = "```yaml\n* @org/python-team\n```"
    mock_client.models.generate_content.return_value = resp
    engine._client = mock_client

    # Repo A: FastAPI with requirements.txt
    res_a = CheckResult(
        check_id="codeowners_validation",
        check_name="CODEOWNERS",
        category="Governance",
        persona=Persona.REPO_ADMIN,
        severity=CheckSeverity.HIGH,
        status=CheckStatus.FAIL,
        org_name="org1",
        repo_name="backend-api",
        current_state="Missing",
        recommended_state="Present",
        explanation="Add CODEOWNERS",
    )
    # Repo B: Django with pyproject.toml and Dockerfile
    res_b = CheckResult(
        check_id="codeowners_validation",
        check_name="CODEOWNERS",
        category="Governance",
        persona=Persona.REPO_ADMIN,
        severity=CheckSeverity.HIGH,
        status=CheckStatus.FAIL,
        org_name="org1",
        repo_name="admin-portal",
        current_state="Missing",
        recommended_state="Present",
        explanation="Add CODEOWNERS",
    )

    stack_a = {"languages": ["Python"], "frameworks": ["FastAPI"], "manifests": ["requirements.txt"]}
    stack_b = {"languages": ["Python"], "frameworks": ["Django"], "manifests": ["pyproject.toml", "Dockerfile"]}

    # First repository synthesizes via LLM
    engine.enrich_remediation(res_a, stack_a)
    assert mock_client.models.generate_content.call_count == 1
    assert res_a.extra_details.get("ai_enriched") is True

    # Second repository gets instant cache hit due to canonical stack deduplication
    engine.enrich_remediation(res_b, stack_b)
    assert mock_client.models.generate_content.call_count == 1
    assert res_b.extra_details.get("ai_enriched") is True
    assert res_a.remediation_snippet_after == res_b.remediation_snippet_after

    # Verify get_cached_remediation and apply_cached_remediation directly
    cached = engine.get_cached_remediation("codeowners_validation", stack_b)
    assert cached == "* @org/python-team"

    res_c = CheckResult(
        check_id="codeowners_validation",
        check_name="CODEOWNERS",
        category="Governance",
        persona=Persona.REPO_ADMIN,
        severity=CheckSeverity.HIGH,
        status=CheckStatus.FAIL,
        org_name="org1",
        repo_name="data-service",
        current_state="Missing",
        recommended_state="Present",
        explanation="Add CODEOWNERS",
    )
    engine.apply_cached_remediation(res_c, cached, stack_b)
    assert res_c.extra_details.get("ai_enriched") is True
    assert res_c.remediation_snippet_after == "* @org/python-team"


def test_verify_openai_preserves_primary_model_error_over_fallback_404(monkeypatch) -> None:
    """When primary model hits quota/429 and fallbacks return 404, surface the primary model's error."""
    from unittest.mock import MagicMock

    engine = AIEngine(provider="openai", api_key="sk-test-key", model_name="gpt-4o-mini", enabled=True)

    def _fake_post(url, headers=None, json=None, timeout=None):
        model = (json or {}).get("model")
        resp = MagicMock()
        if model == "gpt-4o-mini":
            resp.status_code = 429
            resp.headers = {}
            resp.text = '{"error":{"code":"insufficient_quota","message":"You exceeded your current quota"}}'
            resp.json.return_value = {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}
        else:
            resp.status_code = 404
            resp.headers = {}
            resp.text = f'{{"error":{{"code":"model_not_found","message":"The model `{model}` does not exist"}}}}'
            resp.json.return_value = {"error": {"code": "model_not_found", "message": f"The model `{model}` does not exist"}}
        return resp

    monkeypatch.setattr("requests.post", _fake_post)
    ok, reason = engine.verify_connection()
    assert ok is False
    assert engine.enabled is False
    assert "gpt-4o-mini" in reason
    assert "insufficient_quota" in reason
    assert "gpt-4-turbo" not in reason


def test_verify_anthropic_preserves_primary_model_error_over_fallback_404(monkeypatch) -> None:
    """When primary Anthropic model hits 429 and fallbacks return 404, surface the primary model's error."""
    from unittest.mock import MagicMock

    engine = AIEngine(provider="anthropic", api_key="sk-ant-test", model_name="claude-haiku-4-5", enabled=True)

    def _fake_post(url, headers=None, json=None, timeout=None):
        model = (json or {}).get("model")
        resp = MagicMock()
        if model == "claude-haiku-4-5":
            resp.status_code = 429
            resp.headers = {}
            resp.text = '{"error":{"type":"rate_limit_error","message":"Rate limit exceeded"}}'
            resp.json.return_value = {"error": {"type": "rate_limit_error", "message": "Rate limit exceeded"}}
        else:
            resp.status_code = 404
            resp.headers = {}
            resp.text = f'{{"error":{{"type":"not_found_error","message":"model: {model}"}}}}'
            resp.json.return_value = {"error": {"type": "not_found_error", "message": f"model: {model}"}}
        return resp

    monkeypatch.setattr("requests.post", _fake_post)
    ok, reason = engine.verify_connection()
    assert ok is False
    assert engine.enabled is False
    assert "claude-haiku-4-5" in reason
    assert "rate_limit_error" in reason
    assert "claude-haiku-5-5" not in reason


def test_init_ai_engine_generic_key_hint_and_copilot_mode(caplog) -> None:
    """Verify unconfigured provider uses generic AI_API_KEY hint and copilot avoids Gemini warnings."""
    from repo360.ai.engine import init_ai_engine

    with caplog.at_level("WARNING"):
        init_ai_engine(
            creds={"llm_provider": "", "llm_model": "", "llm_api_key": "", "llm_enabled": True},
        )
    assert "AI_API_KEY" in caplog.text
    assert "GEMINI_API_KEY" not in caplog.text

    caplog.clear()
    with caplog.at_level("INFO"):
        eng = init_ai_engine(
            creds={"llm_provider": "copilot", "llm_model": "", "llm_api_key": "", "llm_enabled": True},
        )
    assert eng.provider == "copilot"
    assert "GitHub Copilot" in caplog.text
    assert "GEMINI_API_KEY" not in caplog.text



