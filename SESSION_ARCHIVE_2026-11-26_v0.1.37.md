# 8070 项目存档 · v0.1.37 · 2026-11-26

本次在 v0.1.36 基础上递增至 **v0.1.37**（版本规则：跳过含数字“4”的版本）。**本版未打包安装包**：v0.1.37 源码已热更新到本机 D 盘安装版验证；最新正式安装包仍为 v0.1.36。客户端设备列表下方版本显示按约定跟随最后打包的安装包版本，保持 **v0.1.36**；根目录 `VERSION`、README、`tools/PACKAGING_8070.md` 跟随源码版本 **v0.1.37**。

## 本版源码变更

### 设备掉线防护（内置脚本 + 页面入口）

- 新增 `iphone_batch/usb_stability.ps1`：内置通用脚本（UTF-8 BOM，PowerShell 解析通过）。运行时逐步中文说明“正在做什么 / 目的 / 影响”，自动检测并请求管理员权限（UAC）。执行内容：
  1. 电源计划关闭“USB 选择性挂起”（AC+DC，标准 GUID）；
  2. 关闭“USB 3 链路电源管理”；
  3. 关闭“PCI Express 链接状态电源管理”；
  4. 动态枚举本机所有 USB 集线器（按 `CompatibleIds` 匹配 `USB20_HUB/USB30_HUB`，不写死型号）并写入注册表禁用选择性挂起；
  - 结尾提示“建议重启电脑完全生效”，按回车才关闭窗口。
- `dashboard.py`：新增 `POST /api/usb-stability/run`（仅授权客户端可调），用 ShellExecuteEx `runas` 启动 PowerShell 运行内置脚本，返回提示文案；用户取消 UAC 返回明确错误。
- `web/workspace.html`：实时画面板块 i 弹窗“显示开发者入口”下方新增按钮“防止设备掉线（USB 省电修复）”+ 说明文字（打开前说明作用、UAC、按脚本窗口提示操作、完成后重启）。
- `web/dashboard.js`：按钮事件（deviceRequest + notice）。
- 回归：PowerShell 解析 OK、`py_compile` OK、`node --check` OK；`test_dashboard` 13 项、`test_sms_tasks`+`test_workspace_service` 55 项全过。

## 本次会话关键背景（供下次会话接续）

1. **本机 USB 掉线根因**（2026-11-25/26 排查结论）：
   - Apple WUDF 驱动在 18 台并发负载下反复崩溃：系统事件 **10116**（“用户模式驱动已损坏”）36 小时内 171 次（10:21/10:50/16:56/17:12/17:15 成波），另有 10115（18 次）、10110（6 次）；这是设备 3、6、7 及“3 台手机从扩展坞断开”的直接原因；
   - 两个扩展坞集线器（VID_1A86&PID_8095 四口、VID_1A86&PID_809E）当前均以 **USB 2.0 模式**枚举（`CompatibleIds=USB\USB20_HUB`，3.0 模式应为 USB30_HUB）；18 台 iPhone 全走 USB 2.0 上游（480Mbps 共享）是带宽压力来源；iPhone 均为 Lightning（单台上限 USB 2.0）——这是用户确认的瓶颈之一；
   - hub 端口 2 残留“未知 USB 设备(端口重置失败)”Error 设备（ProblemCode 43，LastArrival 2026-11-25 18:07）；
   - 主板为 Intel xHCI（9D2F）+ ROOT_HUB30，存在 USB 3.0 能力；有 UCM-UCSI ACPI 设备（ACPI\USBC000）证明 Type-C 口支持数据；但用户机器疑似组装机，外壳无蓝色口；主板具体物理 3.0 口待实测。
2. **已做的系统修复（2026-11-26 完成，重启后完全生效）**：
   - powercfg：USB 选择性挂起、USB 3 链路电源管理、PCIe 链接状态电源管理全部关闭（AC+DC）；
   - 注册表：两个 hub 全部端口键 `SelectiveSuspendEnabled=0`、`EnableSelectiveSuspend=0`；
   - 效果初报：设置后至会话结束，10116 零新增（观察窗口约 2.5 小时，需继续观察）。
3. **用户即将执行**：重启电脑 + 重启工业集线器。

## 遗留项清单（下次会话优先接续）

1. **重启后验证**：电脑与集线器重启后，检查 10116 是否零新增；检查 18 台 usbmux 在线；hub 端口 2 的 Error 残留可在设备管理器卸载后“扫描检测硬件改动”清除。
2. **USB 3.0 口实验（搁置）**：用户暂无 Type-C 转 USB-A 转接器。待有转接器后：把 8095 上行线插 Type-C 口（或逐个换主板 A 口），复查 `CompatibleIds` 是否变 `USB30_HUB`；若仍 20_HUB，检查上行线是否 9 针 3.0 线。判断命令：`Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match "VID_1A86" } | ForEach-Object { Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName "DEVPKEY_Device_CompatibleIds" }`。
3. **v0.1.37 正式打包（待用户实机验证后）**：全新 stage + `--host-only` 构建、中英文验证（本机有现存安装，验证器按规范拒绝覆盖登记，由用户手动升级）、`releases/` 按规则只保留当前交付包；注意构建白名单：`usb_stability.ps1` 为已跟踪新文件，`git ls-files` 自动纳入，但打包前仍需核对载荷清单包含该文件。
4. **设备 10、11、18“未确认短信列表页面”失败未定位**：鼠标正常、事后截图为正常英文列表页；疑似任务运行时手机不在短信列表页或 AX 读屏差异。建议产品层增加“发送失败瞬间保存读屏快照+截图”，下次复现即可定位（B4 文案已改为可行动提示）。
5. **USB 掉线后 HID 静默失效**：现有 hid_rebuild 只覆盖 backboardd “ignoring digitizer event/unsupported service”场景；USB 掉线重建后 HID 未恢复场景未覆盖，暂靠手动“重新连接此设备”。
6. **历史实机遗留不变**：设备画面持续 30 秒超时未解决；设备 5 坐标触控偶发失效（backboardd 拒绝 digitizer）未根治；上游 pymobiledevice3 锁定 11.50.3。
7. **工作文件**：根目录两个未跟踪 txt（`短信任务_2026-11-25-11-01_剩余55个号码.txt`、`…第43条_核对后决定.txt`）为业务数据，不提交 Git；桌面 `未发送号码83个.txt` 同。
8. **重复发送事故对账**：2026-11-25 下午两个同名单任务造成 14 个号码收到两条短信（用户已知）；v0.1.36 起新建任务自动剔除当天已发号码，页面可导出剔除清单。

## 边界

- 未发送短信、未代发真实输入；短信任务均为用户创建并确认。
- 系统电源设置修改经用户明确要求执行（管理员提权），可随时通过同一脚本/电源计划手动恢复。
- 未修改平级 VNC 项目；皮卡丘宿主由皮卡丘项目另行交付。
- 远端推送范围按用户当次授权执行；GitHub 仓库项目描述（About）不更改。
