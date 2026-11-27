# Lark Chief, specialist agents, independent verification, and Mac-off operation

- **Status:** Synthesized from decisions confirmed by the Owner on 2026-10-28; revised the same day with the Owner's decisions on verification units, revisions, agent runtimes, and Verifier independence. Published for the Owner's review. Publication does not authorize implementation, server access, credential movement, or deployment.
- **Scope:** The Lark dispatch personal harness and its approved repository integrations.
- **Glossary:** [Lark dispatch work](../GLOSSARY.md)
- **Decisions:** [Lark as Chief entry point](../docs/adr/0001-use-lark-chief-in-existing-harness.md), [independent verification](../docs/adr/0002-independent-verification-before-owner-review.md), [Claude Code makers and Codex checkers](../docs/adr/0003-claude-code-specialists-codex-verifiers.md), [plan approval starts `/implement`](../docs/adr/0004-plan-approval-starts-implement.md)

## Problem Statement

The Owner currently uses one private Lark bot to ask a self-hosted model questions and to approve an `inspect` or `draft` request for one Codex agent in an Orca worktree. The bot, task database, dispatch, and completion check run on the Owner's Mac. Turning that Mac off stops new Lark requests and the review loop. Agent completion is reported without an independent check or a mobile-accessible evidence package. The Owner wants to direct one Chief, have it coordinate existing project specialists and relevant research skills, and review verified work from Lark mobile while the Mac is powered off.

## Solution

Keep the existing owner-only Lark app as Chief's conversation entry point. A persistent, approved runtime receives new instructions, stores task state, coordinates specialists in isolated Orca workspaces, and returns results to the Owner's Lark mobile chat. Before any agent task starts, Chief presents a Task plan with its repositories, goal, permissions, subtasks, and acceptance criteria for the Owner to approve. Chief may then delegate within that approved scope. Each Subtask belongs to one repository and one Specialist whose skills, plugins, credentials, and tools are explicitly allowed for that role and repository. Existing project roles and gates take precedence over new roles.

After a Specialist finishes a Subtask, a separate Verifier from a different model family checks that Subtask and produces a pass, fail, or unverifiable verdict with evidence. A Subtask that depends on another starts only after the other passes. Chief may request at most two correction rounds per Subtask within the approved scope. Chief sends a concise result and private, mobile-accessible Evidence package to the Owner. The Owner then explicitly accepts the whole Task plan, requests revision, or rejects it. Ordinary question answering remains immediate and does not enter the task workflow.

The actual always-on host is selected only after an approved, bounded preflight establishes the permitted network paths, identities, repository access, runtime capability, and operating rules. A dedicated approved host or VM is the first candidate. The shared GPU node remains the LiteLLM inference endpoint; hosting a new service there is a separate change. An existing production n8n deployment is not assumed to be a general Chief host. The chosen host must support new Lark commands, continued approved work, and delivery of reviewable results while the Owner's Mac is off.

## User Stories

