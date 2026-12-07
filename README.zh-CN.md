# AgentCRKit

**AI Coding Agent Compatibility & Recovery Toolkit**

*Protect. Repair. Recover.*

AgentCRKit 是面向 Windows 的本地 Codex 配置诊断、备份、修复和回滚工具，也可为已配置的本地网关选择模型。当前版本为 `v0.1.0-rc.1`，采用 MIT 许可证，仍待独立复核和人工审批。

本项目由 [Dingling Wu](https://github.com/wdlrlggl) 维护，与 OpenAI、Magpie、OMP 及其他产品厂商无隶属关系。

## 安装和首次检查

使用 Windows PowerShell 5.1、PATH 中的 Python 3.11+（`python` 或 `py`）以及已安装的 Codex CLI。将发行包解压到自己控制的目录，在该目录运行以下命令。Python 只使用标准库。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\CodexHealthCheck.ps1 -NoReport
```

可先创建一个空的临时目录，再用 `-CodexHome "<临时目录>"` 运行健康检查，了解未初始化状态。要试用已有配置的诊断和恢复流程，从 `tests/fixtures/` 将合成的 `config.toml` 和 `magpie-desktop-models.json` 复制进去，后续命令都传入相同的 `-CodexHome`。默认健康检查只输出终端摘要。用 `-OutputPath` 指定 Codex home 之外的新文件可生成 JSON，分享前请检查路径及元数据。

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

## 模型切换、项目检查和会话交接

- `SwitchModel.ps1 -Target gpt` 默认预览。加上 `-Apply -Yes` 后用已配置的本地网关修改 Codex 配置，并检查 Catalog 中的精确目标。由 AgentCRKit 写入预定配置，不调用会自行改写配置的 Magpie CLI。另加 `-Probe` 才会发出可能计费的调用。
- ContextKeeper 默认不会执行项目存储的 Shell 命令。先审查项目和命令，再显式传入 `--run-tests`。使用 `--no-require-tests` 可只检查事实、哈希和阶段。
- SessionMigrator 要求在 Codex home 之外使用空输出目录。它在本地生成交接内容，使用模式匹配脱敏。对外分享前逐一人工复核。

## 验证范围

当前验证使用 Windows PowerShell 5.1、Python 3.11 和 Codex CLI 0.174.0 的本地配置解析。测试统计、故障注入和平台限制见 [功能支持矩阵](docs/FEATURE_SUPPORT_MATRIX.md)。

历史记录包括 3 次受保护的 Codex 运行、1 次非交互 OMP 运行和 1 次长上下文 rollout。实时 Magpie 网关及上游路由、付费探针、256K/1M、OMP 交互式 TUI、PowerShell 7、桌面自动化和真实历史迁移均仍待当前版本验证。私人 Skills、厂商二进制和实验性 Lab 不在发行范围。

## 凭证和许可证

备份保留完整配置和 Catalog 字节，可能包含内嵌密钥、Token、Header 和私有地址。备份的文件角色排除 `auth.json`。请限制本地访问权限，避免提交或上传备份。查看 [安全策略](SECURITY.md) 和 [MIT 许可证](LICENSE)。

Copyright (c) 2026 Dingling Wu.
