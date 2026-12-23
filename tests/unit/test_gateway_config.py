"""Checks on the gateway's config files. Mistakes here would cost money or leak keys."""

from pathlib import Path

import pytest
import yaml

from core.models import BACKUP_MODEL, ROLES, TIMEOUT_SECONDS

PROFILES = sorted(Path("deploy/litellm").glob("*.yaml"))


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def deployments(config: dict) -> dict[str, dict]:
    return {entry["model_name"]: entry["litellm_params"] for entry in config["model_list"]}


def is_local(params: dict) -> bool:
    return params["model"].startswith("ollama")


def test_every_profile_exists():
    assert [path.stem for path in PROFILES] == ["dev", "groq", "openai"]


@pytest.mark.parametrize("path", PROFILES, ids=lambda path: path.stem)
def test_every_role_has_a_model_with_a_timeout(path):
    models = deployments(load(path))

    for role in ROLES:
        assert role in models, f"{path.name} has no model for {role}"
        assert models[role].get("timeout"), f"{role} in {path.name} has no timeout"


@pytest.mark.parametrize("path", PROFILES, ids=lambda path: path.stem)
def test_every_profile_has_the_local_backup_the_app_can_call(path):
    models = deployments(load(path))

    assert BACKUP_MODEL in models and is_local(models[BACKUP_MODEL])


@pytest.mark.parametrize("path", PROFILES, ids=lambda path: path.stem)
def test_every_paid_model_has_a_budget_and_a_fallback(path):
    config = load(path)
    fallbacks = {k: v for rule in config["router_settings"]["fallbacks"] for k, v in rule.items()}
    models = deployments(config)

    for role, params in models.items():
        if is_local(params):
            continue
        assert params.get("max_budget") and params.get("budget_duration"), role
        assert any(is_local(models[backup]) for backup in fallbacks.get(role, [])), role


@pytest.mark.parametrize("path", PROFILES, ids=lambda path: path.stem)
def test_the_app_waits_longer_than_the_gateways_worst_case(path):
    config = load(path)
    fallbacks = {k: v for rule in config["router_settings"]["fallbacks"] for k, v in rule.items()}
    models = deployments(config)
    tries = 1 + config["litellm_settings"]["num_retries"]

    for role in ROLES:
        chain = [role, *fallbacks.get(role, [])]
        worst = sum(tries * models[name]["timeout"] for name in chain)
        assert worst < TIMEOUT_SECONDS, f"{role} in {path.name} can take {worst}s"


@pytest.mark.parametrize("path", PROFILES, ids=lambda path: path.stem)
def test_keys_come_from_the_environment(path):
    for params in deployments(load(path)).values():
        if "api_key" in params:
            assert params["api_key"].startswith("os.environ/")


def test_the_gateway_image_is_pinned_and_private():
    gateway = load(Path("compose.yaml"))["services"]["gateway"]

    assert not gateway["image"].endswith(":latest")
    assert all(port.startswith("127.0.0.1:") for port in gateway["ports"])
