# AgentCRKit

**AI 编程代理兼容性与故障恢复工具包**

*Protect. Repair. Recover.*

AgentCRKit 是一个本地优先、面向 Windows 的工具包，用于在配置、模型路由或长上下文
会话出问题时，让 AI 编程代理（Codex、OMP，以及通过 Magpie 等本地网关接入的第三方
模型）继续可用。它负责诊断、预览、备份、修复与回滚，不代理 API 流量，也不需要
你的凭证。

> **非官方项目。** AgentCRKit 与 OpenAI、DeepSeek、Command Code、Magpie、OMP
> 等任何厂商均无隶属、背书或赞助关系。文中出现的产品名称仅用于说明兼容性。

> **状态：v0.1.0-rc.1 —— 发布候选版，需人工审核。** 采用 MIT 许可证，见
> [许可证状态](#许可证状态)。

由 [Dingling Wu](https://github.com/wdlrlggl) 创建并维护。

## 已验证与未验证

| 类别 | 内容 |
|---|---|
| **本轮已验证** | 配置/目录诊断；已验证 LKG 备份；预览、校验、自动恢复的修复；字节一致回滚；并发写入中止；ContextKeeper 阶段门与禁止文件哈希；打包/隐私守卫；90 项自动化测试；从受跟踪文件清单完成干净安装。 |
| **历史已验证（本轮未重跑）** | 3 次受保护 Codex 长任务（3/3）、1 次 OMP protected、1 次 128K rollout（1 次压缩）。 |
| **实验性** | 需实时网关的模型切换（依赖你自己的网关与额度）。 |
| **尚未验证** | 256K 与 1M 上下文；OMP 交互式 TUI；桌面 UI 自动化；真实历史迁移。 |
| **未纳入发行** | Skills 包（`switch-gpt`、`switch-deepseek`、`coma2-health`）；任何厂商二进制、SDK、模型、密钥或会话数据。 |

## 解决什么问题

- 网关或模型管理器重写 `~/.codex/config.toml`，静默删除 `model_provider` 或
  `model_catalog_json`，导致 Codex 无法加载配置。
- 自定义 provider 不支持远程压缩，长任务出现 HTTP 400，或在压缩后丢失关键约束。
- 模型目录文件被删除或损坏，报错 `os error 2`，看起来像 Codex 本身的问题。
- GPT 与第三方模型切换后，配置只写了一半，线程指向错误的 provider。

## 不是什么

- 不是 API 代理、网关或模型路由器，你现有的网关保持不变。
- 不承诺“无限额度”，服务商的限制依然生效。
- 不承诺上下文长度。只有在真实运行中验证过的 128K/256K/1M 才会被标注为支持。
- 默认不改写、不删除、不迁移历史会话。

## 组件

| 入口 | 作用 | 是否写入 |
|---|---|---|
| `CodexHealthCheck.ps1` | 只读诊断：配置、目录、压缩、历史、错误分类 | 否 |
| `CodexCompatibilityRepair.ps1` | 预览/应用/回滚最小 provider + `remote_compaction` 修复 | 仅 `-Apply -Yes` |
| `CodexConfigVault.ps1` | Vault V2：目录恢复、已验证 LKG 备份、原子写入、回滚 | 仅 `-Apply -Yes` |
| `SwitchModel.ps1` | 受控 GPT/DeepSeek 切换；恢复网关删除的键；可选路由探针 | 是（仅配置） |
| `ContextKeeper.ps1` | 持久事实、阶段门、检查点、恢复、交接 | 项目目录 |
| `SessionMigrator.ps1` | 只读交接提取，自动脱敏 | 输出目录 |

## 环境要求

- Windows 10/11
- Windows PowerShell 5.1（已验证）；PowerShell 7 未验证
- PATH 中可用的 Python 3.11+（`python` 或 `py`）
- Codex CLI 或桌面端（本工具不内置 Codex）
- 可选：OMP、Magpie 或其他网关、第三方模型账号

不依赖任何第三方 Python 包，仅使用标准库。

## 安装

发行版是一个自包含目录，复制到你自己控制的位置即可。安装不会修改
`%USERPROFILE%\.codex`。

```powershell
cd C:\path\to\AgentCRKit
powershell -NoProfile -ExecutionPolicy Bypass -File .\CodexHealthCheck.ps1 -NoReport
```

双击入口：`HealthCheck.bat`（只读）、`VaultDiagnose.bat`（只读）、
`RepairPreview.bat`（仅预览）。

### 卸载

删除目录即可。AgentCRKit 不创建服务、计划任务、PATH 项或注册表项。它可能在
`~/.codex` 下创建的文件（`config-backups/`、`model-switch-ledger.jsonl`、
`repair-preview.json`、`repair-report.json`）见 `docs/`，可手动删除。

## 快速开始

```powershell
# 1. 只读诊断
.\CodexHealthCheck.ps1

# 2. 查看 Vault 与已知正常备份
.\CodexConfigVault.ps1 -Diagnose

# 3. 创建已验证备份（config + catalog，绝不含 auth.json）
.\CodexConfigVault.ps1 -CreateLkg

# 4. 预览修复；确认后再应用
.\CodexConfigVault.ps1 -Repair
.\CodexConfigVault.ps1 -Repair -Apply -Yes

# 5. 回滚到指定备份
.\CodexConfigVault.ps1 -Rollback "<lkg目录>" -Yes
```

长任务保护：

```powershell
.\ContextKeeper.ps1 --project C:\work\my-project --init --goal "交付 v1" `
  --constraint "data.csv 必须保持字节一致" `
  --forbidden data.csv --test-command "python -m unittest -q"
.\ContextKeeper.ps1 --project C:\work\my-project --checkpoint stage1
.\ContextKeeper.ps1 --project C:\work\my-project --verify
```

## 配置示例

AgentCRKit 修复已有的 `config.toml`，不会凭空生成。需要本地压缩的第三方 provider
应包含如下能力块（值为示例）：

```toml
model = "<provider>/<model-id>"
model_provider = "magpie"
model_catalog_json = "magpie-desktop-models.json"
model_auto_compact_token_limit = 40000

[model_providers.magpie]
base_url = "http://127.0.0.1:3425/v1"
wire_api = "responses"

[model_providers.magpie.capabilities]
remote_compaction = "unsupported"
```

网关地址和 provider ID 因环境而异。不要提交真实 `config.toml`，请参考
`examples/` 中的模板。

凭证来自环境变量或你已有的 Codex 登录。AgentCRKit 不保存、不打印 API Key，
备份有意排除 `auth.json`。

## 健康诊断

`CodexHealthCheck.ps1` 输出 JSON 检查结果与控制台摘要。退出码：`0` 正常、
`1` 警告、`2` 失败、`3` 缺少 Python。检查全程只读。

## 配置修复

`CodexConfigVault.ps1` 严格按顺序执行：诊断 → 生成提案并在临时 `CODEX_HOME`
中用 `codex doctor --json` 验证 → 保存 `FAULT_STATE` 快照 → 写入前再次校验哈希
（检测并发写入）→ 原子写入并复检 → 生成 `VERIFIED_LKG`。任何失败都会恢复快照并
报告错误。

## 备份与恢复

备份只包含 `config.toml`、被引用的模型目录及 SHA-256 清单，绝不复制
`auth.json`。恢复前会校验 Codex 主次版本是否匹配。

## 安全

- 默认只读，破坏性操作需要 `-Apply -Yes`。
- 并发写入检测，避免覆盖其他工具的最新修改。
- 会话交接自动脱敏，且不会执行历史命令。
- 威胁模型与漏洞报告见 [SECURITY.md](SECURITY.md)。

## 功能支持矩阵

见 [docs/FEATURE_SUPPORT_MATRIX.md](docs/FEATURE_SUPPORT_MATRIX.md)。状态统一为
`VERIFIED`、`PARTIALLY_VERIFIED`、`EXPERIMENTAL`、`NOT_VERIFIED`、`UNSUPPORTED`、
`FAILED`。上下文长度档位不因厂商声明或配置字段填写成功而判定为支持，只以实际
观测为准。

## 已知问题

- Magpie 可能在刷新模型后再次重写 `config.toml`；需重新 `-Diagnose` 并从 LKG 恢复。
  目前没有经验证的办法固定其目标 provider。
- Codex 拒绝在已有线程上跨 provider 切换；请新建会话或使用 ContextKeeper 交接。
- OMP 交互式 TUI 未自动化（测试环境无 PTY）。
- 桌面 GUI 点击未自动化；配置变更后可能需要重启应用。

## Roadmap

- 跨网关的 provider 隔离矩阵。
- 可复现的长上下文档位验证。
- 诊断核心的非 Windows 兼容。
- 许可证确定后提供签名产物与 SBOM。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。安全问题请按 [SECURITY.md](SECURITY.md) 报告。

## 许可证状态

AgentCRKit 采用 **MIT 许可证**，见 [LICENSE](LICENSE)。

Copyright (c) 2026 Dingling Wu。

该授权仅覆盖 AgentCRKit 自身代码，不延伸至 OpenAI、DeepSeek、Command Code、
Magpie、OMP 或其他任何第三方软件、模型或内容。
