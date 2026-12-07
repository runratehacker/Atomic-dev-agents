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
from pydantic import BaseModel, Field

from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

# Model used for the agents
GEMINI = "gemini-3.5-flash-lite"

class LogsClassifier(BaseModel):
    category: str = ""
    action: str = ""

class PreviousLogs(BaseModel):
    category: str = ""
    signature: str = ""
    confidence_level: int = 0
    root_cause: str = ""
    actions_taken_before: list[str] = Field(default_factory=list)
    file: str = ""
    human_action_taken: str = ""

# Structured output by the Agent
class TriageResult(BaseModel):

    "if minimal action can be taken out of retry,retry(backoff),rerun,rerun(quarantine)"
    "set action key with the req minimal action else keep it empty"
    "if human action needed set it in human_action_suggested else empty string"

    category: str = "unknown"
    action: str = ""
    source: str = "Classified Through LLm"
    matched_pattern: str = ""
    reason: str = ""
    human_action_suggested: str = ""

def load_previous_patterns() -> str:

    """Load past CI failure patterns and fixes"""

    patterns_path = Path(__file__).resolve().parents[1] / "fixtures" / "patterns.json"

    return patterns_path.read_text(encoding="utf-8")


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

# Trim the last 20000 chars of the log
log_copy = ""


def trimlogs(rawlogs: str) -> str:

    """Trims the logs"""

    global log_copy
    log_copy = rawlogs
    
    if len(rawlogs) <= 20000:
        return rawlogs

    return rawlogs[-20000:] # Last 20000 chars


def get_more_logs(chars: int = 40000) -> str:

    """Fetch more logs if required by the agent"""

    return log_copy[-chars:] # Last def-(40000) chars


# 2. Classify the logs / check if they match with the comman patterns / do a llm call

def classifywithrules(logs: str) -> LogsClassifier | None:

    """Match logs against common regex signatures."""

    for pattern, category, action in SIGNATURES:

        # re in built regix module for pattern matching
        # searchs the logs for the pattern in SIGNATURES -- ignores case
        match = re.search(pattern, logs, re.IGNORECASE)

        # returns an object
        if match:

            return LogsClassifier(
                category=category,
                action=action,
            )

    return None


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

ci_triage_agent = Agent(
    name="ci_triage_agent",
    model=GEMINI,
    instruction=(
        "Categorize the logs into (env,flake,bug) and suggest actions. "
        "use the function classifywithrules to classify the logs into (env,flake,bug) and suggest actions"
        "for figuring out common patterns with req actions."
        "Use the previous_pattern_agent tool to check if a similar failure happened before."
        "Refer both classifywithrules and previous_pattern_agent to get a better understanding"
        "of the issue."
        "If more logs are required use the get_more_logs tool to fetch more logs to get a better understanding"
        "of the issue."
    ),
    output_schema=TriageResult,
    tools=[pattern_tool , get_more_logs , classifywithrules],
    output_key="output"
)
   

async def run_ci_triage_agent(logs: str) -> LogsClassifier:

    """Send the trimmed logs to logs_classifier_agent and return the parsed output."""

    app_name = "ci_triage"
    user_id = "ci_runner"

    runner = InMemoryRunner(agent=ci_triage_agent, app_name=app_name)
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
    return TriageResult.model_validate_json(final_text)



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


def run_llm_agent(logs: str) -> TriageResult:

    """Passing logs to the ci_triage_agent"""

    # If API key not provided
    if not (os.environ.get("GEMINI_API_KEY")):

        return TriageResult(
            category="unknown",
            action="escalate",
            source="Not Classified",
            matched_pattern="",
            reason="GEMINI_API_KEY not set skipped LLM call.",
            human_action_suggested="",
        )

    #calling the llm agent
    try:
        results = asyncio.run(run_ci_triage_agent(logs))

    except Exception as e:

        print(f"Call failed {e}")

        return TriageResult(
            category="unknown",
            action="escalate",
            source="Not Classified",
            matched_pattern="",
            reason="LLM call failed skipped LLM call.",
            human_action_suggested="",
        )


    return TriageResult(
        category=results.category,
        action=results.action,
        source="Classified Through LLm",
        matched_pattern=results.matched_pattern,
        reason=results.reason,
        human_action_suggested=results.human_action_suggested,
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

def human_action(result: TriageResult, runid: str) -> None:

    """Escalte issue to human and suggest action to be taken"""

    prnumber = os.environ.get("PRNUMBER")
    actor = os.environ.get("ACTOR")
    head_branch = os.environ.get("HEAD_BRANCH")
    
    if not prnumber:
        print("Could not find PR number")
        return

    
    # Post comment to the PR
    comment_body = f"""
    **CI Triage Agent Report**

    **Run ID:** {runid}
    **Category:** {result.category}
    **Action:** {result.action}
    **Reason:** {result.reason}
    **Matched Pattern:** {result.matched_pattern}
    **Suggested Human Action:** {result.human_action_suggested}
    """

    subprocess.run(
        [
            "gh", "pr", "comment", prnumber, 
            "--body", comment_body            
        ],
        check=True
    )

    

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
    
    result = run_llm_agent(trimmed)
    

    print(" Triage Decision ")

    # converts the result into JSON
    print(result.model_dump_json(indent=2))

    # executes the minimal action

    if result.action!="":
        execute_action(result, runid, dryrun)  
    
    if result.human_action_suggested!="":
        human_action(result, runid)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
