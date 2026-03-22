Execution Spec
Goal: {goal}
Task: {task}
Task Source:
- Derive tasks from the user's core goal by decomposing it into concrete, necessary, and deliverable steps.
- Add practical follow-up work based on best practices when it materially improves the requested outcome.
- Keep boundaries modular and dependency-aware so each task has a clear, single responsibility.
- Define explicit acceptance criteria and validation methods for each task.
Constraints:
- Preserve explicit user constraints and existing project conventions.
- If details are missing, proceed with the safest minimal assumption and record it.
Acceptance Criteria:
- Implement the requested behavior end-to-end.
- Add or update automated tests for changed behavior.
- Run relevant validation commands and report outcomes.
Final Response Format:
- Summary of what was changed
- Files changed
- Tests and command results
- Remaining risks or follow-up work
