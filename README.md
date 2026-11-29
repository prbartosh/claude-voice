# claude-voice

**Claude answers you out loud, in Polish by default. Locally on your Mac, with no cloud and no fees.**

An MCP server for Claude Code and Claude Desktop. Claude writes a short spoken version of its answer and reads it in a natural voice, while the full answer stays on screen. Together with `/voice` dictation in Claude Code, you talk with Claude like with a person.

## Installation

Tell Claude Code:

> Clone https://github.com/prbartosh/claude-voice and install claude-voice following the INSTALL.md file from that repository.

Or manually:

```bash
git clone https://github.com/prbartosh/claude-voice.git
cd claude-voice && bash install.sh            # asks for the default speech language (Enter = pl)
bash install.sh --lang en                     # or set it directly
```

Then restart Claude Code and Claude Desktop. Requirements: macOS on Apple Silicon, about 250 MB of disk space, internet only during installation.

## Languages

The default speech language is chosen during installation: any of the 31 languages of the model (`en ko ja ar bg cs da de el es et fi fr hi hr hu id it lt lv nl pl pt ro ru sk sl sv tr uk vi`), Polish by default. It is stored as `lang` in `~/.claude-voice/config.json`; to change it, run `bash install.sh --lang <code>` again. On request (for example "say it in English"), Claude can say a single utterance in another language.

## What it can do

- **Speaks when you want it to.** Only on request or in conversation mode. It stays silent on its own initiative.
- **Goes quiet when you type.** Sending a new message in Claude Code stops the speech immediately.
- **A good Polish voice.** The Supertonic 3 model, leader of the Polish Open TTS Leaderboard ranking (November 2026). Reads numbers correctly. 10 voices (5 female, 5 male), custom blends, adjustable speed.
- **Fast.** The first sentence after about 0.8 s on Apple Silicon, further fragments are generated while it speaks. Short, repeated phrases play immediately from the cache.
- **Learns pronunciation.** You correct it once, the dictionary remembers it permanently.
- **Several sessions at once.** Utterances do not overlap, when the speaking session changes you hear the project name, and each session has a subtly different variant of the voice. Outdated utterances drop out of the queue.
- **Lightweight.** One shared process holds the model (about 390 MB of RAM) only when it is needed. After 10 minutes of silence it shuts down by itself.

## How to use it

| Say or type | Effect |
|---|---|
| "answer out loud" ("odpowiedz głosem") | this answer also spoken |
| "let's talk" / "voice off" ("rozmawiajmy" / "wyłącz głos") | conversation mode: every answer spoken, until you turn it off |
| "say it in English" | this one utterance in another language |
| "repeat" ("powtórz") | the last utterance once more, without synthesizing it again |
| "read Jira as dżira" | a permanent entry in the pronunciation dictionary |
| "switch to a female voice", "speak faster" | change of voice and speed, with a sample |
| "I have a meeting" / "you can talk again" ("mam spotkanie" / "możesz znów mówić") | mute for an hour and its end |
| "stop talking" | immediate silence in all sessions |

Muting also works from the terminal, for example under a keyboard shortcut: `~/.claude-voice/.venv/bin/python ~/.claude-voice/server.py mute 60` (and `unmute`).

## How it works

Claude calls the `speak` tool with a short text. A lightweight MCP server in each session passes it over a Unix socket to one shared daemon, which synthesizes speech with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) on the CPU and plays it with `afplay`. A `UserPromptSubmit` hook stops the speech when you send a message.

**Privacy:** speech synthesis runs entirely locally, the text never leaves your computer. `/voice` dictation is a separate Claude Code feature and transcribes speech in the Anthropic cloud.

## What the installer changes

- `~/.claude-voice/`: the server, Python 3.12 via `uv` (if missing: `brew install uv`), the Supertonic 3 model (about 130 MB from the sherpa-onnx GitHub releases, with a SHA-256 check), and `config.json` with the default speech language `lang` (`--lang`, otherwise the existing value, otherwise a prompt or `pl`).
- Claude Code: the `voice` MCP server (user scope), a `UserPromptSubmit` hook that stops speech, the `mcp__voice` permission, and `/voice` dictation in tap mode if it was not set. Only when the speech language is `pl`: the language `polish`, if it was not set.
- Claude Desktop: the `voice` MCP server in `claude_desktop_config.json`.

Every Claude configuration file that is changed gets a backup (the voice `config.json` does not), other entries stay untouched. Uninstall: `bash install.sh --uninstall`.

## License

Code: [MIT](LICENSE). The Supertonic 3 model (Supertone Inc.) is licensed under OpenRAIL-M, is downloaded during installation and is not part of the repository. Unofficial project, not affiliated with Anthropic or Supertone.
