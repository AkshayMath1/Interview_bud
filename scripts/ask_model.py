"""Ask one question through the LLM gateway, and show which model answered.

Usage:
  uv run python -m scripts.ask_model "What is a cache stampede?"    # the interviewer role
  uv run python -m scripts.ask_model --role judge "What is a cache stampede?"
  uv run python -m scripts.ask_model --all                          # every role
"""

import argparse
import sys
import time

import openai

from core.models import ROLES, TIMEOUT_SECONDS
from core.settings import get_settings

DEFAULT_QUESTION = "In one sentence, what is a cache stampede?"


def ask(client: openai.OpenAI, role: str, question: str) -> None:
    started = time.perf_counter()
    raw = client.chat.completions.with_raw_response.create(
        model=role, messages=[{"role": "user", "content": question}]
    )
    reply, headers = raw.parse(), raw.headers
    seconds = time.perf_counter() - started
    fallbacks = int(headers.get("x-litellm-attempted-fallbacks") or 0)
    cost = float(headers.get("x-litellm-response-cost") or 0)
    served_by = headers.get("x-litellm-model-group", role)
    print(f"[{role}] answered by '{served_by}' at {headers.get('x-litellm-model-api-base', '?')}")
    print(f"  {seconds:.1f} s, ${cost:.6f}{', AFTER A FALLBACK' if fallbacks else ''}")
    print(f"  {reply.choices[0].message.content}\n")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles may not default to UTF-8.
    parser = argparse.ArgumentParser(description="Ask a role a question through the gateway.")
    parser.add_argument("question", nargs="*")
    parser.add_argument("--role", choices=ROLES, default="interviewer")
    parser.add_argument("--all", action="store_true", help="ask every role")
    args = parser.parse_args()
    question = " ".join(args.question) or DEFAULT_QUESTION

    settings = get_settings()
    client = openai.OpenAI(
        api_key=settings.gateway_api_key.get_secret_value(),
        base_url=f"{settings.gateway_url.rstrip('/')}/v1",
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )
    print("The first question also loads the local model, so it can be slow.\n", file=sys.stderr)
    try:
        for role in ROLES if args.all else [args.role]:
            ask(client, role, question)
    except openai.APIConnectionError:
        print(
            f"The gateway isn't answering at {settings.gateway_url}. "
            "Start it with: docker compose up -d gateway",
            file=sys.stderr,
        )
        return 1
    except openai.APIStatusError as error:
        print(f"The gateway returned {error.status_code}: {error.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
