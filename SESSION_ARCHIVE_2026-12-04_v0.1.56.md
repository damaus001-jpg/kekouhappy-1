# 8070 项目存档 · v0.1.56 · 2026-12-04

本次在 v0.1.55 基础上递增至 **v0.1.56**（版本规则：跳过含数字“4”的版本）。**本版已打包安装包**（2026-12-04 构建）：`releases/皮卡丘手机工作台-0.1.56-安装.exe`，204,324,956 字节，SHA256 `1f1cc6b0da39e89633091abae9c13f9b8a675b8662d40f8851b3c204fc7df4dd`；上一版正式包为 v0.1.55（v0.1.51/0.1.52/0.1.53 旧包文件待用户确认删除）。根目录 `VERSION`、`tools/PACKAGING_8070.md`、README 跟随源码版本 **v0.1.56**，客户端设备列表下方版本显示 v0.1.56。

## 本版变更（v0.1.55 之后）：安装器升级体验

用户 2026-12-04 反馈：安装升级时如果旧版后台仍在运行，会出现英文 Select action 弹窗（`DeleteFile failed; code 5. Access denied.`，替换 `runtime\python.exe` 被占用），要求改为中文，并在安装器一致的 UI 里提供“关闭后台并安装”。

- **安装器启动即检测**：`installer.iss` 在 `InitializeWizard` 读取注册表 `HKCU\Software\PhoneWorkbench8070\InstallDir`，按该目录的 `runtime\python.exe` 精确匹配进程（PowerShell `Get-CimInstance Win32_Process`，同时匹配 ExecutablePath 与 CommandLine，不触碰其它 Python 程序）；首次安装无注册表时跳过检测。
- **同风格“安装前检查”页**：检测到后台运行时，欢迎页之后插入自定义页（深色底、粉色字，与安装器主题一致），正文说明情况，提供“关闭当前后台并继续安装”和“重新检测”按钮；后台未运行时该页自动跳过。用户也可以在页面内手动关闭后点“下一步”。
- **点“下一步”自动关闭**：若后台仍在运行，`NextButtonClick` 自动执行关闭（PowerShell 枚举进程 + `taskkill /PID /T /F` 杀进程树），成功更新为“后台已关闭”；失败留在本页显示中文提示，不弹系统对话框。
- **安装前静默兜底**：`PrepareToInstall` 在目标目录确定后再次检测并尝试关闭；失败才用中文错误页提示（`BackendPrepareFailed`）。
- **中文消息补全**：`Chinese.isl` 补齐 Inno 内建占用/替换错误消息（`AbortRetryIgnoreSelectAction`、`AbortRetryIgnoreRetry`、`FileAbortRetryIgnoreSkipNotRecommended`、`ErrorReplacingExistingFile` 等），即使极端情况出现替换失败弹窗也不再是英文。`English.isl` 同步新增自定义消息。
- 应用功能源码与 v0.1.55 一致（本版仅安装器与版本号变化）。

## 验证与打包

- UI 预览验证：用 ISCC `/DUIPreview` 编译临时预览版并自动截图确认“安装前检查”页（中文文案、同风格深色底/粉色字、两个按钮、底部上一步/下一步/取消）；预览不安装任何文件，未点击关闭/安装按钮。
- 检测脚本实测：准确识别 D 盘后台 3 个 `runtime\python.exe` 进程（退出码 1）；确认预览无残留进程、8070 后台（PID 27004）持续正常运行。
- ISCC 编译通过（正式构建）；全新 stage `8070-0.1.56-20261204-105135`、`--host-only`；报告 `project=8070`、`version=0.1.56`、`pikachu_host_only=true`、`runtime_data_bundled=false`、`payload_files=17881`。
- 隔离检查通过（版本 0.1.56）；中英文安装验证器按规范检测到现存同 AppId 安装（D 盘 v0.1.55）后拒绝覆盖注册表；由用户下次手动升级时验证新检查页。
- 专项回归：工作台访问/网关 125 项全过；workspace-access 与 theme Node 测试通过；JS 语法通过。
- 客户端设备列表下方版本显示更新为 v0.1.56。

## 遗留

1. **安装器新检查页的真机验证**：需用户下次运行 v0.1.56 升级包时确认（后台运行中应出现中文检查页；“关闭当前后台并继续安装”应自动关闭后台并继续，安装后需通过皮卡丘菜单重新启动后台）。
2. v0.1.55 上墙跟手真机验收（四类场景 + 短尾命中率 + 点击→呈现耗时）仍在进行/待汇总。
3. 既有测试裂缝 1 个：`test_device_reboot` AST 提取错误。
4. 任务 21-51 的 14 号剩余号码、任务 08-28 的 02 号 3 个失败号码待用户重发验收。
5. USB 断连根因观察；皮卡丘宿主 Electron OOM 暂不处理。
6. releases 中 v0.1.51、v0.1.52、v0.1.53 旧包文件待用户确认删除。
7. 本轮远端推送范围待用户决定。
