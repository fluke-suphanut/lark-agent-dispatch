# lark-agent-dispatch

> A private Lark bot that answers questions through an LLM gateway and starts coding agents only after you approve the request.

## Overview

You send a task from your phone. The bot queues it and shows you the request ID. Nothing runs until you reply `ยืนยัน <id>` (approve) from the same account. The agent then works in its own git worktree and stops before any merge, deploy, or server change. When it finishes, the bot sends you a short, filtered summary.

## Objectives

A coding agent that starts from a chat message is useful, and also risky. A typo, a forwarded message, or a second person in the chat could start real work. This bot keeps two decisions apart:

- **Asking** for work creates a request in `pending_review`. It starts nothing.
- **Approving** the request is a second message from the same Lark Open ID, in a private chat, naming the request ID.

The agent's final answer passes a filter before it reaches Lark. If the answer contains something that looks like a credential, an email address, a phone number, or a 13-digit ID number, the bot withholds it and tells you to read the result in the worktree.

## Key Features

- One owner, private chat only. Every other sender and every group chat is ignored.
- Questions go to an OpenAI-compatible chat endpoint and create no task.
- Tasks wait in `pending_review` until the owner approves them by request ID.
- Each approved task runs in its own Orca worktree, limited to `inspect` or `draft` work in allowlisted repositories.
- A completion check runs once a minute and sends a filtered summary back to Lark.
- Duplicate Lark message IDs are ignored.

The bot expects these commands in Thai, because the original user writes in Thai. Type the Thai word exactly as shown:

| Command | Meaning | Effect |
| --- | --- | --- |
| `ถาม <question>` | ask | Sends the question to the LLM. Creates no task. |
| `งาน <repo> <inspect\|draft> <task>` | task | Queues a request for review. Starts nothing. |
| `ยืนยัน <id>` | approve | Starts the reviewed request. |
| `ปฏิเสธ <id>` | decline | Declines the request. |
| `สถานะ <id>` | status | Shows the request state. |

Any other text gets a help reply that lists these commands.

## Architecture

| Part | File | Job |
| --- | --- | --- |
| Lark bot | `direct_bot.js` | Receives private messages over the Lark WebSocket SDK and sends replies. |
| Message parser | `n8n/parse_lark_event.js` | Accepts only text from the owner in a private chat, and turns it into one action. |
| Review queue | `src/lark_dispatch/direct_backend.py` | Stores requests, approvals, and notifications in SQLite. Deduplicates message IDs. |
| Dispatcher | `src/lark_dispatch/runner.py` | Checks the allowlist and approval, writes a task file, and starts the agent with `orca worktree create`. |
| Output filter | `src/lark_dispatch/sensitive.py` | Blocks summaries that look like they contain secrets or personal data. |
| Chief mode (draft) | `src/lark_dispatch/chief_*.py` | A plan, verify, and accept state machine for multi-agent work. See [the spec](specs/lark-chief-specialist-orchestration.md). |
| n8n draft | `n8n/lark_dispatch_workflow.json` | An inactive n8n version of the same flow. It is optional. |
| Owner enrollment | `owner_enroll.js` | Prints the owner's Lark Open ID after a one-time code exchange. |

`direct_bot.js` calls the Python side as a child process (`python3 -m lark_dispatch.direct_backend`) and exchanges one JSON request and response per call. `LARK_DISPATCH_RUNTIME` picks the runtime: `legacy` (the default, the direct bot) or `chief`.

## System Workflow

```text
Lark private chat
  -> direct_bot.js (Lark WebSocket SDK)
  -> check owner Open ID and private chat
       ask  -> LLM gateway -> reply to Lark
       task -> SQLite: pending_review
                 -> approve, from the same owner -> approved
                 -> dispatch to an Orca worktree -> coding agent
                 -> completion check, once a minute
                 -> filtered summary -> Lark
```

