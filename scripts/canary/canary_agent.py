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
        description="The release url or the changelog url of that version which broke the build"
    )

    confidence_level : Literal["low","medium","high"] = Field(
        description="The confidence level that this is the reason"
    )

    suggested_fix : str = Field(
        description="The suggested fix with respect to the chagelog so that the human can spot the issue causing it"
    )

    