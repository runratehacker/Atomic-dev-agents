""" CI Triage Agent """

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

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

    category: str = Field(
        default="",
        description="Failure category should be one of : env, flake, or bug",
    )
    action: str = Field(
        default="",
        description="Suggested action one of : retry, retry(backoff), escalate(error), clear(cache), rerun, rerun(quarantine)",
    )


class PreviousLogs(BaseModel):    

    category: str = Field(
        default="",
        description="pattern category: Repeating , MinimalAction , or HumanNeeded",
    )
    signature: list[str] = Field(
        default_factory=list,
        description="list of matching error signature or regex from prev failure patterns.",
    )
    pattern_ids: list[str] = Field(
        default_factory=list,
        description="list of pattern ids that matched",
    )
    confidence_level: int = Field(
        default=0,
        description="Confidence score from 0 to 100 - the current log matches with some prev pattern",
    )
    root_cause: str = Field(
        default="",
        description="known root cause from the prev found pattern",
    )
    actions_taken_before: list[str] = Field(
        default_factory=list,
        description="list of automated or minimal actions previously taken / attempted for this pattern.",
    )
    file: list[str] = Field(
        default_factory=list,
        description="affected file paths associated with the prev pattern",
    )
    human_action_taken: list[str] = Field(
        default_factory=list,
        description="List of actions previously taken by humans if present, else empty list.",
    )


# Structured output by the Agent
class TriageResult(BaseModel):    

    category: str = Field(
        default="unknown",
        description="Failure type should be one of : env, flake, bug, or unknown.",
    )
    pattern_category: str = Field(
        default="",
        description="prev pattern category should be one of : Repeating, MinimalAction, or HumanNeeded.",
    )
    action: str = Field(
        default="",
        description="If a minimal automated action applies should be on of : (retry, retry(backoff), rerun, rerun(quarantine), clear(cache)) if present else empty string.",
    )
    source: str = Field(
        default="Classified Through LLm",
        description="Should be one of : Predefined Rules, Classified Through LLm, Previous Pattern",
    )
    matched_pattern_ids: list[str] = Field(
        default_factory=list,
        description="list of matched pattern ids which is returned from the sub-agent",
    )
    reason: str = Field(
        default="",
        description="explanation of why this category and action was selected.",
    )
    root_cause: str = Field(
        default="",
        description="What is the root cause of the CI failure?",
    )
    minimal_steps: str = Field(
        default="",
        description="recommended minimal steps to resolve or prevent this CI failure in the future",
    )
    file: list[str] = Field(
        default_factory=list,
        description="affected file paths associated with the current CI failure",
    )
    recent_changes: str = Field(
        default="",
        description="relevant recent changes, upstream timeouts, or recurrence context mentioned in the log",
    )
    human_action_suggested: str = Field(
        default="",
        description="If human intervention is needed describe the exact fix for the human to review/apply else empty string.",
    )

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
last_saved_pattern_id = ""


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


def save_pattern(

    signature: str,
    category: str,
    root_cause: str,
    minimal_steps: str,
    file: list[str],
    recent_changes: str = "",
    action: str = "",
    matched_pattern_ids: list[str] | None = None,

) -> dict:

    """Save a new CI failure pattern or update an existing one

    Args:
        signature: Concise regex or exact error signature from the log.
        category: One of Repeating, MinimalAction, or HumanNeeded.
        root_cause: technical root cause of the failure.
        minimal_steps: Recommended minimal steps to resolve or prevent the failure.
        file: List of affected file paths extracted from the log.
        recent_changes: Nearby changes, upstream timeouts, or recurrence context.
        action: Minimal automated action (e.g. retry, clear(cache)), or empty string.
        matched_pattern_ids: Existing pattern IDs (e.g. ['pat-001']) if matched by previous_pattern_agent.
    """

    global last_saved_pattern_id
    path = Path(__file__).resolve().parents[1] / "fixtures" / "patterns.json"

    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {"patterns": []}

    patterns: list[dict] = data.setdefault("patterns", [])
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    runid = os.environ.get("RUN_ID") or "local"
    branch = os.environ.get("HEAD_BRANCH", "main")

    # If it matches an existing pattern ID  update it
    matched_ids = set(matched_pattern_ids or [])

    for pattern in patterns:

        if pattern.get("id") in matched_ids:

            if action:
                pattern.setdefault("action_taken_before", []).append(
                    {
                        "run_id": runid,
                        "action": action,
                        "outcome": "pending",
                    }
                )

            pattern["timestamp"] = timestamp

            for fpath in file:
                if fpath not in pattern.setdefault("file", []):
                    pattern["file"].append(fpath)
            
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            last_saved_pattern_id = pattern["id"]
            print(f"Updated existing pattern {pattern['id']} in {path}")
            return {"status": "updated", "id": pattern["id"]}

    # Otherwise append a new pattern with the next sequential ID.

    next_num = len(patterns) + 1
    existing_ids = {p.get("id") for p in patterns}

    while f"pat-{next_num:03d}" in existing_ids:
        next_num += 1

    action_history = (
        [{"run_id": runid, "action": action, "outcome": "pending"}] if action else []
    )

    new_entry = {
        "id": f"pat-{next_num:03d}",
        "signature": signature,
        "category": category,
        "root_cause": root_cause,
        "minimal_steps": minimal_steps,
        "branch": branch,
        "file": file,
        "recent_changes": recent_changes,
        "action_taken_before": action_history,
        "action_taken_before_by_human": [],
        "human_override": False,
        "human_override_note": None,
        "timestamp": timestamp,
    }

    patterns.append(new_entry)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    last_saved_pattern_id = new_entry["id"]
    print(f"Added new pattern {new_entry['id']} to {path}")
    return {"status": "added", "id": new_entry["id"]}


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
        "of the issue. "
        "Before returning your final TriageResult, call save_pattern with the precise error signature, "
        "category (Repeating, MinimalAction, or HumanNeeded), root cause, minimal steps, affected file paths, "
        "and any matched pattern IDs so the failure is recorded."
    ),
    output_schema=TriageResult,
    tools=[pattern_tool, get_more_logs, classifywithrules, save_pattern],
    output_key="output"
)
   

