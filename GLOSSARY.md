# Lark dispatch work

Terms for work requested and reviewed by the owner through Lark.

## Language

**Owner**:
The person who gives Chief instructions and decides whether a proposed task may start and whether its result is accepted.

**Chief**:
The single agent the Owner instructs. Chief plans and coordinates Specialist work and presents verified results to the Owner.

**Specialist**:
An agent responsible for one kind of work within an assigned project and approved scope.

**Verifier**:
An agent independent of the Specialist that evaluates the result against the agreed acceptance criteria and cites evidence for its verdict.

**Task plan**:
The Owner-reviewed scope, goal, permissions, and acceptance criteria for work Chief may coordinate.

**Plan revision**:
One numbered version of a Task plan, such as `P12-r2`. The Owner's start approval and result decision always name one Plan revision.
_Avoid_: Plan version, draft

**Subtask**:
A bounded part of a Task plan assigned to one Specialist in one project.

**Evidence package**:
The reviewable record of what a Specialist did, what the Verifier checked, and the basis for its verdict.

**Verdict**:
The Verifier's conclusion on one Subtask: `pass`, `fail`, or `unverifiable`, with cited evidence.
_Avoid_: Review result, check status

**Correction round**:
One Chief-requested attempt by a Specialist to fix a Subtask after a `fail` or `unverifiable` Verdict, within the approved Task plan. Each Subtask has at most two between Owner decisions.
_Avoid_: Retry, fix loop

**Scope expansion**:
Work a Subtask would need outside its approved repository, actions, tools, or credentials. It ends the Subtask as failed; continuing requires a new Plan revision.
_Avoid_: Scope creep, overreach

**Revision request**:
The Owner's request to change a verified Task plan's result. It is separate from a Correction round, which Chief requests before the Owner sees the result.

**Degraded independence**:
The state of a Verdict produced by a Verifier on the same model family as the Specialist, because no other family was available.

**Result acceptance**:
The Owner's decision on a completed, verified Task plan as a whole. It is separate from permission to start that work.

**Mac-off operation**:
Chief can receive a new instruction, continue previously approved work, and present its result for the Owner's review while the Owner's Mac is powered off.
