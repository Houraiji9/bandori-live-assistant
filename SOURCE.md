# 源码说明（1.0.45）

这是「邦多利自用版」Windows 演出助手的 Python 源码与运行材料。发布包见
[Releases](https://github.com/Houraiji9/bandori-live-assistant/releases)。

## 运行

需要 Windows 10/11 x64 和 Python 3.9+（推荐 3.9 x64）。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

然后双击 `启动自用版.cmd`，或运行：

```powershell
.\.venv\Scripts\python.exe qt_desktop.py
```

`启动旧版Tk.cmd` 是旧界面入口，仅用于对照。

## 目录

| 路径 | 内容 |
| --- | --- |
| `*.py` | 生产模块与根目录回归测试 |
| `ui/` | 界面模型、页面与资源 |
| `presets/` | 国服/日服识别预设、标题模板与 OCR 模型 |
| `vendor/` | ADB、scrcpy-server、minitouch、SSM 上游源码与许可证 |
| `runtime_assets/` | 曲库 JSON、Bestdori 计算资源与界面底图 |
| `packaging/` | PyInstaller 打包脚本、公开数据准备脚本与校验脚本 |
| `ssm_helper/` | SSM 触控事件生成 helper 的 Go 源码 |
| `tests/`, `tools/` | 测试辅助与界面探针 |
| `docs/` | Agent 自查手册 |

## 没有随源码提供的内容

- `runtime_assets/assets/`：游戏曲绘等美术资源，未再分发；运行后由程序按需下载，或从已安装包复制。
- `vendor/node/`：约 81 MB 的 Node 运行时。Bestdori 微操方案计算会依次查找
  `vendor/node/node.exe`、系统 `node`，缺失时相关功能不可用。
- `packaging/generated/`：构建产物与个人版原版结算运行时。
- `本地数据/`、`验证/`、`verification/`、`tmp/`、`dist-*/`：本机用户数据、验证截图和构建输出。
- `.venv/`、`.build-venv/`：本机虚拟环境。

## 打包

公共包（不含个人版原版结算模块）：

```powershell
& .\packaging\build-portable.ps1 -OutputDirectory dist-public-local -Public
```

个人版完整包还需要 `packaging/generated/personal-modes` 与
`packaging/generated/personal-settlement`。这些运行组件来自本机原版程序，受其许可限制，
未随源码发布；因此仅凭本仓库无法重建带原版结算的个人版安装包。

## 第三方组件

`vendor/` 下各组件保留原许可证：SSM（GPL-3.0）、ADB（Apache-2.0）、
scrcpy-server（Apache-2.0）、minitouch 及 MaaBanG / MaaBanGDream 识别素材按各自许可使用。
本项目供个人非商业使用，不构成对游戏美术、Bestdori 或原版程序的再分发授权。