1. As the Owner, I want to give instructions to one Chief in Lark, so that I have one place to direct work.
2. As the Owner, I want to use the existing private bot, so that my current conversation and identity check remain the entry point.
3. As the Owner, I want to ask an ordinary question and receive an immediate answer, so that simple conversation does not require a task approval cycle.
4. As the Owner, I want Chief to explain its proposed Task plan before work starts, so that I can review the goal, repositories, actions, permissions, and finish line.
5. As the Owner, I want to approve or decline the Task plan in Lark, so that no Specialist starts from an unreviewed request.
6. As the Owner, I want Chief to delegate approved subtasks without asking me again for every internal handoff, so that work progresses within the scope I approved.
7. As the Owner, I want Chief to stop and ask for a new decision when a task expands beyond its approved scope, so that approval remains meaningful.
8. As the Owner, I want one Subtask to address one repository, so that ownership and repository rules remain clear.
9. As the Owner, I want a cross-repository Task plan to show dependencies and handoff points, so that I can understand the order of work before approving it.
10. As the Owner, I want `inspect`, `draft`, and code-change tasks, so that Chief can handle the three agreed kinds of work.
11. As the Owner, I want code-change results isolated in reviewable workspaces, so that I can examine changes before any release action.
12. As the Owner, I want Chief to reuse the existing specialists and skills in each project, so that their established practices and checks are preserved.
13. As the Owner, I want a Research Specialist to use skills relevant to its assigned project, so that investigations are suited to the question.
14. As the Owner, I want research answers to cite their sources, so that I can inspect the basis of a conclusion.
15. As the Owner, I want internal information kept out of public web queries, so that research does not disclose project material.
16. As the Owner, I want each Specialist's tools, plugins, repositories, and credentials explicitly limited, so that its access matches its approved job.
17. As the Owner, I want any proposed new Lark space, shared-document edit, message to another person, or permission expansion to be reviewed as a named task, so that the bot does not silently broaden its reach.
18. As the Owner, I want Chief to be the only command recipient in the first release, so that control is unambiguous even if specialist identities appear in results.
19. As the Owner, I want to see which Specialist produced a result and which Verifier checked it, so that responsibility is visible.
20. As the Owner, I want a Verifier that is independent of the Specialist's run and context, so that the result is not accepted solely on the maker's claim.
21. As the Owner, I want the Verifier to compare changes with the Task plan's acceptance criteria, repository rules, tests, diff, and permission boundaries, so that the check covers the actual work.
22. As the Owner, I want the Verifier to say `pass`, `fail`, or `unverifiable` and cite evidence, so that uncertainty is explicit.
23. As the Owner, I want an unverified or failed result to remain open, so that Chief cannot present it as completed work.
24. As the Owner, I want Chief to allow at most two correction rounds per Subtask within the approved scope, so that failures do not cause an unbounded agent loop and one difficult Subtask does not exhaust the budget of the others.
25. As the Owner, I want the reason and evidence when correction does not resolve a failure, so that I can decide what to do next.
26. As the Owner, I want a concise result in Lark with a private Evidence package I can open on mobile, so that I can review work without opening my Mac.
27. As the Owner, I want the Evidence package to include changes, executed checks and their outputs, Verifier findings, unresolved limits, and the relevant work identity, so that I can judge the result.
28. As the Owner, I want evidence screened for credentials and personal data before delivery, so that review messages do not expose sensitive material.
29. As the Owner, I want to accept, request a revision, or reject a result separately from my earlier start approval, so that starting work never implies accepting its output.
30. As the Owner, I want to query the current state of a Task plan from Lark, so that I can see pending decisions, active work, verification, and review state.
31. As the Owner, I want Chief to receive new Lark instructions while my Mac is powered off, so that I can initiate work from mobile.
32. As the Owner, I want already approved work to continue while my Mac is powered off, so that tasks are not tied to my desktop uptime.
33. As the Owner, I want results and review requests delivered to Lark mobile while my Mac is powered off, so that I can complete the review loop remotely.
34. As the Owner, I want task state recovered after a service restart without duplicate dispatch or duplicate approval, so that an outage does not create unintended work.
35. As the Owner, I want clear failure status when Lark, LiteLLM, Orca, a repository, or the worker is unavailable, so that I do not mistake silence for completion.
36. As the Owner, I want at most one file-changing task active per repository, so that concurrent specialists do not overwrite one another.
37. As the Owner, I want work on a shared GPU node serialized under its existing rules, so that Chief does not bypass its approval or safety boundaries.
38. As the Owner, I want only Lark-requested task data and evidence retained, so that this harness does not become a general collection of project data.
39. As the Owner, I want task data and evidence removed 90 days after my final decision, so that the system has a defined retention limit.
40. As the Owner, I want the host chosen after the permitted Lark, model, Git, evidence, and runtime paths are verified, so that Mac-off operation is based on a viable and approved placement.
41. As the Owner, I want a revision request that stays within the approved scope to proceed without a new start approval, so that I am not asked to re-approve work I have just described.
42. As the Owner, I want to accept or reject a Task plan as a whole, so that acceptance always means every approved Subtask passed.
43. As the Owner, I want to be told when a Verifier ran on the same model family as the Specialist, so that I can weigh a result with reduced independence.
44. As the Owner, I want an instruction that contains personal data or credentials to be refused before it leaves the harness, so that external agent services never receive it.
45. As the Owner, I want a code-change plan to state that it starts a repository's `/implement` workflow, so that my approval is the human act that workflow requires.
46. As the Owner, I want my approval to name the exact plan revision I read, so that a plan changed after I read it cannot start on my earlier approval.
47. As the Owner, I want to cancel a plan from Lark at any point before my final decision, so that I can stop work I no longer want.
48. As the Owner, I want to be messaged only when a plan needs my decision or work is blocked, so that decisions are not buried in progress updates.