async def run_ci_triage_agent(logs: str) -> LogsClassifier:

    """Runs ci_triage_agent with the given logs."""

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
            pattern_category="HumanNeeded",
            action="",
            source="Not Classified",
            matched_pattern_ids=[],
            reason="GEMINI_API_KEY not set - skipped LLM call.",
            root_cause="",
            minimal_steps="",
            file=[],
            recent_changes="",
            human_action_suggested="Set GEMINI_API_KEY in the environment or GitHub Secrets",
        )

    #calling the llm agent
    try:
        results = asyncio.run(run_ci_triage_agent(logs))

    except Exception as e:

        print(f"Call failed {e}")

        return TriageResult(
            category="unknown",
            pattern_category="HumanNeeded",
            action="",
            source="Not Classified",
            matched_pattern_ids=[],
            reason=f"LLM call failed {e}",
            root_cause="",
            minimal_steps="",
            file=[],
            recent_changes="",
            human_action_suggested="Inspect the CI failure logs manually",
        )


    return results

# 3. execute the action depending upon the category

def get_run_attempt(runid: str) -> int:

    """Returns the current attempt number of a running a Ci workflow"""

    result = subprocess.run(
        ["gh", "run", "view", runid, "--json", "attempt", "-q", ".attempt"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode == 0 and result.stdout.strip().isdigit():
        return int(result.stdout.strip())

    return 1


def post_commit_comment(message: str) -> None:

    """Put a status update comment on the failed commit"""    

    head_sha = os.environ.get("HEAD_SHA")
    actor = os.environ.get("ACTOR")
    
    if not head_sha:
        return

    mention = f"@{actor} " if actor else ""
    body = f"{mention}**CI Triage Agent Update**\n\n{message}"

    subprocess.run(
        ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{head_sha}/comments", "-f", f"body={body}"],
        check=False,
    )


def clear_branch_caches(branch: str) -> list[str]:

    """Delete github actions caches for a given branch."""

    # Get all the caches - returns a json of cache id and key
    result = subprocess.run(
        ["gh", "cache", "list", "--ref", f"refs/heads/{branch}", "--json", "id,key"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0 or not result.stdout.strip():
        post_commit_comment(f"No caches found to clear for branch {branch!r}")
        return []

    caches = json.loads(result.stdout)

    deleted_keys: list[str] = []

    for cache in caches:

        cache_id = str(cache.get("id", ""))
        cache_key = str(cache.get("key", ""))

        # delete the caches with its cache id
        delete_cache = subprocess.run(
            ["gh", "cache", "delete", cache_id],
            capture_output=True,
            text=True,
            check=False,
        )

        if delete_cache.returncode == 0:
            # add cache key to deleted_keys list
            deleted_keys.append(cache_key)
            post_commit_comment(f"Deleted cache {cache_key!r} (id={cache_id})")

        else:
            post_commit_comment(f"Failed to delete cache {cache_key!r}: {delete_cache.stderr.strip()}")

    return deleted_keys


def execute_action(result: TriageResult, runid: str | None) -> None:

    """Run minimal automated actions based on the triage result"""

    action = result.action.strip()    
    head_branch = os.environ.get("HEAD_BRANCH") or "main"
    max_attempts = int(os.environ.get("MAX_ATTEMPTS", "2"))

    if not runid:
        post_commit_comment(f"No run_id provided - skipping automated action={action!r}.")
        return

    attempt = get_run_attempt(runid)

    if attempt >= max_attempts:
        post_commit_comment(f"Run #{runid} reached max attempts ({attempt}/{max_attempts}) -> skipping rerun")
        return

    if action in {"retry", "rerun"}:

        subprocess.run(["gh", "run", "rerun", runid, "--failed"], check=True)

    elif action == "retry(backoff)":

        delay_seconds = min(30 * (2 ** (attempt - 1)), 120)

        post_commit_comment(f"Waiting for {delay_seconds}s before rerunning run #{runid} (attempt {attempt})...")

        time.sleep(delay_seconds)

        subprocess.run(["gh", "run", "rerun", runid, "--failed"], check=True)

    elif action == "clear(cache)":

        clear_branch_caches(head_branch)
        # rerun after clearing all the caches
        subprocess.run(["gh", "run", "rerun", runid, "--failed"], check=True)

    elif action == "rerun(quarantine)":

        subprocess.run(["gh", "run", "rerun", runid, "--failed"], check=True)

        quarantine_body = (

            f"**Flaky Test Quarantine Notice**\n\n"
            f"- **Run ID:** {runid}\n"
            f"- **Branch:** `{head_branch}`\n"
            f"- **Affected Files:** {result.file}\n"
            f"- **Reason:** {result.reason}\n"
            f"- **Action Taken:** Reran failed jobs - consider quarantining the flaky test."
        )

        subprocess.run(
            ["gh", "issue", "create", "--title", f"Flaky test detected on {head_branch} (Run #{runid})", "--body", quarantine_body],
            check=False,
        )

    else:
        post_commit_comment(f"Category={result.category}, Action={action}: {result.reason}")


def human_action(result: TriageResult, runid: str | None) -> None:

    """Escalate issue to human via pr comment (if ci intitiated through a pr) or github issue (if push/workflow_run)."""
     

    prnumber = os.environ.get("PRNUMBER")
    actor = os.environ.get("ACTOR")
    head_branch = os.environ.get("HEAD_BRANCH") or "unknown"
    # Git commit hash
    head_sha = os.environ.get("HEAD_SHA")

    mention = f"@{actor} " if actor else ""
    pattern_id = last_saved_pattern_id or (
        result.matched_pattern_ids[0] if result.matched_pattern_ids else "none"
    )

    # If the LLM call failed comment on the commit
    if result.category == "unknown":
        commit_comment = (
            f"{mention}**CI Triage Agent Report (LLM call failed)**\n\n"
            f"- **Category:** (`{result.pattern_category}`)\n"
            f"- **Reason:**  {result.reason}\n"
            f"- **Suggested Human Action:** {result.human_action_suggested}\n"
        )

        if head_sha:
            subprocess.run(
                ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{head_sha}/comments", "-f", f"body={commit_comment}"],
                check=True,
            )

    # If the LLM call was successfull
    else:
        comment_body = (
            f"{mention}**CI Triage Agent Report**\n\n"
            f"- **Run ID:** {runid}\n"
            f"- **Pattern ID:** `{pattern_id}`\n"
            f"- **Branch:** `{head_branch}`\n"
            f"- **Category:** `{result.category}` (`{result.pattern_category}`)\n"
            f"- **Minimal Action:** `{result.action or 'none'}`\n"
            f"- **Root Cause:** {result.root_cause}\n"
            f"- **Reason:** {result.reason}\n"
            f"- **Matched Pattern IDs:** {result.matched_pattern_ids}\n"
            f"- **Suggested Human Action:** {result.human_action_suggested}\n"
        )

        if prnumber:
            subprocess.run(
                ["gh", "pr", "comment", prnumber, "--body", comment_body],
                check=True,
            )
        else:
            title = f"CI Failure on {head_branch} (Run #{runid})"
            subprocess.run(
                ["gh", "issue", "create", "--title", title, "--body", comment_body],
                check=True,
            )

    

def main() -> int:

    # adds description and log-file parser
    parser = argparse.ArgumentParser(description="CI Triage Agent")
    parser.add_argument("--log-file", help="Path to a local log file for offline testing")
    args = parser.parse_args()

    # can run (python3 triage_agent.py --log-file sample.log) for testing locally

    runid = os.environ.get("RUN_ID")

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
        execute_action(result, runid)
    
    if result.human_action_suggested!="":
        human_action(result, runid)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
