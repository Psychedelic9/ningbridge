# 宁桥 NingBridge

宁桥是一套自托管远程桌面部署方案。日常用 [EasyTier](https://github.com/EasyTier/EasyTier) 建立设备间的点对点连接，通过 [RustDesk](https://github.com/rustdesk/rustdesk) 操作电脑、传输文件。遇到打洞失败或手机 VPN 被占用时，改用自建 RustDesk ID。应急中继有独立的带宽和月流量上限。

**已有部署，准备从 Mac 接手？** 阅读 [macOS 接入与验收](docs/macos.md)。Mac 可作主控或被控。先单独交接私有配置和登录凭据。仓库里的地址、节点名、账期和额度都只作示例。

**准备新建部署？** 阅读 [服务端与客户端部署说明](docs/deployment.md)。这是针对指定版本和系统环境的部署工具集。执行安装脚本前请检查端口、权限、网络范围及操作边界。

## 两种连接方式

| 使用场景 | RustDesk 入口 | 公网服务器承担的流量 |
| --- | --- | --- |
| 日常办公、写代码、大文件互传 | 两端加入 EasyTier，确认目标为 `p2p`，使用被控端的专网 IP 和 TCP 21118 | 发现、打洞和心跳。画面与文件在两端之间传输 |
| P2P 暂未打通，或客户端暂时不能加入专网 | 在已配置自建服务器的 RustDesk 中输入数字 ID | 先尝试直连，失败后才使用计量中继 |

入口需手动切换。专网恢复后，断开原有中继会话，再使用专网地址建立新会话。文件传输复用同一套连接方式，无需对象存储。

### 如何判断是否直连

1. 在 EasyTier 查看目标设备状态，确认是 `p2p`。发现节点在线不能证明两台终端已经打通。
2. 通过专网地址登录，在 RustDesk 的连接详情中检查编码与延迟。直接 IP 会话依赖加密的 EasyTier 隧道，勿将 TCP 21118 暴露在公网。
3. 在 Mac 用[连接检查](tools/mac_status.py)查看专网会话、物理出口与代理状态。在 Windows 用[状态工具](tools/status.ps1)核对链路。需要确认中继用量时，对照传输前后的中继计数。

## 组件与验证范围

| 组件 | 公开版包含的内容 |
| --- | --- |
| [Linux 服务端](deploy/) | EasyTier 私有发现、RustDesk Server OSS 的 ID 与中继服务、systemd 资源限制、nftables 流量保护 |
| [Windows](tools/install-windows.ps1) | 安装前检查、无人值守设置、专网防火墙范围、[只读状态检查](tools/status.ps1) |
| [macOS](docs/macos.md) | [配对检查](tools/check_mac.py)、[EasyTier 开机服务](tools/mac_service.py)、[RustDesk 首次配置](tools/mac_rustdesk.py)、[入站限制](tools/mac_guard.py)、[连接和代理检查](tools/mac_status.py)、[恢复观察](tools/mac_recovery.py) |
| [安卓与安装包](tools/cache_clients.py) | 按平台校验安装包，通过 [USB 检查或重连](tools/check_android.py) 排查切网故障，通过 [双路径测试](tools/check_mac_scope.py) 验证 Mac 入站范围 |
| [离线测试](tests/) | 账期、配额、模板、连接判定、权限与文件完整性，不使用真实服务器 |

Windows 被控端与 Android 主控端在原部署上完成过异网桌面和双向文件传输。Apple 芯片的 Mac 已实测与 Windows 双向控制、[随机文件往返校验](tools/transfer_check.py)、安卓入站过滤、5G 重连和自建 ID 备用桌面。已验证锁屏重连与解锁、本机唤醒后的恢复，以及整机重启并首次解锁后的服务自启。Intel 实体机仍需单独验收。公开示例与原部署相互独立。

**安卓从 Wi-Fi 切到 5G 后卡住？** 退出旧桌面，等 EasyTier 中的目标电脑恢复 `p2p` 后重新连接专网地址。详见[切换网络后的检查与重连](docs/macos.md#安卓切换网络后如何重连)。

## 流量保护

示例使用 RustDesk Server OSS 1.1.16，`hbbr` 总带宽和单连接上限约 1.47 Mbps。计量服务只统计 TCP 21117 出站。默认每月 1 日 00:00（UTC+8）重置，8 GB 告警、10 GB 停止中继。直连与 ID 服务继续工作。部署前按实际流量包修改 [计量参数](deploy/quota.py)。整机用量以云服务商账单为准。

## 协作与隐私

- 只提交模板和源代码。私有配置、设备 ID、服务器信息、密码、二维码、SSH 密钥和诊断截图请留在仓库外。
- 不要把私有文件改名为示例文件。发布前检查 `git diff --cached`，历史中已跟踪的文件不会因新增忽略规则自动消失。
- 在项目根目录用 Python 3.11 或更新版本运行 `python3 -B -m unittest discover -s tests -v`。测试不需要 sudo，不会修改正在运行的服务。

本仓库使用 [Apache License 2.0](LICENSE)。EasyTier、RustDesk 和 RustDesk Server 由各自上游项目维护，各自的代码和发布包适用其原有许可。本仓库不分发它们的二进制安装包。