## Implementation Decisions

1. Grok Bot and GPT Dots are coordination references. This feature extends the existing Lark harness; it does not create agents in either product.
2. Chief remains owner-only. The first release accepts commands in the Owner's private DM. A multi-agent group chat is a later, separate scope; if introduced, only Chief receives commands.
3. The existing direct Lark connection is the starting ingress pattern. Its host must be independent of the Owner's Mac and comply with the chosen environment's network policy. Cutover permits only one active event consumer for the app, with a recoverable rollback plan.
4. Host selection is a gated decision. A bounded, approved preflight checks outbound Lark access, permitted LiteLLM access, Git/repository paths, Orca runtime and agent tooling, mobile evidence access, service identity, secret storage, and restart behavior. No endpoint probing, credential retry, tunnel, firewall adjustment, or server access is implied by this specification.
5. A dedicated approved always-on host or VM is the preferred candidate. A Chief hosted on a shared GPU node requires a separate plan and approval. Existing production n8n workflows and credentials are not repurposed by default.
6. The runtime owns durable task state and can reconcile it with Orca after restart. Repository paths are mapped for the selected host; Mac absolute paths are not copied as-is.
7. A Task plan records the Owner, request identity, goal, task kind, allowed repositories, allowed actions and tools, acceptance criteria, ordered Subtasks, and approval decision. Chief cannot dispatch an unapproved plan.
8. Chief can create and route Subtasks only within that plan. Each Subtask has one repository, one Specialist role, an allowed capability set, and a traceable result.
9. A project-aware specialist registry maps capabilities to existing roles and skills first. Its initial capabilities are research, code implementation, documentation, project operations, and independent verification; a project can use a more focused existing role. A role is added only when the existing inventory lacks that capability. The Research Specialist uses project-appropriate research skills, approved local sources, and public web sources with citations, without placing internal content in public queries.
10. Tool and plugin access is enforced by the execution boundary and credential placement as well as instructions. A Specialist receives only the repositories, tools, and credentials needed for its Subtask. Chief cannot grant itself or another agent a new permission. Host credentials are provisioned and rotated under the selected environment's rules, never copied into a task prompt or evidence.
11. Workspaces and agent runs are isolated and identified in the task record. One file-changing Subtask may be active per repository. Shared GPU-node work follows its single-lane and human-approval rules regardless of Chief's plan approval.
12. The current task modes expand from `inspect` and `draft` to include reviewable code changes. A code-change task does not automatically merge, push, deploy, call production APIs, change server state, or alter GPU workloads. Each repository's stronger gate controls those actions.
13. The Verifier runs independently from the producing Specialist. It verifies one Subtask at a time. Its verdict is `pass`, `fail`, or `unverifiable`; it cites observed checks and work artifacts. The Specialist's own statement is not proof of a check. A Subtask that depends on another Subtask starts only after the other has a `pass` verdict.
14. Chief may ask for at most two correction rounds per Subtask within the original approval. A broader fix needs a revised Task plan and Owner decision. Authentication or network retries never become correction rounds and remain subject to each environment's security rules. Each correction round starts a new Specialist run on the same branch with the Verifier's findings passed in full, followed by a new Verifier run on the latest commit. No round resumes an earlier agent session.
15. A passed verdict moves the Subtask toward Owner review; it does not accept the result. The Task plan reaches Owner review when every Subtask is `passed`, `failed`, `unverifiable`, or `skipped`. A failed or unverifiable verdict remains open and is reported with evidence after the bounded correction policy.
16. Owner commands distinguish start approval from result acceptance, revision request, and rejection. Each transition checks the same Owner identity and the current task state; repeated Lark events cannot advance a task twice. Result acceptance and rejection apply to the whole Task plan. To keep only part of a plan's work, the Owner requests a revised plan that removes the unwanted Subtasks and approves that revision. Every Owner decision names a Plan revision such as `P12-r2`. Any change to a plan's repositories, actions, permissions, acceptance criteria, or Subtasks creates a new revision; an in-scope revision request does not. A command naming a superseded revision is refused with the current revision. When the Owner approves a new revision, a Subtask that passed and whose repository, title, acceptance criteria, and dependencies are unchanged keeps its Verdict and is not run again.
17. The mobile Lark response gives a short status, Specialist and Verifier identities, verdict, change summary, test outcome, limitations, and access to the private Evidence package. The full evidence must open from Lark mobile without relying on the Owner's Mac or a public Orca artifact link. Delivery follows Decision 44.
18. Evidence captures the plan and approval identity, work identity, changed files or diff reference, commands actually run with bounded outputs, verifier findings, and unresolved risks. Credentials, personal identifiers, and unnecessary document content are filtered before delivery. Raw secrets are never stored in task records.
19. Durable storage contains only Lark-requested task metadata, deduplication IDs, decisions, audit events, and evidence references. A regular database suffices initially; vector storage is added only if a demonstrated semantic-retrieval need exists. Data and evidence expire 90 days after the Owner's final decision, subject to any required incident evidence hold. The final decision is the Task plan's entry into `accepted`, `rejected`, `declined`, `cancelled`, or `expired`.
20. Queue claims, delivery acknowledgements, and restart reconciliation are idempotent. If a dispatch or delivery outcome is uncertain, Chief reports the uncertainty and reconciles the existing task before doing anything again. Every dispatcher event carries an event ID, and a Verdict names the correction round it judges; a repeated event or a Verdict for another round changes nothing.
21. Question answering continues through the configured LiteLLM model. A model outage yields an explicit unavailable response; it cannot fabricate an agent result or approval. Existing key limits and model route are validated during preflight before concurrency is raised.
22. Failure reporting uses the Subtask states in [Task states](#task-states). `waiting` is normal queueing for a prerequisite Subtask or the repository's single writer slot and proceeds automatically. `blocked` means Lark, LiteLLM, Orca, or a repository is unavailable, or a security control blocked the work; it never retries by itself and resumes only on the Owner's `ทำต่อ` command. `needs_review` means a dispatch, agent, or delivery outcome is uncertain; Chief first reconciles it with Orca and reports to the Owner only when reconciliation cannot settle it. A task is not called complete solely because an agent process ended.
23. A revision request within the approved Task plan's repositories, actions, permissions, and acceptance criteria reuses the original start approval. A revision outside that scope requires a revised Task plan and a new Owner decision. Each revision gives the affected Subtasks a new budget of two correction rounds.
24. Chief and Specialists run as Claude Code agents so that each repository's agents, skills, and hooks apply. Verifiers run as Codex agents and read the repository's verification skill files, such as `verify-gate` or `verify-change`, as checklists. See [ADR-0003](../docs/adr/0003-claude-code-specialists-codex-verifiers.md).
25. When the Verifier's model family is unavailable, Chief may run the Verifier in a new session on the Specialist's model family. The Evidence package and the Lark result then state that independence was degraded. A degraded check is never reported as a fully independent one.
26. Chief may read repositories to plan, write only harness task state and evidence, and start work through Orca. It cannot edit repository files, change a Specialist's work, or act as a Verifier. These limits are enforced by Chief's tool permissions, not only by its prompt.
27. Before an Owner instruction reaches Chief or any external agent service, the harness screens it with the existing sensitive-content filter for credentials, email addresses, phone numbers, and 13-digit identifiers. A match is refused with a request to restate the instruction without real data, and nothing is dispatched. The filter does not detect personal names; this is an accepted limitation. `ถาม` questions go only to the internal LiteLLM route and are not screened.
28. For `draft` and code-change Subtasks, the Specialist commits its work on the worktree branch and does not push. For `inspect` Subtasks, the Specialist writes its report as a file in the task's evidence directory. The commit SHA or report file is the work identity in the Evidence package.
29. The Verifier works in its own worktree created from the Specialist's commit. It may run checks and create temporary files there. It cannot modify the Specialist's worktree, commit, or push. Its inputs are the Task plan, the Subtask's acceptance criteria, the commit SHA or report file, and the repository's rules and verification checklist. It does not receive the Specialist's summary or conversation.
30. In a repository whose `implement` skill disables model invocation (currently `api-service` and `data-pipeline`), a code-change Subtask is allowed only after that repository records that an Owner-approved Task plan naming `/implement <ticket>` counts as the human invocation its rules require. Chief then sends `/implement <ticket>` as the Specialist's first input. Until a repository records that rule, Chief offers only `inspect` and `draft` there. See [ADR-0004](../docs/adr/0004-plan-approval-starts-implement.md).
31. When a Subtask ends `failed` or `unverifiable`, independent Subtasks continue to their own verdicts and every Subtask that depends on it becomes `skipped` with that reason. The plan then reaches Owner review with all verdicts.
32. Chief messages the Owner when a plan reaches `awaiting_acceptance` and when any Subtask enters `blocked` or `needs_review` that reconciliation cannot settle. Other progress is available through `สถานะ`.
33. A plan in `awaiting_approval` for seven days becomes `expired`. A plan in `awaiting_acceptance` does not expire; Chief reminds the Owner every seven days.
34. The Owner can cancel a plan in any non-final state. Cancellation stops every running agent of that plan and keeps its worktrees and evidence until the 90-day expiry.
35. Chief decides whether a revision request is within the approved revision's scope and tells the Owner which way it decided. When Chief is unsure, it treats the request as out of scope and drafts a new revision.
36. The first release uses typed Lark commands. Interactive card buttons need a separately reviewed Lark app change and must bind to the same Plan revision.
37. Every `งาน` instruction goes through Chief. The earlier `งาน <repo> <inspect|draft> <task>` form is removed when Chief is enabled.
38. Cutover from the current runtime happens only when no request is `pending_review`, `approved`, `dispatching`, or `dispatched`, and no `finished` or `needs_review` result is still deliverable but undelivered. A result the legacy notifier gave up on after three attempts, and a dispatch failure that the approval reply already reported, count as delivered. A legacy database error refuses cutover. Earlier records stay readable through `สถานะ` and are not converted to the new states, because they were never independently verified. They expire 90 days after their last update.
39. Scope expansion is detected from observable events: the Specialist's commit touches files outside the Subtask's repository; a push, merge, deploy, production API call, or server access is denied by permissions; the Specialist requests a credential or tool outside its capability set; the Specialist reports that the work needs a broader change; or the Verifier reports that the acceptance criteria need out-of-scope work. Any of these ends the Subtask as `failed` with reason `scope_expansion` without using a correction round. Its dependents become `skipped`, and the Owner continues through an out-of-scope Revision request. The first release does not declare allowed paths per Subtask.
40. At the 90-day expiry, the harness removes the plan's worktrees and evidence. It also deletes the branches of `rejected`, `declined`, `cancelled`, and `expired` plans. It keeps an `accepted` plan's branch that has not been pushed elsewhere until the Owner removes it, and lists those branches to the Owner seven days before expiry.
41. The legacy `memory` table and its `--search` command are removed at cutover, including existing rows. Task text lives only in Task plan records under the 90-day expiry.
42. At most three agent runs, Specialists and Verifiers together, are active across all plans. Further Subtasks stay `waiting`. The limit is configuration. ⚠️ Three is an unmeasured starting value; the host preflight measures capacity and account rate limits before it is raised.
43. If the preflight shows that Orca cannot run headless on the approved host, work stops and a new ADR decides the dispatch design from that evidence. No fallback dispatcher is designed in advance.
44. Chief delivers each result as an interactive card of at most 30 KB with status, Specialist and Verifier identities, Verdicts, test outcome, limitations, and the Plan revision, plus the full Evidence package as a file message of at most 30 MB. File upload needs the `im:resource:upload` scope, added through a separately reviewed Lark app change. The file format, Markdown or PDF, is chosen by opening both on Lark mobile during preflight. Messages and files delivered to the Owner's Lark chat follow Lark's retention, not this harness's 90-day expiry.
45. Every outbound Lark message carries a deterministic `uuid` built from the plan, revision, message kind, and sequence, such as `P12-r2-acceptance-1`. Lark sends a repeated `uuid` only once within one hour. A redelivery after that window is labelled as a repeat in its text. Failed sends retry with exponential backoff capped at 60 minutes and are never dropped.
## Task states

A Task plan revision `rN` moves through these states. `drafting` covers the minutes Chief needs to draft or judge, because a Lark reply must return within seconds.

| State | Next state | Trigger |
| --- | --- | --- |
| `drafting` | `awaiting_approval` (r1 or rN+1) | Chief finishes a draft for a new `งาน`, a pre-approval change, or an out-of-scope Revision request. |
| | `in_progress` (same rN) | Chief judges a Revision request in scope. Affected Subtasks restart with a new two-round budget. |
| | `cancelled` | Chief cannot produce a draft or judgment (reason `draft_failed`), or the Owner cancels. |
| `awaiting_approval` (rN) | `in_progress` | The Owner approves rN. |
| | `declined` | The Owner declines rN. |
| | `drafting` | The Owner requests a change to the draft, or Chief revises it. |
| | `expired` | Seven days pass without a decision. |
| | `cancelled` | The Owner cancels the plan. |
| `in_progress` | `awaiting_acceptance` | Every Subtask is `passed`, `failed`, `unverifiable`, or `skipped`. |
| | `cancelled` | The Owner cancels the plan. |
| `awaiting_acceptance` | `accepted` or `rejected` | The Owner accepts or rejects the result. |
| | `drafting` | The Owner sends a Revision request; Chief judges its scope. |
| | `cancelled` | The Owner cancels the plan. |

`accepted`, `rejected`, `declined`, `cancelled`, and `expired` are final decisions. A plan in `awaiting_acceptance` stays there when Chief sends a reminder.

A Subtask moves through these states. `passed`, `failed`, `unverifiable`, `skipped`, and `cancelled` are settled; every other Subtask state is live, and "any live state" below means one of those.

| State | Next state | Trigger |
| --- | --- | --- |
| `waiting` | `running` | Every prerequisite Subtask is `passed` and the repository has no active writer. |
| | `skipped` | A prerequisite Subtask is `failed`, `unverifiable`, or `skipped`. |
| `running` | `verifying` | The Specialist's commit or report file exists. |
| `verifying` | `passed` | The Verdict is `pass`. |
| | `correcting` (n+1) | The Verdict is `fail` or `unverifiable` and fewer than two correction rounds have run. |
| | `failed` or `unverifiable` | Two correction rounds have run. |
| `correcting` (n) | `verifying` | A new Specialist run has committed its fix. |
| Any live state | `blocked` | An external system is unavailable or a security control blocked the work. |
| `blocked` | `waiting`, `running`, `verifying`, `correcting`, or `needs_review` | The Owner's `ทำต่อ` returns it to the state it left. |
| `running`, `verifying`, `correcting` | `needs_review` | The outcome is uncertain. |
| | `failed` | Scope expansion (Decision 39). |
| `needs_review` | `running`, `verifying`, or `correcting` | Chief reconciles the outcome with Orca and finds the correct state. |
| | `needs_review` | Reconciliation cannot settle the outcome; Chief reports to the Owner. |
| Any live state | `cancelled` | The plan is cancelled. |
| `passed`, `failed`, `unverifiable`, `skipped` | `waiting` | An in-scope Revision request restarts this Subtask, or a Subtask it depends on, with a new two-round budget. |

## Owner commands

Commands are accepted only from the Owner in the private DM. A command used in the wrong state is refused with the current state.

| Command | Valid state | Effect |
| --- | --- | --- |
| `ถาม <question>` | Any | Answers through the LiteLLM gateway without creating a task. |
| `งาน <instruction>` | Any | Chief drafts a Task plan and replies with `P<n>-r1`. |
| `ยืนยัน P<n>-r<k>` | `awaiting_approval` | Approves that revision. |
| `ปฏิเสธ P<n>-r<k>` | `awaiting_approval` | Declines that revision. |
| `แก้ P<n>-r<k> <text>` | `awaiting_approval` or `awaiting_acceptance` | Requests a new draft before approval, or a Revision request after verification. |
| `รับงาน P<n>-r<k>` | `awaiting_acceptance` | Accepts the result. |
| `ไม่รับ P<n>-r<k>` | `awaiting_acceptance` | Rejects the result. |
| `ยกเลิก P<n>` | Any non-final state | Cancels the plan. |
| `ทำต่อ P<n>-S<m>` | Subtask `blocked` | Resumes that Subtask. |
| `สถานะ` or `สถานะ P<n>` | Any | Lists open plans, or shows one plan and its Subtasks. |

## Testing Decisions

1. Tests assert externally visible decisions, messages, task states, and work artifacts. They do not assert private helper structure or mirror the implementation.
2. The primary test seam is one synthetic owner Lark instruction through plan review, approval, Specialist dispatch, independent Verify, evidence delivery, and Owner result decision. Lark, LiteLLM, and Orca boundaries are controlled test doubles; durable task state is real within the test.
3. Reuse the existing owner-authentication and duplicate-message tests as prior art. Cover unauthorized senders, wrong chat type, duplicate event IDs, and repeated approvals.
4. Reuse existing runner tests as prior art for repo allowlisting and Orca dispatch. Cover task mode validation, per-repository capability limits, one writer per repo, and cross-repository plan ordering.
5. Reuse existing completion-notification tests as prior art. Cover send-before-ack, uncertain delivery, agent interruption, missing result, and sensitive-output filtering.
6. Verify that a Specialist's completion claim cannot produce a passed result without an independent Verifier record and evidence.
7. Verify pass, fail, and unverifiable verdicts, including exactly two bounded correction rounds and a stop on scope expansion or security block.
8. Verify restart from persisted states before dispatch, during work, during verification, and between Lark delivery and acknowledgement without duplicate work or false completion.
9. Verify 90-day expiry based on the Owner's final decision and ensure no unrelated project content or secret values are retained.
10. After an approved host exists, perform a live acceptance test with the Owner's Mac fully powered off: send a new command from Lark mobile, approve and complete an eligible task, receive evidence, and decide the result on mobile. Confirm the host and model remain within their approved network and operating rules.
11. Verify that a dependent Subtask does not start until its prerequisite passes, that each Subtask has its own two-round correction budget, and that an in-scope Owner revision resets that budget without a new start approval while an out-of-scope revision requires one.
12. Verify that acceptance and rejection apply only to a whole Task plan, and that partial acceptance is reachable only through an approved revised plan.
13. Verify that the Verifier's inputs exclude the Specialist's summary and conversation, that the Verifier cannot change the Specialist's worktree or push, and that a degraded same-family check is labelled in both evidence and the Lark result.
14. Verify that an instruction matching the sensitive-content filter is refused before any external agent call, and that Chief cannot write repository files.
15. Verify that a code-change Subtask in a repository without the recorded `/implement` rule is refused at plan time, and that an approved plan in a repository with the rule sends `/implement <ticket>` as the Specialist's first input.
16. Verify every transition in [Task states](#task-states) and that each command outside its valid state is refused with the current state.
17. Verify that a command naming a superseded Plan revision is refused, and that an in-scope revision request keeps the same revision while any plan change creates a new one.
18. Verify that a failed prerequisite skips its dependents while independent Subtasks finish, and that the Owner is messaged only on `awaiting_acceptance` and on unresolved `blocked` or `needs_review`.
19. Verify seven-day expiry of unapproved plans, seven-day reminders for unaccepted plans, and cancellation stopping running agents without deleting evidence.
20. Verify that `blocked` never resumes without `ทำต่อ`, and that `needs_review` is reconciled with Orca before the Owner is asked.
21. Verify that cutover refuses to start while a legacy request is in flight, and that legacy records remain readable without appearing as verified plans.
22. Verify each scope-expansion event ends the Subtask as `failed` with `scope_expansion`, skips its dependents, and uses no correction round.
23. Verify that the concurrency limit keeps extra Subtasks `waiting`, and that expiry removes worktrees and evidence while keeping unpushed branches of accepted plans.
24. Verify that a redelivery reuses the same `uuid` within one hour and is labelled as a repeat after it, and that the result card stays within 30 KB.
25. Verify that cutover removes the legacy `memory` table and search command.

## Out of Scope

- Adopting native Grok Bot or GPT Dots as the execution platform.
- Multi-agent group chat in the first release.
- A general-purpose memory of all project content, Qdrant by default, or copying project data unrelated to Lark tasks.
- Activating the inactive n8n draft or changing production n8n workflows merely to host Chief.
- Sending to other people, editing shared Lark documents, adding Lark permissions, or accessing new spaces without a separately reviewed task.
- Automatic merge, push, MR, deployment, production changes, server access, GPU work, or security-policy changes from an ordinary Task plan.
- Choosing or provisioning a host before the network, identity, policy, and operational preflight is reviewed.
- A public evidence link or evidence that requires the Owner's Mac to be on.

## Further Notes

- Current baseline: the direct bot runs on a Mac LaunchAgent, uses an owner-only Lark DM, stores requests in local SQLite, sends one approved `inspect` or `draft` task to a Codex Orca worktree, and forwards a bounded final agent message. It has no independent Verify or mobile Evidence package.
- Existing project roles and rules must be read at dispatch time. Each repository has its own approval and verification boundaries, and a shared GPU node keeps its own rules for every agent and automation that reaches it.
- The initial host preflight produces a reviewable decision record with candidate, allowed identities and paths, model and Git reachability, evidence-delivery method, operating cost, and unresolved security constraints. It also confirms that `orca serve` runs the headless runtime on the candidate host, that Orca can start both Claude Code and Codex agents there, that an Orca `--prompt` of `/implement` runs that skill, which evidence file format opens well on Lark mobile, and the host's capacity for concurrent agent runs. On 2026-10-28, a scratch-repository test showed that `claude -p "/probe"` ran a skill with `disable-model-invocation: true`, while a plain-language request to use it was refused. Orca's help does not say how `--prompt` reaches the agent, so the Orca path is unverified. Selection and deployment require their own approved plan. This specification's `ready-for-agent` label is not that approval.
- The full synthetic workflow is the highest-value test seam. The Owner confirmed that it should be paired with a real Mac-off mobile acceptance test after a host has been selected and approved.
