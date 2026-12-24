"""Reads evals/candidates.yaml: which models compete for each role, and what they cost."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml

CANDIDATES = Path(__file__).parent / "candidates.yaml"

GeneratingRole = Literal["evaluator", "interviewer", "planner"]
ROLES: tuple[GeneratingRole, ...] = ("evaluator", "interviewer", "planner")


def provider(model: str) -> str:
    """ "eval-gemini-3.8-flash" -> "gemini"."""
    return model.split("-")[1]


@dataclass(frozen=True)
class ModelInfo:
    name: str
    price: tuple[float, float]  # US dollars per million tokens: input, output.
    free: bool  # Covered by a free tier, or local.
    workers: int
    effort: str | None  # None: send no reasoning effort. "role": use the role's.


@dataclass(frozen=True)
class RoleInfo:
    effort: str | None
    tokens: tuple[int, int]  # A guess per call, for the estimate only.
    candidates: tuple[str, ...]  # One per provider.


@dataclass(frozen=True)
class Config:
    models: dict[str, ModelInfo]
    roles: dict[str, RoleInfo]
    judge: str
    judge_effort: str | None
    judge_tokens: tuple[int, int]
    plan_judge_tokens: tuple[int, int]
    spend_limit: float  # US dollars: the most all runs together may spend on paid models.

    def params(self, model: str, role_effort: str | None) -> dict[str, Any]:
        """The extra request fields for one model in one role: the reasoning effort."""
        effort = self.models[model].effort
        effort = role_effort if effort == "role" else effort
        return {"reasoning_effort": effort} if effort else {}

    def cost(self, model: str, input_tokens: float, output_tokens: float) -> float:
        """US dollars at the model's paid price. On a free tier nothing is charged."""
        price = self.models[model].price
        return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


@cache
def load_config(path: Path = CANDIDATES) -> Config:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    models = {
        name: ModelInfo(
            name=name,
            price=tuple(info["price"]),
            free=info.get("free", False),
            workers=info.get("workers", 1),
            effort=info["effort"] if "effort" in info else "role",
        )
        for name, info in data["models"].items()
    }
    roles = {
        name: RoleInfo(
            effort=info.get("effort"),
            tokens=tuple(info["tokens"]),
            candidates=tuple(info["candidates"]),
        )
        for name, info in data["roles"].items()
    }
    judge = data["judge"]
    config = Config(
        models=models,
        roles=roles,
        judge=judge["model"],
        judge_effort=judge.get("effort"),
        judge_tokens=tuple(judge["tokens"]),
        plan_judge_tokens=tuple(judge["plan_tokens"]),
        spend_limit=float(data["spend_limit"]),
    )
    named = [m for r in roles.values() for m in r.candidates]
    unknown = [m for m in [*named, config.judge] if m not in models]
    if unknown:
        raise ValueError(f"candidates.yaml names models it doesn't price: {', '.join(unknown)}")
    return config
