"""CI feedback agent"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import BaseModel, Field

GEMINI = "gemini-3.5-flash-lite"
path = Path(__file__).resolve().parents[1] / "fixtures" / "patterns.json"


class FeedbackResult(BaseModel):    

    pattern_id: str = Field(
        default="",
        description="The pattern ID (e.g. pat-006) mentioned in the issue body",
    )
    is_actionable_feedback: bool = Field(
        default=False,
        description="true if the human explained a fix, resolution, or override. false for - eg:  'looking into it'.",
    )
    human_override: bool = Field(
        default=False,
        description="true if the human rejected or replaced the agent's suggested action with a different action.",
    )
    action_taken_before_by_human: list[str] = Field(
        default_factory=list,
        description="List of actions taken by the human",
    )
    human_override_note: list[str] = Field(
        default_factory=list,
        description="List of explanations for why the human overrode the agent's suggestion, or empty list if not an override.",
    )
    reply_message: str = Field(
        default="",
        description="confirmation message that the human action taken and feedbacks were recorded",
    )


def load_previous_patterns() -> str:
   
    if not path.exists():
        return '{"patterns": []}'

    return path.read_text(encoding="utf-8")


def update_pattern_with_feedback(

    pattern_id: str,
    action_taken_by_human: str,
    human_override: bool = False,
    human_override_note: str = "",
    minimal_steps: str = "",

) -> dict:

    """Update an existing pattern with human solution and feedback

    Args:
        pattern_id: Existing pattern ID (e.g. 'pat-006') to update.
        action_taken_by_human: Summary of the fix or action the human actually took.
        human_override: True if the human overrode the agent's suggested action.
        human_override_note: Why the human overrode the agent, or empty string if not an override.
        minimal_steps: optional updated minimal remediation steps based on the human's fix.
    """
    if not path.exists():
        return {"status": "Pattern ID not found", "id": pattern_id}

    data = json.loads(path.read_text(encoding="utf-8"))
    patterns: list[dict] = data.setdefault("patterns", [])
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for pattern in patterns:

        if pattern.get("id") == pattern_id:

            existing_actions = pattern.get("action_taken_before_by_human")

            if not isinstance(existing_actions, list):
                existing_actions = [existing_actions] if existing_actions else []
                
            if action_taken_by_human and action_taken_by_human not in existing_actions:
                existing_actions.append(action_taken_by_human)

            pattern["action_taken_before_by_human"] = existing_actions
            pattern["human_override"] = human_override
            existing_notes = pattern.get("human_override_note")
            if not isinstance(existing_notes, list):
                existing_notes = [existing_notes] if existing_notes else []
            if human_override_note and human_override_note not in existing_notes:
                existing_notes.append(human_override_note)
            pattern["human_override_note"] = existing_notes

            if minimal_steps:
                pattern["minimal_steps"] = minimal_steps

            pattern["timestamp"] = timestamp

            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            print(f"Updated pattern {pattern_id} with human feedback in {path}")

            return {"status": "updated", "id": pattern_id}

    return {"status": "Pattern ID not found", "id": pattern_id}


feedback_agent = Agent(
    name="feedback_agent",
    model=GEMINI,
    instruction=(

        "Analyze the human's comment on a raised a github isuue by another agent and record the fix / solution / overide they did \n"
        "Compare what the CI Triage Agent originally suggested in the issue Body with what the human "
        "actually did \n"

        "Identify the pattern ID (e.g., pat-006) from the issue body\n"

        "- If the comment contains (e.g., 'looking into this', 'thanks') with no fix or override "
        " set is_actionable_feedback=False and do not call update_pattern_with_feedback.\n"

        "- If the human explains a new solution or overrides the agent's suggested action call "
        "update_pattern_with_feedback with the pattern_id, action_taken_by_human, human_override, "

        "human_override_note (if overridden) and updated minimal_steps if needed \n\n"

        f"Current failure patterns JSON:\n{load_previous_patterns()}"
    ),
    output_schema=FeedbackResult,
    tools=[update_pattern_with_feedback],
    output_key="output",
)


async def run_feedback_agent(issue_body: str, comment_author: str, comment_body: str) -> FeedbackResult:

    """Send the issue body and human comment to feedback_agent."""

    app_name = "ci_feedback"
    user_id = comment_author or "maintainer"

    runner = InMemoryRunner(agent=feedback_agent, app_name=app_name)
    session = await runner.session_service.create_session(
        app_name=app_name,
        user_id=user_id,
    )

    prompt = (
        f"Original CI Triage Issue Body:\n{issue_body}\n\n"
        f"New Comment by @{comment_author or 'unknown'}:\n{comment_body}"
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=prompt)],
    )

    final_text = ""

    async for event in runner.run_async(
        user_id=user_id,
        session_id=session.id,
        new_message=user_message,
    ):

        for fc in event.get_function_calls():
            print(f"[Feedback Agent Tool Call] {fc.name}({fc.args})")

        for fr in event.get_function_responses():
            print(f"[Feedback Agent Tool Response] {fr.name} -> {fr.response}\n")

        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(part.text for part in event.content.parts if part.text)

    return FeedbackResult.model_validate_json(final_text)


def process_human_feedback(issue_body: str, comment_author: str, comment_body: str) -> FeedbackResult:

    """Run feedback_agent """
    
    if not os.environ.get("GEMINI_API_KEY"):
        return FeedbackResult(
            is_actionable_feedback=False,
            reply_message="GEMINI_API_KEY not set -  skipped feedback processing.",
        )

    try:
        return asyncio.run(run_feedback_agent(issue_body, comment_author, comment_body))

    except Exception as e:

        print(f"Feedback agent call failed: {e}")

        return FeedbackResult(
            is_actionable_feedback=False,
            reply_message=f"Feedback processing failed: {e}",
        )


def fetch_latest_pr_triage_report(pr_number: str) -> str:

    """Fetch the latest CI Triage Agent Report comment made on a pull request."""

    result = subprocess.run(
        ["gh", "pr", "view", pr_number, "--json", "comments"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0 or not result.stdout.strip():
        return ""

    comments = json.loads(result.stdout).get("comments", [])

    # reversed to get the latest agent report comment
    for comment in reversed(comments):
        body = comment.get("body", "")

        if "CI Triage Agent Report" in body:
            return body

    return ""


def post_confirmation_comment(issue_number: str | None, result: FeedbackResult) -> None:

    """Confirmotion comment that the fix/override has been recorded"""

    if not result.is_actionable_feedback or not result.reply_message or not issue_number:
        return

    subprocess.run(
        ["gh", "issue", "comment", issue_number, "--body", result.reply_message],
        check=True,
    )


def main() -> int:

    issue_number = os.environ.get("ISSUE_NUMBER")
    issue_body = os.environ.get("ISSUE_BODY", "")
    ispr = os.environ.get("IS_PR", "false").lower() == "true"
    comment_body = os.environ.get("COMMENT_BODY", "")
    comment_author = os.environ.get("COMMENT_AUTHOR", "")

    if not comment_body.strip():
        print("No comment body provided")
        return 0

    if ispr and issue_number:

        triage_report = fetch_latest_pr_triage_report(issue_number)

        if not triage_report:
            print("No CI Triage Agent Report found on this PR")
            return 0

        issue_body = triage_report

    result = process_human_feedback(issue_body, comment_author, comment_body)

    print("Feedback Result")
    print(result.model_dump_json(indent=2))
    post_confirmation_comment(issue_number, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
