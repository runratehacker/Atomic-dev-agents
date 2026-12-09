# Atomic-dev-agents

## 1. CI Triage Agent

Whenever a CI pipeline fails it goes through the error logs and tries to solve the issue through minimal actions or escalates the issue to a human.

## Features 

### 1. Context and log management:
Keeps only the last 20K chars of the logs by default and fetches more logs if needed by the agent for a better understanding of the issue. It goes through common repeating regex signatures to classify the logs first and uses LLM reasoning if needed to classify the logs.

### 2. Minimal actions:
If the issue can be resolved through minimal actions like retry, retry(backoff), clear(cache), rerun, rerun(quarantine) the agent tries to solve the issue itself through these actions.

### 3. Goes through prev patterns:
It goes through prev CI failure patterns and calculates a confidence level score that the current issue matches with a prev pattern. Accordingly if a minimal action exists the agent itself tries to resolve the issue by taking the prev pattern into ref. Else it goes through the prev action taken by the human and escalates the issue to the human.

### 4. Escalates issue to human:
If the issue can't be resolved by minimal actions by the agent itself then it goes through the error logs to understand and finds the root cause for the issue. It notifies the human with a suggested fix by raising an issue (for manual push) / comments on the PR. If it matches a prev CI failure pattern it includes the prev action taken by the human to resolve the issue in the issue / comment.

### 5. Feedback loop:
If the human takes a new action different from the suggested fix then he can comment on the PR / issue and the agent saves the new action to the patterns.

![CI Triage agent](./assets/CI-triage-agent.png)

---

## Setup

### 1. Copy files:
- Copy these files ci-triage.yml , ci-feedback.yml , ci-synthetictest.yml and add them to your github workflows folder. 
- (Agent files into scripts folder) scripts/triage_agent.py , scripts/triage_feedback_agent.py . 
- (Patterns into fixtures folder) fixtures/patterns.json ({"patterns": []})

### 2. Secrets and variables
- Add GEMINI_API_KEY to your repo secrets
- Update workflows: in ci-triage.yml to match your CI workflow name.

### 3. Testing
- Go to actions tab of your repo -> CI Synthetic Test
Click on run workflow and select a failure mode and watch CI Triage Agent run.
- Comment on the issue or the PR to run the CI triage feedback agent.

---

## Example Output

### Issue raised by CI triage agent:

![Issue-raised-by-agent](./assets/Issue-raised-by-agent.png)

### Human Override & Feedback Agent Response:

![Feedback-agent](./assets/Feedback-agent.png)


  





