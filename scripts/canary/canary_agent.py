""" Canary Agent """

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
from google.adk.planners import BuiltInPlanner
from google.adk.tools.agent_tool import AgentTool
from google.adk.runners import InMemoryRunner
from google.adk.workflow import node
from google.genai import types
from pydantic import BaseModel, Field
from typing import Literal

from scripts.canary.sources import fetch_release_notes

from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

# Model used for the agents
GEMINI = "gemini-3.5-flash-lite"

class CanaryReport(BaseModel):

    culprit_package: str = Field(
        description="The package which is responsible for the failure of the build"
    )

    last_good_version : str = Field(
        description="The last good version of the package which did not break the build"
    )

    first_bad_version : str = Field(
        description="The first version of the package which breaks the builds"
    )

    root_cause : str = Field(
        description="The root cause for the failure of the build. Why the realease broke the build. Explain as much as possible so that it is easy for the human to understand"
    )

    matching_changelog : str = Field(
        description="Relevant release note which might have caused the break"
    )

    release_url : str = Field(
        description="The github release tag url of the version which broke the build"
    )

    changelog_url : str = Field(
        default="",
        description="The official changelog url from pypi if available"
    )

    confidence_level : Literal["low","medium","high"] = Field(
        description="The confidence level that this is the reason"
    )

    suggested_fix : str = Field(
        description="The suggested fix with respect to the chagelog so that the human can spot the issue causing it"
    )


canary_agent = Agent(
    name = "canary_agent",
    model = GEMINI,
    planner = BuiltInPlanner(
        thinking_config=types.ThinkingConfig(
            include_thoughts = False,
            thinking_budget = 2048
        )
    ),
    instruction = (
        "You are a dependency canary forensic agent. You will recieve a confirmed dependency which has caused the build to break \n"
        "You will recieve a culprit package , first bad version , last good version and the failing test output \n"
        "1. Call the fetch release notes function to get the release notes of the version which caused the build to fail \n"
        "2. Match the failing test output with the changelog / release notes so see which might have caused the failure \n"
        "3. Read the release notes and find out the reason for the failure and explain the change needed to fix.  \n"
        "4. If the release notes returned by the tool is empty or there is no evident point pointing out the failure then set the confidence level low and do not give a vague guess \n"
    ),
    output_schema=CanaryReport,
    tools = [fetch_release_notes],
    output_key = "output"
    
)

async def run_canary_agent(culprit_package,last_good_version,first_bad_version,test_output):

    """Runs the canary agent with the given inputs"""

    app_name = "canary"
    user_id = "canary_runner"

    runner = InMemoryRunner(agent=canary_agent, app_name=app_name)
    session = await runner.session_service.create_session(
        app_name=app_name,
        user_id=user_id,
    )

    prompt = (
        f"Culprit package:{culprit_package}\n"
        f"Last good version:{last_good_version}\n"
        f"First bad version:{first_bad_version}\n"
        f"Test output:{test_output}\n"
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
    
        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(part.text for part in event.content.parts if part.text)

    # converts json to Pydantic object
    return CanaryReport.model_validate_json(final_text)

    
if __name__ == "__main__":

    result = asyncio.run(run_canary_agent("requests", "2.30.0", "2.31.0", "AssertionError: Proxy-Authorization header leaked on cross-host redirect"))

    print(result.model_dump_json(indent=2))