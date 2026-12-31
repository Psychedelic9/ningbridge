# macOS 接入与验收

适用于已经运行的宁桥部署。只操作这台 Mac 和明确配对的终端。无需登录云主机、运行 `deploy/`、更换密钥或调整账本。仓库内的地址、节点名、额度和账期都是示例。

## 选入口

| 目标 | 日常入口 | 备用入口 |
| --- | --- | --- |
| Mac 控制 Windows | 确认 Windows 为 `p2p`，使用 Windows 专网地址及 TCP 21118 | Windows 在自建 RustDesk 的 ID |
| Windows 或安卓控制 Mac | 完成下方权限、永久密码和入站过滤，在对端使用 Mac 专网地址及 TCP 21118 | Mac 在同一自建服务器的 ID |
| 双向传文件 | 从已认证的桌面菜单选择「传输文件」，或用文件传输入口 | 同一 ID 可用于传文件，可能消耗中继额度 |

ID 连接会先尝试直连。只有出现中继会话才按中继计量。切换路径时结束原会话再重新连接。不要将 TCP 21118 或管理端口 15888 映射到公网。

## 1. 准备交接资料和客户端

将对应芯片的四个文件放入仓库外仅本人可读的目录。下面假定目录为 `$HOME/NingBridge-Private`。原始压缩包也包含敏感信息。所有命令在仓库根目录以桌面用户执行，需 Python 3.11+。在 Mac 上先用 `python3 -V` 确认版本。

