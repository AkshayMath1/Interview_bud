"""Does Groq send back the broken tool call when it fails with "tool_use_failed"?

Agreed in step 3. The planner's failures on Groq reach the app as "Failed to parse tool call
arguments as JSON", with no trace of what the model wrote. That could be Groq sending
nothing more, or LiteLLM dropping it (its MidStreamFallbackError calls int("tool_use_failed"),
litellm/exceptions.py:1336 in v1.114.2). This asks Groq directly, without LiteLLM, and prints
every error body in full, so we can see which.

It sends the planner's real prompt and the InterviewPlan schema as a tool, as the app does,
both streamed (as Strands sends it) and not streamed. By default the tool is forced by name,
as Strands 1.70 does when the model's first reply isn't a tool call (event_loop.py,
set_forced_mode); `--choice auto` sends the first request instead. Each attempt is one request
from the free tier's 100 a day for gpt-oss-120b. The free tier also allows only 8,000 tokens a
minute on that model, so the script waits a minute between requests.

The request runs inside the gateway container, which already holds GROQ_API_KEY. The key is
never printed, and never leaves the container.

Usage (the gateway must be running):
  uv run python -m scripts.groq_raw_tool_error             # 3 attempts each way, tool forced
  uv run python -m scripts.groq_raw_tool_error --attempts 5 --mode stream --choice auto
"""

import argparse
import json
import subprocess
import sys

from core.agents import data_block, load_prompt
from core.agents.planner import PROMPT_VERSION
from core.schemas import InterviewPlan

MODEL = "openai/gpt-oss-120b"  # What the planner uses on Groq (deploy/litellm/groq.yaml).
EFFORT = "medium"

# Runs inside the container. It reads the request from stdin and prints only error bodies,
# what kind of reply came back, and its size.
IN_CONTAINER = r"""
import json, os, sys, time, httpx
job = json.load(sys.stdin)
url = "https://api.groq.com/openai/v1/chat/completions"
headers = {"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]}
first = True
for attempt in range(1, job["attempts"] + 1):
    for stream in job["modes"]:
        if not first:
            time.sleep(job["pause"])
        first = False
        body = dict(job["body"], stream=stream)
        label = f"attempt {attempt}, {'streamed' if stream else 'not streamed'}"
        try:
            if not stream:
                r = httpx.post(url, json=body, headers=headers, timeout=300)
                data = r.json()
                if r.status_code != 200:
                    print(f"{label}: HTTP {r.status_code}, error body:")
                    print(json.dumps(data, indent=1)[:20000])
                else:
                    choice = data["choices"][0]
                    message = choice["message"]
                    calls = message.get("tool_calls") or []
                    size = sum(len(c["function"]["arguments"]) for c in calls)
                    print(
                        f"{label}: ok, finish_reason {choice.get('finish_reason')}, "
                        f"{len(calls)} tool call(s), {size} characters of arguments, "
                        f"{len(message.get('content') or '')} of text, "
                        f"{len(message.get('reasoning') or '')} of reasoning"
                    )
                continue
            errors, chunks, size, text, reasoning, finish = [], 0, 0, 0, 0, None
            with httpx.stream("POST", url, json=body, headers=headers, timeout=300) as r:
                if r.status_code != 200:
                    r.read()
                    print(f"{label}: HTTP {r.status_code}, error body:")
                    print(r.text[:20000])
                    continue
                for line in r.iter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    event = json.loads(line[6:])
                    if "error" in event or ("error" in event.get("x_groq", {})):
                        errors.append(event)
                        continue
                    chunks += 1
                    for choice in event.get("choices", []):
                        delta = choice.get("delta", {})
                        finish = choice.get("finish_reason") or finish
                        text += len(delta.get("content") or "")
                        reasoning += len(delta.get("reasoning") or "")
                        for call in delta.get("tool_calls") or []:
                            size += len(call.get("function", {}).get("arguments") or "")
            seen = (
                f"{chunks} chunks, finish_reason {finish}, {size} characters of arguments, "
                f"{text} of text, {reasoning} of reasoning"
            )
            if errors:
                print(f"{label}: {seen}, then:")
                for event in errors:
                    print(json.dumps(event, indent=1)[:20000])
            else:
                print(f"{label}: ok, {seen}")
        except Exception as error:
            print(f"{label}: {type(error).__name__}: {str(error)[:500]}")
"""


FORCED = {"type": "function", "function": {"name": "InterviewPlan"}}
# Groq's free tier allows 8,000 tokens a minute on gpt-oss-120b; one planner request uses
# about 3,200 of input plus its output, so one request a minute stays under it.
PAUSE_SECONDS = 60


def request_body(forced: bool) -> dict:
    request = data_block("candidate_request", "Topic: Neural networks\nLevel: mid")
    return {
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "messages": [
            {"role": "system", "content": load_prompt(PROMPT_VERSION)},
            {"role": "user", "content": f"{request}\nPlan the interview."},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "InterviewPlan",
                    "description": InterviewPlan.__doc__,
                    "parameters": InterviewPlan.model_json_schema(),
                },
            }
        ],
        "tool_choice": FORCED if forced else "auto",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--mode", choices=["stream", "plain", "both"], default="both")
    parser.add_argument("--choice", choices=["forced", "auto"], default="forced")
    args = parser.parse_args()
    modes = {"stream": [True], "plain": [False], "both": [True, False]}[args.mode]
    job = {
        "attempts": args.attempts,
        "modes": modes,
        "pause": PAUSE_SECONDS,
        "body": request_body(args.choice == "forced"),
    }
    print(
        f"{args.attempts * len(modes)} requests to Groq {MODEL}, tool choice {args.choice}, "
        f"one a minute...\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed command, no shell.
        ["docker", "compose", "exec", "-T", "gateway", "python", "-c", IN_CONTAINER],  # noqa: S607
        input=json.dumps(job),
        text=True,
        encoding="utf-8",
    )
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
