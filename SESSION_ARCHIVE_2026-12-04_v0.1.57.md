# 8070 项目存档 · v0.1.57 · 2026-12-04

本次在 v0.1.56 基础上递增至 **v0.1.57**（版本规则：跳过含数字“4”的版本）。**本版已打包安装包**（2026-12-04 构建）：`releases/皮卡丘手机工作台-0.1.57-安装.exe`，见下方构建记录；上一版正式包为 v0.1.56。根目录 `VERSION`、`tools/PACKAGING_8070.md`、README 跟随源码版本 **v0.1.57**，客户端设备列表下方版本显示 v0.1.57。

## 用户反馈（2026-12-04）

1. 新建任务时提示“任务未创建：每日窗口参数无效”。
2. v0.1.56 安装器在“安装前检查”页结束后台、继续安装到 17% 时仍报“替换现有文件时出错”，必须去皮卡丘“打新增”右键手动“彻底关闭后台”后才能装成功；要求安装器具备完整、独立的“彻底关闭后台”能力，且界面文案不要用内部叫法“8070”，应叫“手机工作台”。

## 根因与修复

### 1. 每日窗口参数无效（自 v0.1.38 起从未能创建）

- 前端提交 `{windowStart, windowEnd, intervalMean, perHour, startDate}`（驼峰），后端 `_validate_schedule` 只接受 `{window_start, window_end, interval_mean, per_hour, start_date}`（下划线）并拒绝未知键 → 必然报“每日窗口参数无效”。此前测试都直接调后端，未覆盖前端提交。
- 修复：后端增加 `SCHEDULE_ALIASES`，兼容驼峰键并统一规范化为下划线；前端改为下划线键提交。新增 2 个回归测试（validate 级 + create 级驼峰 payload）。

### 2. 安装器“关闭后台”不彻底

- 后台包含 **共享隧道 tunneld（以管理员权限运行的 `runtime\python.exe tunneld_entry.py`）**。普通权限安装器用 `taskkill` 杀不掉管理员进程，它持续占用 `runtime\python.exe`，导致 [Files] 替换到 17% 报 `DeleteFile failed; code 5`（中文“替换现有文件时出错”）。皮卡丘“彻底关闭后台”走 `Backend._stop_tunneld()` 的 HTTP 接口，不是杀进程，所以能关掉。
- 修复安装器关闭流程：
  1. 先请求 `http://127.0.0.1:49151/shutdown` 让 tunneld 自行退出（与皮卡丘同一机制，无需管理员权限）；
  2. 再 `taskkill /T /F` 清理本项目所有 `runtime\python.exe` 进程树；
  3. 用 `[System.IO.File]::Open($python,'Open','ReadWrite','None')` 判断 `python.exe` 是否真正可独占打开（直接对应安装器能否替换），进程检测与文件独占检测双保险；
  4. 检测工具异常时不再静默视为“未运行”，页面显示“暂时无法确认…”并阻止下一步；`PrepareToInstall` 同样拦截；
  5. 等待轮询延长到 12×750ms。
- 文案：中文/英文检查页把“8070 后台”统一改为“手机工作台后台 / Phone Workbench backend”；新增 `BackendUnknownLabel`。UI 预览截图确认“检测到手机工作台后台正在运行”。

## 验证

- 全量单元测试 698 项，仅既存裂缝 `test_device_reboot`（AST `no binding for nonlocal 'device_discovery_error'`）1 个错误，与本次无关；每日窗口相关 53 项全过。
- ISCC 编译通过；UIPreview 预览截图确认新文案与同风格检查页。
- D 盘 v0.1.56 完整性核对：8 个核心源码/网页文件与 `v0.1.56` 标签一致（忽略 CRLF）。
- 后台实况：检测到 dashboard 主进程 + 8 台设备 controller.py/pmd_entry.py 等共 17 个 `runtime\python.exe` 进程，`python.exe` 处于被锁状态——与“17% 替换失败”现象一致；新检测脚本对运行态返回退出码 1（运行中）、对未锁文件可独占打开返回 0。

## 构建记录

- 全新 stage `8070-0.1.57-20261204-124708`、`--host-only`；载荷 17,881 个文件。
- 包信息：`releases/皮卡丘手机工作台-0.1.57-安装.exe`，204,322,530 字节，SHA256 `93a2b2e5b8d34b197a30b0525b88d93edc4f4908f81dd55c89f691770cf220cf`；报告 project=8070、version=0.1.57、pikachu_host_only=true、runtime_data_bundled=false。
- 隔离检查通过（离线安装检查 version 0.1.57）；中英文验证器检测到现存同 AppId 安装后按规范拒绝覆盖注册表，由用户手动升级验收。

## 遗留

1. **安装器彻底关闭能力实机验证**：用户升级 v0.1.57 时在检查页点“关闭当前后台并继续安装”，应能自动关掉包括 tunneld 在内的全部进程并顺利替换文件；装完需通过皮卡丘菜单重新启动后台。
2. **每日窗口任务实机验证**：修复后可正常创建；需确认开始日期、自动参数、当日互斥与预计条数提示。
3. v0.1.55 上墙跟手真机验收（四类场景 + 短尾命中率 + 点击→呈现耗时）待汇总。
4. 既有测试裂缝 1 个：`test_device_reboot` AST。
5. 任务 21-51 的 14 号剩余号码、任务 08-28 的 02 号 3 个失败号码待用户重发验收。
6. releases 中 v0.1.51、v0.1.52、v0.1.53、v0.1.55、v0.1.56 旧包文件待用户确认删除。
7. 本轮远端推送范围待用户决定。
