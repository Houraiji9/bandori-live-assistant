# 邦多利自用版

Windows 演出助手。本目录保存开发源码与验证材料，日常安装目录是 `I:\邦多利脚本`。

## 启动

| 场景 | 入口 |
| --- | --- |
| 日常使用 | 打开 `I:\邦多利脚本\启动邦多利.cmd` 或同名快捷方式。启动脚本按安装根目录的 `active-version.json` 选择版本。 |
| 开发与源码复测 | 在本目录打开 [启动自用版.cmd](启动自用版.cmd)，使用 `.venv` 加载 [Qt 入口](qt_desktop.py)。首次启动会安装 [运行依赖](requirements.txt)。 |
| 检查当前展开程序 | 打开 [I 盘 1.0.45 程序](<I:/邦多利脚本/versions/1.0.45/邦多利自用版.exe>)，保留同目录下的 `_internal`。 |

设备连接、模式准备、校准和日常操作见 [使用说明](使用说明.md)。遇到启动、ADB、OCR 或演出异常时，先查 [Agent 自查手册](docs/AGENT自查手册.md)。

## 开发、打包与交接

- 新接手先读 [父级项目规则](../AGENTS.md) 和 [本目录规则](AGENTS.md)，再核对实际启动指针、变更范围及最近的验证记录。
- 本机版本保留 1.0.45 和优化前的 1.0.43。当前启动指针、回退方法及最新 ZIP 见 [双版本清理与交接](verification/双版本清理-20261201/清理清单与交接.md)。ADB 退出修复的安装与验证见 [1.0.45 专项报告](verification/ADB退出修复-1.0.45/ADB退出修复与验证.md)。
- 历史记录见 [1.0.44 本地更新与清理记录](verification/本地更新与清理-1.0.44/执行记录与交接.md) 和 [1.0.44 源码优化与完整包报告](verification/限定优化-20261201/优化报告与Gemini使用前检查.md)。
- [演出模式接续](演出模式接续.md) 保留各模式实现、原版依据与历次版本记录。[换活动微操方案方法论](换活动微操方案方法论.md) 记录换活动、换队伍时的方案计算与实机验分。

全量打包使用 Python 3.9 x64 的 `.build-venv` 和 [构建依赖锁定文件](packaging/build-requirements.lock.txt)。自用完整包使用 [打包脚本](packaging/build-portable.ps1) 的 `-PersonalSettlement`，先核对 `packaging/generated/personal-modes` 的运行组件与来源清单，再选开发目录内一个尚不存在的输出目录。

```powershell
& .\.build-venv\Scripts\python.exe -m pip install -r .\packaging\build-requirements.lock.txt
& .\packaging\build-portable.ps1 -OutputDirectory dist-personal-local-build -PersonalSettlement
```

打包入口生成文件清单并核对包内生产模块与开发源码。安装前按 [本目录规则](AGENTS.md) 核对包体和隔离启动；历次打包故障及排查方法见 [全量打包排查](verification/full-build-1.0.33/全量打包排查与验证.md)。

便携构建完成后，按目标版本在新输出目录生成发行清单，再建程序 ZIP 和 SHA-256 文件。程序 ZIP 解压后逐项核对内容，证据另行保留成可直接阅读的文件。[1.0.45 完整封包示例](verification/ADB退出修复-1.0.45/finalize-release.py) 使用该版固定路径；后续发行应另设新版本与输出目录。
