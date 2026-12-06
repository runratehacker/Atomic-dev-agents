""" CI Triage Agent """

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass

from google.adk import Context, Event
from google.adk.agents import Agent
from google.adk.tools.agent_tool import AgentTool
from google.adk.runners import InMemoryRunner
from google.adk.workflow import node
from google.genai import types
from pydantic import BaseModel

from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

# Model used for the agents
GEMINI = "gemini-3.5-flash-lite"

class LogsClassifier(BaseModel):
    category: str
    action: str
    reason: str

class PreviousLogs(BaseModel):
    category: str
    signature: str
    confidence_level: int
    root_cause: str
    actions_taken_before : list[str]
    file: str
    human_action_taken : str

def load_previous_patterns() -> str:

    """Load past CI failure patterns and fixes"""

    patterns_path = Path(__file__).resolve().parents[1] / "fixtures" / "patterns.json"

    return patterns_path.read_text(encoding="utf-8")


previous_pattern_sub_agent = Agent(
    name="previous_pattern_agent",
    model=GEMINI,
    instruction=(
        "Go through the prev CI failure logs and find patterns"
        "similar to the current log and suggest actions \n\n "

        f"Previous failure patterns JSON:\n{load_previous_patterns()}"
        "Return the human action taken if present else return empty string"
        "If minimal actions where taken before return it in actions_taken_before"
    ),
    output_schema=PreviousLogs,
    output_key="output"
)

pattern_tool = AgentTool(agent=previous_pattern_sub_agent)

logs_classifier_agent = Agent(
    name="logs_classifier_agent",
    model=GEMINI,
    instruction=(
        "Categorize the logs into (env,flake,bug) and suggest actions. "
        "Use the previous_pattern_agent tool to check if a similar failure happened before."
    ),
    output_schema=LogsClassifier,
    tools=[pattern_tool],
    output_key="output"
)
   

async def run_classifier_agent(logs: str) -> LogsClassifier:

    """Send the trimmed logs to logs_classifier_agent and return the parsed output."""

    app_name = "ci_triage"
    user_id = "ci_runner"

    runner = InMemoryRunner(agent=logs_classifier_agent, app_name=app_name)
    session = await runner.session_service.create_session(
        app_name=app_name,
        user_id=user_id,
    )

    # trimmed logs passed as input
    user_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=logs)],
    )

    final_text = ""

    async for event in runner.run_async(
        user_id=user_id,
        session_id=session.id,
        new_message=user_message,
    ):
        for fc in event.get_function_calls():
            print(f"[Parent -> Sub-Agent Call] {fc.name}({fc.args})")

        for fr in event.get_function_responses():
            print(f"[Sub-Agent -> Parent Response] {fr.name} -> {fr.response}\n")
    
        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(part.text for part in event.content.parts if part.text)

    # converts json to Pydantic object
    return LogsClassifier.model_validate_json(final_text)



# Most common CI/CD failure log patterns 
# (pattern_regex, category, triage_action)

SIGNATURES: list[tuple[str, str, str]] = [

    (r"ETIMEDOUT|ECONNRESET|503 Service Unavailable", "env", "retry"),
    (r"429 Too Many Requests", "env", "retry(backoff)"),
    (r"exit code 137|\bKilled\b", "env", "escalate(resources)"),
    (r"No space left on device", "env", "clear(cache)"),
    (r"401 Unauthorized|token.*expired", "env", "escalate(secret)"),
    (r"FAILED.*(flaky|timed out waiting)", "flake", "rerun(quarantine)"),
    (r"AssertionError|expected .* received", "bug", "escalate(error)"),
]

# Structured output for classifying logs
@dataclass
class TriageResult:
    category: str
    action: str
    source: str
    matched_pattern: str | None
    reason: str

# 1.Fetches failed job logs
def fetchfailedlogs(runid: str) -> str:

    """Fetch failed job logs for a given run id."""

    result = subprocess.run(
        ["gh", "run", "view", runid, "--log-failed"],
        capture_output=True,
        text=True,
        check=False,
    )
    # Runs (gh run view <run_id> --log-failed) in the environment

    if result.returncode != 0:
        raise RuntimeError(f"gh run view failed: {result.stderr.strip()}")
    return result.stdout

# Trim the last 20000 chars of the log

def trimlogs(rawlogs: str) -> str:

    """Trims the logs"""

    if len(rawlogs) <= 20000:
        return rawlogs

    return rawlogs[-20000:] # Last 20000 chars

# 2. Classify the logs / check if they match with the comman patterns / do a llm call 

def classifywithrules(logs: str) -> TriageResult | None:

    """Match logs against common regex signatures."""
    
    for pattern, category, action in SIGNATURES:

        # re in built regix module for pattern matching 
        # searchs the logs for the pattern in SIGNATURES -- ignores case
        match = re.search(pattern, logs, re.IGNORECASE)

        # returns an object
        if match:

            return TriageResult(
                category=category,
                action=action,
                source="Predefined Rules",
                matched_pattern=pattern,
                reason=f"Matched signature pattern: {match[0]}",
            )

    return None



def classifywithllm(logs: str) -> TriageResult:

    """Classify logs through LLM"""

    # If API key not provided
    if not (os.environ.get("GEMINI_API_KEY")):

        return TriageResult(
            category="unknown",
            action="escalate",
            source="Not Classified",
            matched_pattern=None,
            reason="GEMINI_API_KEY not set skipped LLM call.",
        )

    #calling the llm agent
    try:
        results = asyncio.run(run_classifier_agent(logs))

    except Exception as e:

        print(f"Call failed {e}")

        return TriageResult(
            category="unknown",
            action="escalate",
            source="Not Classified",
            matched_pattern=None,
            reason="LLM call failed skipped LLM call.",
        )


    return TriageResult(
        category=results.category,
        action=results.action,
        source="Classified Through LLm",
        matched_pattern=None,
        reason=results.reason,
    )

# 3. execute the action depending upon the category

def execute_action(result: TriageResult, runid: str , dryrun: bool) -> None:

    """Run actions based on the log"""

    # For checking if LLM response is accurate
    if dryrun:
        print(f"Would execute action={result.action!r} for runid={runid}")
        return

    # rerun the failed log
    if result.action in {"retry", "retry(backoff)"} and runid:

        subprocess.run(["gh", "run", "rerun", runid, "--failed"], check=True)
        # runs (gh run rerun <run_id> --failed) in the environment

    else:
        print(f"Category={result.category}, Action={result.action}: {result.reason}")
        # escalates the issue to a human


def main() -> int:

    # adds description and log-file parser
    parser = argparse.ArgumentParser(description="CI Triage Agent")
    parser.add_argument("--log-file", help="Path to a local log file for offline testing")
    args = parser.parse_args()

    # can run (python3 triage_agent.py --log-file sample.log) for testing locally

    runid = os.environ.get("RUN_ID")
    dryrun = os.environ.get("DRY_RUN", "true").lower() == "true"

    if args.log_file:

        with open(args.log_file, encoding="utf-8") as f:
            rawlogs = f.read()

    elif runid:

        rawlogs = fetchfailedlogs(runid)


    trimmed = trimlogs(rawlogs)
    result = classifywithrules(trimmed)

    # if result = None  then classifywithllm
    if not result:
        result = classifywithllm(trimmed)
    

    print(" Triage Decision ")

    # converts the result into JSON
    print(json.dumps(asdict(result), indent=2))

    execute_action(result, runid, dryrun)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
