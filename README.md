# lark-agent-dispatch

![A chat bubble, a barrier with an approve button, and three paths to agents](docs/banner.png)

A private Lark bot that answers questions through an LLM gateway and starts coding agents only after you approve the request.

You send a task from your phone. The bot queues it and shows you the request ID. Nothing runs until you reply `ยืนยัน <id>` (approve) from the same account. The agent then works in its own git worktree and stops before any merge, deploy, or server change. When it finishes, the bot sends you a short, filtered summary.

Portfolio: https://suphanut.pages.dev

## Why it exists

A coding agent that starts from a chat message is useful, and also risky. A typo, a forwarded message, or a second person in the chat could start real work. This bot keeps two decisions apart:

- **Asking** for work creates a request in `pending_review`. It starts nothing.
- **Approving** the request is a second message from the same Lark Open ID, in a private chat, naming the request ID.

The agent's final answer passes a filter before it reaches Lark. If the answer contains something that looks like a credential, an email address, a phone number, or a 13-digit ID number, the bot withholds it and tells you to read the result in the worktree.

## How it works

```mermaid
flowchart LR
	L[Lark private chat] --> W[direct_bot.js: Lark WebSocket SDK]
	W --> P[Check owner Open ID and private chat]
	P -->|ask| M[LLM gateway]
	P -->|task| Q[SQLite: pending_review]
	Q -->|approve, from the same owner| A[approved]
	A --> R[Dispatch to an Orca worktree]
	R --> O[Coding agent]
	O --> C[Completion check, once a minute]
	C -->|filtered summary| L
	M --> L
```

| Part | File | Job |
| --- | --- | --- |
| Lark bot | `direct_bot.js` | Receives private messages over the Lark WebSocket SDK and sends replies. |
| Message parser | `n8n/parse_lark_event.js` | Accepts only text from the owner in a private chat, and turns it into one action. |
| Review queue | `src/lark_dispatch/direct_backend.py` | Stores requests, approvals, and notifications in SQLite. Deduplicates message IDs. |
| Dispatcher | `src/lark_dispatch/runner.py` | Checks the allowlist and approval, writes a task file, and starts the agent with `orca worktree create`. |
| Output filter | `src/lark_dispatch/sensitive.py` | Blocks summaries that look like they contain secrets or personal data. |
| Chief mode (draft) | `src/lark_dispatch/chief_*.py` | A plan, verify, and accept state machine for multi-agent work. See [the spec](specs/lark-chief-specialist-orchestration.md). |
| n8n draft | `n8n/lark_dispatch_workflow.json` | An inactive n8n version of the same flow. It is optional. |

The bot expects these commands in Thai, because the original user writes in Thai. Type the Thai word exactly as shown:

| Command | Meaning | Effect |
| --- | --- | --- |
| `ถาม <question>` | ask | Sends the question to the LLM. Creates no task. |
| `งาน <repo> <inspect\|draft> <task>` | task | Queues a request for review. Starts nothing. |
| `ยืนยัน <id>` | approve | Starts the reviewed request. |
| `ปฏิเสธ <id>` | decline | Declines the request. |
| `สถานะ <id>` | status | Shows the request state. |

## Run it

You need Node.js 22, Python 3.9 or later, a Lark custom app with bot and WebSocket event access, an OpenAI-compatible chat endpoint such as LiteLLM, and the Orca CLI (`orca`) for dispatch.

1. Install the Node dependency:

	```sh
	npm ci
	```

2. Run the tests. They use test doubles for Lark, the LLM, and Orca, so they need no accounts:

	```sh
	npm test
	PYTHONPATH=src python3 -m unittest discover -s tests
	```

3. Create an owner-only secrets file outside the repository:

	```sh
	mkdir -p ~/.config/lark-dispatch
	printf 'LARK_APP_ID=cli_...\nLARK_APP_SECRET=...\nLITELLM_API_KEY=sk-...\n' > ~/.config/lark-dispatch/bot.env
	chmod 600 ~/.config/lark-dispatch/bot.env
	```

	The bot refuses to start if other users can read this file.

4. Copy `.env.example` to `.env`. Set `LARK_DISPATCH_DIRECT_SECRETS_FILE`, `LLM_CHAT_URL`, and `LLM_MODEL`.
5. Find your Lark Open ID:

	```sh
	npm run enroll:owner
	```

	The script prints a one-time code (the prompt is in Thai). Send `ผูก <code>` (bind) to the bot in a private chat. The script prints your Open ID.

6. Set `LARK_DISPATCH_ALLOWED_OPEN_ID` in `.env` to that Open ID.
7. List the repositories that agents may work in. Edit `repos.json`, and edit the same names in the `งาน` (task) pattern in `n8n/parse_lark_event.js`.
8. Start the bot:

	```sh
	npm run start:direct
	```

To run the bot at login on macOS, fill in `launchd/com.example.lark-agent-dispatch.plist` and copy it to `~/Library/LaunchAgents/`.

## Example

The values below are made up.

```text
You:  งาน web-app inspect find why the login test is flaky
Bot:  คำขอ om_0000000001 รอตรวจ: web-app / inspect
      ส่ง “ยืนยัน om_0000000001” เพื่อเริ่ม หรือ “ปฏิเสธ om_0000000001”
You:  ยืนยัน om_0000000001
Bot:  คำขอ om_0000000001: dispatched
      Worktree: /srv/worktrees/lark-3f2a1b9c0d4e
...
Bot:  คำขอ om_0000000001: agent จบรอบแล้ว
      The test depends on wall-clock time. A draft fix is in the worktree.
      Worktree: /srv/worktrees/lark-3f2a1b9c0d4e
```

The bot replies in Thai. Its replies above mean:

| Literal text | English |
| --- | --- |
| `คำขอ om_0000000001 รอตรวจ: web-app / inspect` | Request om_0000000001 is waiting for review: web-app / inspect |
| `ส่ง “ยืนยัน om_0000000001” เพื่อเริ่ม หรือ “ปฏิเสธ om_0000000001”` | Send `ยืนยัน om_0000000001` to start, or `ปฏิเสธ om_0000000001` to decline |
| `คำขอ om_0000000001: dispatched` | Request om_0000000001: dispatched |
| `คำขอ om_0000000001: agent จบรอบแล้ว` | Request om_0000000001: the agent finished its run |

## Limits

- One owner only. The bot ignores every other sender and every group chat.
- Agents may only `inspect` or `draft`. The task prompt tells the agent to stop before a merge, deploy, server access, or GPU job. The prompt is an instruction, not a sandbox. Use repository hooks and permissions to enforce these limits.
- The output filter matches patterns. It does not detect personal names.
- A crash between the Lark send and the local acknowledgement can send the same notification twice.
- Chief mode and the n8n workflow are drafts. The default runtime is `legacy`, the direct bot.
- The repository allowlist lives in two places: `repos.json` and the parser pattern.

## Licence

[MIT](LICENSE)
