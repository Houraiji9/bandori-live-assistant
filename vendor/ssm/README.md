# 固定上游 SSM 离线生成器

本目录保存 kvarenzn/ssm 固定提交 `8682c11e80d58e711332d6f192547fb587438986` 的源码、GPL 许可证、已构建的本机 helper 和校验清单。上游地址：https://github.com/kvarenzn/ssm/tree/8682c11e80d58e711332d6f192547fb587438986 。

`upstream` 中的原始源码保持逐文件 SHA256 一致。唯一额外文件 `scores/local_ssmc_bridge.go` 将本地可直接读取的 SSMC 转换为上游节点，并调用真正的 `scores.GenerateTouchEvent`；该函数内部执行 `nodes.Colorize()`。SSMC 解析桥并非上游自带解析器。

## 正式 Python 入口

```python
from ssm_upstream import compile_ssmc, generate_ssmc
plan = compile_ssmc(chart_path, touch_y=.821)
# plan 为 songbook.Touch 列表；保持上游毫秒时间。
# 标签在 0–9 内时保持同帧顺序；高标签紧凑交接的例外见下。
raw = generate_ssmc(chart_path, touch_y=.821)
# raw 含 events、config、upstream_commit、provenance。
```

两入口还接受 `helper_path=None, config=None, timeout=30.0`。正式默认使用同目录 `ssm-helper.exe`，执行前核验其 `.build.json` 和二进制 SHA256。不连接设备，不触控，不联网，不临场构建。不得再对这些 Touch 运行本地手势重计时。坐标映射遵循原上游屏幕转换；超出轨道范围的甩键坐标予以保留，由实际发送端处理屏幕边界。

## 显式重建

在项目目录手动运行 `.venv\Scripts\python.exe ssm_build.py`。脚本核验固定 Go 模块版本、模块校验与提交；采用低优先级、`go build -p 2 -trimpath`。本机缺少足够版本 Go 时，独立下载官方固定 ZIP 并校验其 SHA256，工具链与模块缓存仅存 `tmp/upstream-ssm`。产物、源码与清单仍归本目录。正式运行不会自动执行此步骤。

构建输入在项目 `ssm_helper/main.go` 与 `ssm_helper/bridge/ssmc_bridge.go.txt`。GPL 全文见 `LICENSE.upstream`；构建和源码来源、每个原始文件的校验值见 `ssm-helper.build.json`。分发二进制时应一起保留相应完整源码、桥、构建脚本和 GPL。

## 已知边界

审查修复：孤立 SSMC 种类 7 使用上游 tap 时长（默认 10ms），不再作为 1ms 退化滑条。真实 #786 SPECIAL 的 52 个该节点已离线逐个核对。出现 >=10 的上游颜色标签时才按实际生命周期压紧到硬件槽位 0–9；同毫秒先结束已活跃接触，再开始新接触。真正超过十个同时接触预检失败；原始 generate_ssmc 输出仍保留上游标签，不可直接作为硬件槽位发送。

配置仅允许已知字段，Python 支持覆盖默认配置。时长/上报间隔限定整数 1–1000ms，FlickFactor 为有限值 0.000001–1，FlickPow 为有限值 0.1–8；Go 直接入口也限制配置上界。输入谱秒限定 0–86400，输出时间须非负且有界。测试与修前后对照报告位于 test_ssm_upstream.py 及 tmp/upstream-ssm/review-fix-report.json；修前 helper 和计划快照保存在 tmp/upstream-ssm/pre-review-fix。均为离线证据。

- 上游输出使用整数毫秒，转换器没有添加二次精确时序或局部补偿。
- 原 SSMC 的方向键宽度字段固定为 1/6，无法恢复公开谱面的 width=2/3；本桥没有假装恢复这些信息。上游默认横甩约 1.2 轨，而当前本地计划常为 .75 轨；这并不证明足以覆盖所有宽方向键。
- 原上游默认 tap=10ms、flick=60ms、flick report=5ms、factor=.2、pow=1、slide report=10ms。最终实际输出包含上游自己的离散化，不等同于简单给每键加这些时长。
- 图着色可交换等价 pointer 编号。五曲各三次生成，按手势生命周期归一化后轨迹一致；原始 pointer 编号不保证一致。
- 上游会写 `res.json`，adapter 已使用独立临时工作目录隔离并清理，不写入曲库目录。
- 五首真实谱面的离线结构和生命周期测试通过，仅代表计划可生成，不代表新实机成绩或 AP 验收。
