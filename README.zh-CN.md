# AgentCRKit

**AI Coding Agent Compatibility & Recovery Toolkit**

*Protect. Repair. Recover.*

AgentCRKit 是面向 Windows 的本地 Codex 配置诊断、备份、修复和回滚工具，也可为已配置的本地网关选择模型。当前版本为 `v0.1.0-rc.1`，采用 MIT 许可证。本地与 Windows 产品验收已完成；真实模型证据见下文，仍待人工审批。

本候选的真实模型证据：

- 一次真实 GPT 响应已与网关 `response_id` 精确关联，provider 为 `codex`，served 模型符合预期。该请求来自已披露的预检误操作，因此正式的 GPT 基线（R1）**未执行**。
- DeepSeek（R2）已通过文档所述的 `SwitchModel` 路径完成端到端验收：预览、显式 Apply、Codex 本地解析、一次真实响应，以及与 provider `commandcode` 的精确网关关联。
- 未执行反向 GPT 调用。只对这两个精确目标有证据，不对其他 GPT、DeepSeek 或第三方模型、别名及 `auto/*` 路由组作任何兼容声明。自动付费 `-Probe` 仍为 `BLOCKED`。

仍未验证：网关 served 字段之外的供应商内部模型身份、硬费用上限、256K/1M 上下文、OMP 交互式 TUI、PowerShell 7、桌面自动化及真实历史迁移。

