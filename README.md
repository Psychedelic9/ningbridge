# 宁桥 NingBridge

宁桥是一套自托管远程桌面部署方案。日常用 [EasyTier](https://github.com/EasyTier/EasyTier) 建立设备间的点对点连接，通过 [RustDesk](https://github.com/rustdesk/rustdesk) 操作电脑、传输文件。遇到打洞失败或手机 VPN 被占用时，改用自建 RustDesk ID。应急中继有独立的带宽和月流量上限。

**已有部署，准备从 Mac 接手？** 阅读 [macOS 接入与验收](docs/macos.md)。真实配置和登录凭据应单独安全交接。仓库里的地址、节点名、账期和额度都只作示例。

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
3. 用 [Windows 状态工具](tools/status.ps1) 或服务端计量命令，对照传输前后的中继计数。仅在中继时，下行体验才会受服务器出口限制。

## 组件与验证范围

| 组件 | 公开版包含的内容 |
| --- | --- |
| [Linux 服务端](deploy/) | EasyTier 私有发现、RustDesk Server OSS 的 ID 与中继服务、systemd 资源限制、nftables 流量保护 |
| [Windows](tools/install-windows.ps1) | 安装前检查、无人值守设置、专网防火墙范围、[只读状态检查](tools/status.ps1) |
| [Android 与 macOS](tools/cache_clients.py) | 按平台获取上游安装包、校验 SHA-256、生成配对包及 [Mac 离线检查](tools/check_mac.py) |
| [离线测试](tests/) | 账期切换、额度状态、模板约束和 Mac 配对检查，不使用真实服务器 |

Windows 被控端和 Android 主控端在原部署上完成过异网桌面与双向文件传输验证。macOS 的两种架构已核对安装包和配对文件，实体机连接、权限和重启恢复仍待验证。公开示例与原部署相互独立，尚未在一台全新主机上重跑全部安装流程。

## 流量保护

示例使用 RustDesk Server OSS 1.1.16，`hbbr` 总带宽和单连接上限约 1.47 Mbps。计量服务只统计 TCP 21117 出站。默认每月 1 日 00:00（UTC+8）重置，8 GB 告警、10 GB 停止中继。直连与 ID 服务继续工作。部署前按实际流量包修改 [计量参数](deploy/quota.py)。整机用量以云服务商账单为准。

## 协作与隐私

- 只提交模板和源代码。私有配置、设备 ID、服务器信息、密码、二维码、SSH 密钥和诊断截图请留在仓库外。
- 不要把私有文件改名为示例文件。发布前检查 `git diff --cached`，历史中已跟踪的文件不会因新增忽略规则自动消失。
- 在项目根目录用 Python 3.11 或更新版本运行 `python3 -B -m unittest discover -s tests -v`。测试不需要 sudo，不会修改正在运行的服务。

本仓库使用 [Apache License 2.0](LICENSE)。EasyTier、RustDesk 和 RustDesk Server 由各自上游项目维护，各自的代码和发布包适用其原有许可。本仓库不分发它们的二进制安装包。