1. The bot receives a text message and the parser checks the sender's Open ID and the chat type.
2. A `ถาม` (ask) message creates no request. The bot sends the question to `LLM_CHAT_URL` and replies with the answer.
3. A `งาน` (task) message creates a request in `pending_review` with the Lark message ID as the request ID.
4. `ยืนยัน <id>` (approve) moves the request to `approved`, and the bot dispatches it. The dispatcher writes a task file to `state/tasks/<id>.md` and runs `orca worktree create` with the Codex agent.
5. Once a minute, the bot asks Orca for the state of each dispatched worktree. When the agent is done, the summary passes the output filter and the bot sends it to Lark.

## Tech Stack

- Node.js 22 or later, with `@larksuiteoapi/node-sdk` 1.76.0
- Python 3.9 or later, standard library only (SQLite through `sqlite3`)
- An OpenAI-compatible chat endpoint, such as LiteLLM
- Orca CLI (`orca`), which starts the Codex agent in a worktree
- n8n (optional, for the draft workflow)

## Quick Start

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

## Configuration

`.env` holds only paths and IDs. Secrets stay in the separate owner-only file.

| Name | Used by | Purpose |
| --- | --- | --- |
| `LARK_DISPATCH_DIRECT_SECRETS_FILE` | bot, enrollment | Path to the owner-only secrets file. |
| `LARK_DISPATCH_ALLOWED_OPEN_ID` | bot, backend, runner | The owner's Lark Open ID (starts with `ou_`). |
| `LARK_DISPATCH_RUNTIME` | bot | `legacy` (default) or `chief`. |
| `LLM_CHAT_URL` | bot | Chat completions URL. Default `http://localhost:4000/v1/chat/completions`. |
| `LLM_MODEL` | bot | Model name. Default `local-model`. |
| `LARK_DISPATCH_REPOS_FILE` | backend, runner | Repository allowlist. Default `repos.json`. |
| `LARK_DISPATCH_STATE_DIR` | backend, runner | Folder for the SQLite files and task files. Default `state`. |
| `LARK_DISPATCH_ORCA_BIN` | backend, runner | Orca command. Default `orca`. |
| `LARK_DISPATCH_PYTHON` | bot | Python command for the backend. Default `python3`. |
| `LARK_DISPATCH_N8N_SECRETS_FILE` | n8n runner | Owner-only file with `N8N_URL` and `N8N_API_KEY`. |
| `LARK_DISPATCH_N8N_URL`, `LARK_DISPATCH_N8N_API_KEY` | n8n runner | Override the values in the n8n secrets file. |
| `LARK_DISPATCH_TABLE_ID` | n8n runner | The n8n data table ID. |

The bot secrets file holds `LARK_APP_ID` (starts with `cli_`), `LARK_APP_SECRET` and `LITELLM_API_KEY` (starts with `sk-`).

`repos.json` maps each repository name to an absolute path. The shipped file lists example names and paths.

## Usage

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

The optional n8n runner has its own command, `lark-dispatch-runner` (`python -m lark_dispatch.runner`). It polls the n8n data table once for approved requests and dispatches them. `--search TEXT` searches the local task memory.

## Project Structure

The main files and folders:

```text
direct_bot.js                    Lark bot (default runtime)
owner_enroll.js                  Prints the owner's Open ID
src/lark_dispatch/               Python backend: review queue, dispatcher, filter, Chief mode
n8n/                             Message parser and the draft n8n workflow
launchd/                         macOS launch agent template
repos.json                       Repository allowlist (example paths)
specs/                           Chief mode spec
docs/adr/                        Architecture decision records
GLOSSARY.md                      Terms for Chief mode
tests/                           Node and Python tests
.env.example                     Example settings (no secrets)
```

## Testing & Evaluation

Run both test suites (see Quick Start). They use test doubles for Lark, the LLM, and Orca, so they need no accounts.

- `npm test` runs the Node tests in `tests/*.test.js` (bot, message parser, n8n workflow).
- `PYTHONPATH=src python3 -m unittest discover -s tests` runs the Python tests in `tests/test_*.py` (backend, runner, config, Chief mode, and the tables in the spec).

