# Third-Party Notices

AgentCRKit contains **no bundled third-party source code** and requires **no
third-party Python packages**. It uses the Python 3.11+ standard library (PSF
License) and Windows PowerShell (MIT).

These tools are invoked at runtime only if you already have them installed. They
are not distributed with AgentCRKit and remain under their own terms:

| Tool | How it is used | Bundled |
|---|---|---|
| Codex CLI / desktop app | Configuration validation (`codex doctor --json`); optional model calls | No |
| Magpie (optional gateway) | `SwitchModel.ps1` asks it to switch models | No |
| OMP (optional agent) | Exercised by lab scripts only | No |

## Unofficial statement

AgentCRKit is an independent project. It is not affiliated with, endorsed by, or
sponsored by OpenAI, DeepSeek, Command Code, Magpie, OMP, or Qcode. Product names
are trademarks of their respective owners and are used only to describe
compatibility.

## Licence of AgentCRKit itself

MIT License, Copyright (c) 2026 Dingling Wu. See [LICENSE](LICENSE). This grant
covers AgentCRKit's own code only and does not extend to the third-party tools
listed above.
