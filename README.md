# Atomic-dev-agents

## 1. Ci Triage Agent

Whenever a CI pipeline fails it goes through the error logs and tries to solve the issue through minimal actions or escalates the issue to a human.

## Features 

### 1. Context and log management:
Keeps only the last 20K chars of the logs by default and fetches more logs if needed by the agent for a better understanding of the issue.

### 2. Minimal actions:
If the issue can be resolved through minimal actions like retry, retry(backoff), clear(cache), rerun, rerun(quarantine) the agent tries to solve the issue itself through these actions.

### 3. Goes through prev patterns:
It goes through prev CI failure patterns and calculates a confidence level score that the current issue matches with a prev pattern. Accordingly if a minimal action exists the agent itself tries to resolve the issue by taking the prev pattern into ref. Else it goes through the prev action taken by the human and escalates the issue to the human.

### 4. Escalates issue to human:
If the issue can't be resolved by minimal actions by the agent itself then it goes through the error logs to understand and finds the root cause for the issue. It notifies the human with a suggested fix by raising an issue (for manual push) / comments on the pr. If it matches a prev pattern it includes the prev action taken by the human to resolve the issue.

### 5. Feedback loop:
If the human takes a new action different from the suggested fix then he can comment on the pr / issue and the agent adds the new action to the prev pattern.

![CI Triage agent](./assets/CI-triage-agent.png)