The repository has no CI configuration.

## Deployment

The bot runs on your own machine. To run the bot at login on macOS, fill in `launchd/com.example.lark-agent-dispatch.plist` and copy it to `~/Library/LaunchAgents/`. The template asks you to replace `REPO_DIR` and `NODE_BIN` with absolute paths.

## Monitoring & Observability

- The bot prints `Lark dispatch direct bot started` on start and short error lines on failure, for example `Lark event handling failed; inspect local queue status`.
- The launchd template writes standard output and error to `state/bot.stdout.log` and `state/bot.stderr.log`.
- If the Lark connection does not recover within five minutes, the bot logs it, closes the connection and exits with code 1.
- `สถานะ <id>` (status) shows the state of one request from Lark.

## Security

- Only the configured Open ID, in a private chat, can use the bot.
- Secrets live in an owner-only file outside the repository. The bot and the n8n runner refuse a secrets file that other users can read.
- The bot refuses to start without a real `LARK_DISPATCH_ALLOWED_OPEN_ID`.
- The repository allowlist must map names to absolute paths. The n8n runner requires an HTTPS n8n URL.
- The state folder is created with mode 700, and the SQLite and task files with mode 600. `.gitignore` excludes `.env` and `state/`.
- The output filter withholds summaries that match an API key, a bearer token, a `key=value` secret, an email address, a 13-digit number or a Thai mobile number. Summaries are cut at 1,200 characters.
- The task prompt tells the agent to stop before a merge, deploy, server access, or GPU job. The prompt is an instruction, not a sandbox.

## Troubleshooting

- **`Bot secrets file must be an owner-only file`:** run `chmod 600` on the secrets file.
- **`Configure LARK_DISPATCH_ALLOWED_OPEN_ID`:** run `npm run enroll:owner` and put the printed Open ID in `.env`.
- **`Bot app ID or LiteLLM key has an unexpected format`:** `LARK_APP_ID` must start with `cli_` and `LITELLM_API_KEY` with `sk-`.
- **`LARK_DISPATCH_RUNTIME must be legacy or chief`:** fix the value in `.env`.
- **`Cutover refused: legacy requests in flight`:** the `chief` runtime does not start while legacy requests are still running. Let them finish, or keep `legacy`.
- **`Owner enrollment timed out after five minutes`:** run `npm run enroll:owner` again and send `ผูก <code>` (bind) within five minutes.
- **The bot replies `โมเดลยังไม่พร้อม กรุณาลองใหม่ภายหลัง` (the model is not ready, try again later):** the LLM call failed. Check `LLM_CHAT_URL`, `LLM_MODEL` and the LiteLLM key.
- **A `งาน` (task) message gets only the help reply:** the repository name is not in the parser pattern. Edit `n8n/parse_lark_event.js` and `repos.json`.

## Known Limitations

- One owner only. The bot ignores every other sender and every group chat.
- Agents may only `inspect` or `draft`. The task prompt tells the agent to stop before a merge, deploy, server access, or GPU job. The prompt is an instruction, not a sandbox. Use repository hooks and permissions to enforce these limits.
- The output filter matches patterns. It does not detect personal names.
- A crash between the Lark send and the local acknowledgement can send the same notification twice.
- Chief mode and the n8n workflow are drafts. The default runtime is `legacy`, the direct bot.
- The repository allowlist lives in two places: `repos.json` and the parser pattern.
- The parser ignores messages longer than 2,300 characters, and a task text may have at most 2,000 characters.

## Contributing

This is a personal project. Open an issue to report a bug or suggest a change.

## Documentation

- [Chief mode spec](specs/lark-chief-specialist-orchestration.md)
- [Glossary](GLOSSARY.md)
- Architecture decision records in [docs/adr/](docs/adr/)
- Portfolio: https://suphanut.pages.dev

## License & Ownership

[MIT](LICENSE)

Maintained by fluke-suphanut.
