"""Ask the local Ollama model one question, to check that it works.

Usage: uv run python -m scripts.ask_model "What is a cache stampede?"
"""

import sys

import httpx
import ollama

from core.settings import get_settings

DEFAULT_QUESTION = "In one sentence, what is a cache stampede?"
TIMEOUT_SECONDS = 300  # The very first load of a model can take minutes.


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles may not default to UTF-8.
    question = " ".join(sys.argv[1:]) or DEFAULT_QUESTION
    settings = get_settings()

    print(
        f"Asking {settings.ollama_model}. The first question also loads the model.", file=sys.stderr
    )
    try:
        reply = ollama.Client(host=settings.ollama_host, timeout=TIMEOUT_SECONDS).chat(
            model=settings.ollama_model,
            messages=[{"role": "user", "content": question}],
            think=False,
        )
    except ConnectionError:
        print(f"Ollama isn't answering at {settings.ollama_host}. Is it running?", file=sys.stderr)
        return 1
    except httpx.TimeoutException:
        print(f"No answer after {TIMEOUT_SECONDS} seconds.", file=sys.stderr)
        return 1
    except ollama.ResponseError as error:
        print(f"Ollama returned an error: {error.error}", file=sys.stderr)
        return 1

    seconds = (reply.total_duration or 0) / 1e9
    print(f"{settings.ollama_model} ({seconds:.1f} s, {reply.eval_count} output tokens)\n")
    print(reply.message.content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
