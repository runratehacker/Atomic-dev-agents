import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.triage_agent import classifywithrules, run_llm_agent

# pytest searchs for all files starting with name test
# in each file searchs for functions starting with test
# executes each one of them

def test_classify_network_timeout():
    result = classifywithrules("Error: ETIMEDOUT connecting to registry")
    assert result is not None
    assert result.category == "env"
    assert result.action == "retry"

# assert checks if the result is as expected -
# if all the asserts return true then the test passes
# if any assert return false then the test fails

def test_classify_assertion_bug():
    result = classifywithrules("AssertionError: expected 200 received 500")
    assert result is not None
    assert result.category == "bug"
    assert result.action == "escalate(error)"


def test_classify_unknown_returns_none_and_falls_back_to_llm():
    logs = "Some completely unrecognized failure"
    assert classifywithrules(logs) is None

    fallback = run_llm_agent(logs)
    expected_source = (
        "Classified Through LLm" if os.environ.get("GEMINI_API_KEY") else "Not Classified"
    )
    assert fallback.source == expected_source
    print(fallback.reason)


def test_llm_classify():
    # reads the logs from unknown.log file
    log_path = Path(__file__).resolve().parents[1] / "fixtures" / "unknown.log"
    logs = log_path.read_text(encoding="utf-8")

    assert classifywithrules(logs) is None

    result = run_llm_agent(logs)
    expected_source = (
        "Classified Through LLm" if os.environ.get("GEMINI_API_KEY") else "Not Classified"
    )
    assert result.source == expected_source
    assert result.category != ""
    assert result.action != "" or result.human_action_suggested != ""
    print(result)