本项目由 [Dingling Wu](https://github.com/wdlrlggl) 维护，与 OpenAI、Magpie、OMP 及其他产品厂商无隶属关系。

## 安装和首次检查

使用 Windows PowerShell 5.1、PATH 中的 Python 3.11+（`python` 或 `py`）以及已安装的 Codex CLI。将发行包解压到自己控制的目录，在该目录运行以下命令。Python 只使用标准库。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\CodexHealthCheck.ps1 -NoReport
```

运行 `python --version`、`codex --version`、`$PSVersionTable.PSVersion` 核对依赖。当前验收环境为 Windows 11 和 Windows PowerShell 5.1。Windows 10 与 PowerShell 7 未做本轮验收。

双击 `QuickStart.bat` 或 `HealthCheck.bat` 运行健康检查，`VaultDiagnose.bat` 运行 Vault 诊断，`RepairPreview.bat` 运行兼容修复预览。暂停结束后返回诊断退出码。

可在单独的 Windows PowerShell 窗口创建空临时目录，把该路径设为 `$env:CODEX_HOME`。命令行和批处理入口共享此设置，显式传入的 `-CodexHome` 优先。先运行健康检查，再从 `tests/fixtures/` 将合成的 `config.toml` 和 `magpie-desktop-models.json` 复制进去，然后创建 LKG 并诊断。关闭试用窗口即可撤销该进程的环境变量设置。默认健康检查只输出终端摘要。用 `-OutputPath` 指定 Codex home 之外的新文件可生成 JSON，分享前请检查路径及元数据。

安装不注册服务、计划任务、注册表项或 PATH。卸载时可删除解压目录，用户显式保存的备份、日志和报告需要单独处理。

## 诊断、修复和回滚

```powershell
.\CodexConfigVault.ps1 -Diagnose
.\CodexConfigVault.ps1 -CreateLkg
.\CodexConfigVault.ps1 -Repair
.\CodexConfigVault.ps1 -Repair -Apply -Yes
.\CodexConfigVault.ps1 -Rollback "<已验证的 LKG 目录>" -Yes
```

Vault 写入前会校验预定字节、保存唯一快照并复核基线。支持可写的 Catalog 角色为 Codex home 内的 `magpie-desktop-models.json`。修复可改正陈旧引用，语法已损坏的 TOML 可通过有效 LKG 回滚。配置修复和回滚会在写入后校验实际结果。出现冲突时，工具只恢复能证明归属且仍匹配预定字节的写入。哈希检查与单文件原子替换缩小了竞争窗口。多文件操作仍可能部分失败，也没有跨进程锁。

`CodexCompatibilityRepair.ps1` 提供自定义 provider 的配置修复。用 `-Apply -Yes` 写入，用它返回的备份目录执行 `-RollbackBackup "<目录>" -Yes`。需要使用带完整性清单的新格式，旧版单独的 `.bak` 文件不能作为此入口的可信恢复来源。

Catalog 支持 `magpie-desktop-models.json` 和同一文件在当前 Codex home 内的精确绝对路径。清单仍使用固定文件名，链接及其他目标会被拒绝。LKG 保留配置原始字节，带绝对路径的 LKG 只能在原 home 使用。需要迁移时，在工作配置中改用相对文件名并在新 home 创建 LKG。

## 模型切换、项目检查和会话交接

- `SwitchModel.ps1 -Target gpt` 默认预览。加上 `-Apply -Yes` 后用已配置的本地网关修改 Codex 配置，并检查 Catalog 中的精确目标。由 AgentCRKit 写入预定配置，不调用会自行改写配置的 Magpie CLI。当前 `-Probe` 因缺少可核实的上游请求和费用上限，在应用配置或发出请求前返回 `BLOCKED`。
模型预览会核对精确 Catalog slug、Codex 本地解析与网关 TCP 连通性。查看 `readyToApplyLocally` 判断本地条件，未验收到真实上游响应时，配置切换的 `upstreamRouteStatus` 为 `NOT_VERIFIED`。仅在授权后使用 `-Apply -Yes` 写入。

`SwitchModel` 返回的 `lkg` 是切换**之后**生成的快照，不能用作本次切换的撤销点。若要能够撤销，请先创建已验证备份，再回滚到该备份：

```powershell
# 切换前：为当前可用配置创建一个已验证快照
.\CodexConfigVault.ps1 -CreateLkg

# 切换后如需还原，使用上面打印的 LKG 目录
.\SwitchModel.ps1 -Target deepseek -Apply -Yes
.\CodexConfigVault.ps1 -Rollback "<上面打印的 LKG 目录>" -Yes
```

`CodexConfigVault.ps1 -Rollback` 只接受已验证的 LKG 目录。`FAULT_STATE` 是内部事务快照，没有对应的回滚命令，请勿传给 `-Rollback`。
- ContextKeeper 默认不会执行项目存储的 Shell 命令。先审查项目和命令，再显式传入 `--run-tests`。使用 `--no-require-tests` 可只检查事实、哈希和阶段。
- SessionMigrator 要求在 Codex home 之外使用空输出目录。它在本地生成交接内容，使用模式匹配脱敏。对外分享前逐一人工复核。

## 验证范围

Phase 0.12 验证使用 Windows PowerShell 5.1、Python 3.11 和 Codex CLI 0.174.0 的本地配置解析。测试统计、故障注入和平台限制见 [功能支持矩阵](docs/FEATURE_SUPPORT_MATRIX.md)。

历史记录包括 3 次受保护的 Codex 运行、1 次非交互 OMP 运行和 1 次长上下文 rollout。本地真实 Magpie 已通过只读环回健康检查。真实 GPT／DeepSeek 响应和上游路由、256K/1M、OMP 交互式 TUI、PowerShell 7、桌面自动化和真实历史迁移均仍待当前版本验证。`-Probe` 在配置写入或网络请求前返回 `BLOCKED`，因为真实请求和费用上限尚未建立。私人 Skills、厂商二进制和实验性 Lab 不在发行范围。

## 凭证和许可证

备份保留完整配置和 Catalog 字节，可能包含内嵌密钥、Token、Header 和私有地址。备份的文件角色排除 `auth.json`。请限制本地访问权限，避免提交或上传备份。查看 [安全策略](SECURITY.md) 和 [MIT 许可证](LICENSE)。

Copyright (c) 2026 Dingling Wu.