- `Mac.toml` 提供组网身份、专网地址及发现节点公钥。一份身份同时只能有一个在线实例。
- `RustDesk导入.txt` 提供自建 ID 服务器、中继和公钥。它不含设备密码。
- 两个 DMG 分别来自 [EasyTier 2.7.2](https://github.com/EasyTier/EasyTier/releases/tag/v2.7.2) 和 [RustDesk 1.5.5](https://github.com/rustdesk/rustdesk/releases/tag/1.5.5)。

Windows 的 ID 和密码另行保管。被控 Mac 使用独立密码。不要在聊天、命令行参数、仓库或截图中放入它们。Mac 不需要服务端私钥或其他终端的 TOML。

```sh
PAIR="$HOME/NingBridge-Private"
CHIP=apple-silicon
chmod 700 "$PAIR"
python3 -B tools/check_mac.py "$PAIR" --chip "$CHIP"
```

Intel 改为 `CHIP=intel`。如果只有两份配置，先去掉 `--chip "$CHIP"`。用 `python3 -B tools/cache_clients.py --"$CHIP"` 获取固定版本的 DMG。下载位于 `安装包/` 的对应平台子目录，添加 `--verify` 可离线复核。任何摘要或芯片校验失败时先停止。

将已核验的两个应用放到「应用程序」。遇到既有应用或配置，请先核对当前用途，避免覆盖。校验签名和公证，任一命令失败时停止，不要移除隔离标记或关闭 Gatekeeper。

```sh
for app in /Applications/easytier-gui.app /Applications/RustDesk.app
do
  codesign --verify --deep --strict "$app" || break
  spctl --assess --type execute --verbose "$app" || break
done
```

本指南的工具沿用项目的私有 IPv4 /24、Windows/Mac/安卓分别为第 11、12、13 个地址的分配规则。地址由私有配置计算。上线前必须在现有终端核对实际分配。如果使用不同规划，先调整 `tools/desktop_probe.py` 中的映射和测试，勿用推算值尝试其他主机。

## 2. 首次配置 Mac 主控端

**新装 RustDesk，首次启动前**运行初始化。它只创建私有的 RustDesk2.toml，已有配置或进程时会退出。启用键鼠、剪贴板和文件传输，关闭局域网发现、隧道、终端、摄像头、远程配置、强制中继和直接 IP，限制为仅永久密码。此时尚未设置密码。

```sh
python3 -B tools/mac_rustdesk.py "$PAIR" --initialize
open /Applications/RustDesk.app
```

已有 RustDesk 时跳过初始化，通过其网络设置导入私有导入串，确认 ID 和中继都指向自己的部署、API 留空、密钥匹配。可运行 `python3 -B tools/mac_rustdesk.py "$PAIR"` 检查。注册成功后用 `--note` 在私有目录新建仅本人可读的 `Mac连接信息.txt`，含专网入口和备用 ID，不含密码。此文件不覆盖旧记录。

**EasyTier 使用一种启动方式即可**。已有手工运行的 EasyTier 时，先退出对应实例并确认没有地址冲突。以下方式使用[签名应用内置的核心](https://github.com/EasyTier/EasyTier/blob/v2.7.2/easytier-gui/src-tauri/src/main.rs)，安装后无需再启动 GUI 组网。

```sh
python3 -B tools/mac_service.py "$PAIR"
python3 -B tools/mac_service.py "$PAIR" --install
python3 -B tools/cache_clients.py --"$CHIP" --cli
python3 -B tools/mac_status.py "$PAIR" --probe-windows
```

- 第一条检查签名、版本、配置、进程和端口。第二条通过 macOS 管理员对话框安装 `org.ningbridge.easytier`，在 `/Library/Application Support/NingBridge` 放置 root 专用的应用和配置副本。不会更新已有副本。管理接口只监听回环地址，关闭 Magic DNS，不导出本地网段。不要在不受信任的多用户环境开放本机管理接口。
- 后两条使用单独的上游 CLI 压缩包。固定校验整包 SHA-256 后，仅以当前用户运行状态客户端。独立工具的签名与公证情况可能和 DMG 不同。系统若阻止它，保留系统保护，改用已信任的客户端或在对端验证。
- 确认目标而非仅发现节点显示 `p2p`。状态工具核对本机地址、实际隧道、加密认证、各连接的外层路由、网络设置和 RustDesk 套接字。登录前握手只证明服务可达。

用 `python3 -B tools/mac_status.py "$PAIR" --desktop` 打开 Windows 桌面，或用 `--files` 打开文件传输。密码仅在 RustDesk 窗口输入。若对端离线、路径不明或不是 P2P，工具会拒绝自动打开。此时先排障，或手动使用备用 ID。

## 3. Mac 被控端与无人值守

按 [RustDesk 的 Mac 说明](https://rustdesk.com/docs/en/client/mac/) 完成系统授权。在「隐私与安全性」中检查[录屏与系统录音](https://support.apple.com/guide/mac-help/control-access-screen-system-audio-recording-mchld6aa7d23/mac)与[辅助功能](https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac)。如果 RustDesk 提示或键盘受限，按需允许输入监控。按系统提示退出并重新打开应用。文件测试使用独立目录，避免授予不必要的完全磁盘访问权限。

1. 在 RustDesk 主窗点击「安装」以安装官方系统服务，本机批准。确认允许其后台运行。安装可能断开已有会话，先结束传输。
2. 在「设置 → 安全」解锁设置，设置独立、随机且足够长的永久密码，仅允许永久密码认证。保持直接 IP 关闭。先用另一终端的自建 ID 连接验证无人值守。
3. 运行 `python3 -B tools/mac_status.py "$PAIR"`，确认守护进程与会话代理运行、已注册、已配置永久密码。启动项已安装、配置存在、远端成功登录是三项独立证据。
4. 如需专网直连，先完成下一节。无法安全限制来源时继续使用自建 ID。

## 4. 直连入站范围

防火墙工具专用于保留 macOS 默认 PF 通配锚点且无其他 21118 服务的机器。安装前检查本机安全软件及自定义 PF 策略。工具只在独立子锚点 `com.apple/org.ningbridge.direct` 添加拒绝规则，不改主规则集，不添加放行规则，不自动启用 RustDesk 监听。它拦截非 Mac 专网目标、非指定来源、反向路由不匹配的 IPv4 和所有 IPv6 的入站 TCP 21118。其他系统策略仍可能拒绝连接。

若有一部配对的安卓手机，接入 USB、批准 ADB、打开 EasyTier，确保手机与 Mac 在同一 Wi-Fi /24。安卓验证工具使用 Android SDK 的 `adb -d`，核对项目固定 APK 的摘要和 VPN 所属应用。默认只读检查，`--probe` 会建立一次未登录连接。某些 Android 版本不提供所需的网络字段或安装包读取权限，此时需在端上手动验证。

```sh
python3 -B tools/check_android.py "$PAIR" --probe Windows
python3 -B tools/check_mac_scope.py "$PAIR" baseline
python3 -B tools/mac_guard.py "$PAIR"
python3 -B tools/mac_guard.py "$PAIR" --install
python3 -B tools/check_mac_scope.py "$PAIR" filtered
```

`baseline` 和 `filtered` 需要 RustDesk 直接 IP **保持关闭**。它们暂时绑定两条路径上的 21118，只向已核对的手机返回随机字节，随后关闭。先证实两条路径都可达，再确认专网成功、Wi-Fi 被阻断、专网仍成功。安装步骤会要求管理员授权，在开机时重新加载该锚点，并保留独立的 PF 启用引用。若测试失败，保持直接 IP 关闭。

验证通过后再在 RustDesk「安全」打开「直接 IP 访问」，端口保留 21118。用以下命令检查真实握手，再分别在 Windows 和安卓手工登录，验证看到桌面、键盘、鼠标和文件传输。

```sh
python3 -B tools/check_mac_scope.py "$PAIR" live
python3 -B tools/check_android.py "$PAIR" --probe Mac
```

加载标记仅表明上次加载成功。PF 与 RustDesk 独立启动，启动次序没有保证。重启、网络变化或 VPN、系统防火墙重载后要再次验证。若不能接受启动窗口或规则被移除的风险，保持直接 IP 关闭。

```sh
python3 -B tools/mac_guard.py "$PAIR" --verify-active
```

这条命令要求 macOS 管理员授权，只读检查 PF 是否启用、系统通配锚点是否存在、独立锚点中的规则和信任表是否与当前配对资料一致。只显示结论，不显示来源地址，不重载任何规则。检查通过后仍应从已配对终端复测实际的允许和拒绝路径。

## 5. 代理、VPN 与备用路径

登录期间重新运行 `python3 -B tools/mac_status.py "$PAIR"`。内层目标路由应进入拥有 Mac 专网地址的虚拟接口，外层对端及自建服务器路由应落在物理网卡。确认存在对应 21118 的实际桌面或文件连接，未观察到与已配置代理端口匹配的连接或 21117 中继连接。系统代理开关本身说明不了远程流量路径。

`Outer paths` 列出当前已认证的各条 P2P 连接。`same subnet` 表示外层对端落在本机物理网卡的直连网段。`public endpoint` 表示存在公网端点。同一对设备可能同时拥有两种路径。公网端点本身不能证明设备在两个网络，单看列表也不能确定哪条承载了桌面数据。异网验收时让一端明确离开原局域网，关闭该端其他仍连在原网的上行链路，重新连接桌面后再测。保留测试设备的实际接入方式，分别记录同网和异网结果。

在桌面空闲和画面变化时分别运行 `python3 -B tools/mac_status.py "$PAIR" --sample Android`，也可将目标改为 `Windows`。工具只读观察约五秒，按外层路径汇总 EasyTier 收发字节数，包含心跳和同一对端的其他传输。若连接集合发生变化或计数器回退，等网络稳定后重测。流量增加不能替代画面和键鼠验收。

工具只对可识别的物理出口给出通过结果。透明代理、网络扩展、网关和未来切换的 VPN 需要另行核验。在具体 VPN 客户端按需为这两个应用、私有网段和自建服务配置直连例外。不要关闭全局安全保护。切换网络、打开 VPN 后重测，必要时对照代理日志和本机连接计数。

`python3 -B tools/mac_status.py "$PAIR" --test-relay` 使用自建 ID 协调端口和两条配对的中继连接测试约 64 KiB 加协议开销，计入实际流量。它不会发起桌面登录或变更额度。真正的备用测试应另开 ID 会话，记录 RustDesk 显示的直连或中继类型。恢复专网后重新用专网地址连接。

### 安卓切换网络后如何重连

Wi-Fi 切到 5G 时，已有桌面可能停在最后一帧。即使 EasyTier 已经重新直连，RustDesk 的旧会话也可能已经断开。

1. 在手机上断开卡住的 RustDesk 会话，确认移动数据可用。打开 EasyTier，查看顶部选中的原网络。若显示「已停止」，在**「网络编辑」页面向上滑动，直到露出底部的「运行网络」按钮**，点一次。若系统请求 VPN 权限，在手机上核对应用后确认。已运行的网络无需重复启动。
2. 等到目标电脑显示 `p2p`。仅有发现节点在线还不够。切回 RustDesk，用原专网地址和 21118 端口重新连接，检查画面更新及键鼠。不要把本地 Wi-Fi 地址当作专网入口。
3. 看不到目标时，核对 EasyTier 组网状态、VPN 授权、两款应用的移动数据和后台运行权限。若 USB 工具提示 `EasyTier stopped`，按第一步在手机启动原网络。若专网仍未恢复，待其他传输结束后，在 EasyTier 中停止再启动原网络。无需重新导入密钥。
4. 两台电脑都不可达时优先检查手机网络。只有一台不可达时重点检查该电脑的电源、EasyTier、RustDesk 服务和直连权限。需要应急连接时手动使用自建 ID，留意会话是否走中继。

手机已通过 USB 授权时，可在 Mac 选择以下命令。每条命令单独使用即可。将目标换成 `Windows` 可检查另一台电脑。切回 Wi-Fi 时使用 `--transport wifi`。

```sh
# 只检查安装包和手机报告的专网路由
python3 -B tools/check_android.py "$PAIR" --transport cellular
# 等待移动网络稳定并检查登录前握手，不打开桌面
python3 -B tools/check_android.py "$PAIR" --transport cellular --probe Mac --wait 30
# 通过上述检查后，在手机的 RustDesk 中发起一次新的直连
python3 -B tools/check_android.py "$PAIR" --transport cellular --open Mac --wait 30
```

`cellular` 包括 4G 和 5G。握手前后若网络类型发生变化，工具会重新检查。`--wait` 控制重试时间，最多尝试五次，单次系统命令可能另有耗时。仅 `--open` 会请求打开应用，已保存的凭据可能自动登录。传文件时在该命令后添加 `--files`。工具不接收密码，不会自动改用 ID 或强制中继。握手通过后仍需在应用中核对画面和操作。

## 6. 文件、画质和恢复场景

**文件**。选择新的仓库外目录。用 RustDesk 只发出 `outbox` 内的随机文件，再从远端把同名文件收进空的 `return` 目录。双向传输必须实际发生。校验工具比较独立文件、长度、原件清单及 SHA-256，不能单凭本地散列证明网络路径。Windows 上也可用 `Get-FileHash -Algorithm SHA256` 复核。

```sh
TEST="$HOME/NingBridge-Transfer-Test"
python3 -B tools/transfer_check.py create "$TEST" --mib 8
python3 -B tools/transfer_check.py verify "$TEST"
```

**画质**。在远程会话的显示菜单核对远端选中分辨率，启用「显示质量监测」。在相同网络与画质下分别记录静止和动态内容的编解码、FPS、Delay、取样数和时间。面板延迟、EasyTier RTT、登录前首包时间及完整键鼠响应时间需分开记录。测试结束可关闭面板。

**记录方式**。将下面的表格复制到仓库外填写。选择 1920×1080 或更高分辨率，在约一分钟内等间隔采样至少十次。分别计算平均值、最小值与最大值。无法读取的项目留空，不能将同网的帧率和延迟套用到移动网络。

| 测试条件 | 实际路径与编码 | 分辨率 | FPS | 面板 Delay | EasyTier RTT | 画面、键鼠、文件结果 |
| --- | --- | --- | --- | --- | --- | --- |
| Mac 与 Windows 同网 | | | | | | |
| Mac 与 Windows 异网 | | | | | | |
| 安卓移动网络控制 Mac | | | | | | |
| 自建 ID 备用入口 | | | | | | |

**恢复**。工具只观察系统状态，不主动锁屏、休眠或重启。保存工作，安排本机人员配合后再操作。

```sh
python3 -B tools/mac_recovery.py "$PAIR" --mark
python3 -B tools/mac_recovery.py "$PAIR" --watch 300
python3 -B tools/mac_recovery.py "$PAIR" --compare
```

- `--mark` 只新建本地时间基线，保留至测试结束。重复验收前将旧的 `mac-recovery.local.json` 移出该目录。观察期间从另一端保持控制，主动锁屏，再尝试断开和重新连接。分别核对锁屏画面、键鼠操作和解锁后画面。TCP 存在不能证明远端输入可用。
- 单独区分熄屏与真实睡眠。进入睡眠后可以失联。由本机唤醒，检查服务、隧道、真实登录与文件传输。[网络唤醒](https://support.apple.com/guide/mac-help/share-your-mac-resources-when-its-in-sleep-mh27905/mac)不保证远程桌面连接能唤醒所有设备。比较工具只将完整唤醒计作恢复。
- 重启前单独取得同意。FileVault 开启时计划好首次解锁，不要关闭磁盘加密或假定 RustDesk 能操作预启动解锁页。参考 [Apple 的 FileVault 管理说明](https://support.apple.com/guide/security/managing-filevault-sec8447f5049/web)。解锁后执行 `--compare`、状态工具和真实入站检查，重新验证两端登录，无需手动启动应用才算自启验收通过。

## 7. 停用与维护

先在 RustDesk 中关闭直接 IP，确认 21118 已无监听。需要停用被控时，通过官方客户端停止或卸载后台服务，按需在系统设置收回权限。保留私有备份。以下命令只用于已安装本指南中对应组件的机器，按需单独执行。

```sh
sudo launchctl bootout system/org.ningbridge.direct
sudo pfctl -a com.apple/org.ningbridge.direct -F rules
sudo pfctl -a com.apple/org.ningbridge.direct -F Tables
sudo sh -c 'pfctl -X "$(cat /var/run/org.ningbridge.direct.token)"'
sudo launchctl bootout system/org.ningbridge.easytier
```

`bootout` 不会删除启动文件。长期停用时，将对应的 `org.ningbridge.*.plist` 从 `/Library/LaunchDaemons` 移到仅 root 可访问的备份目录。确认释放的是本工具自己的引用后，再移走对应的 `/var/run/org.ningbridge.direct.*` 状态文件。不要执行全局 `pfctl -d`、清空规则集或覆盖系统 PF 配置。升级时保留原始配对资料并核对已安装的 root 副本，不能只替换应用程序目录内的 GUI。
