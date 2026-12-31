# 新部署说明

已有正常工作环境，仅要接入 Mac 时请直接阅读 [Mac 交接指南](macos.md)。不要把这里的示例参数覆盖到已有设备上。

## 1. 规划和准备

这组脚本面向 Linux x86_64 服务端、Windows x64、Android ARM64 主控端和可双向使用的 Mac。服务端依赖 systemd、nftables、iproute2、Python 3.11+ 和系统 Python 可用的 `cryptography`。脚本中固定了命令路径、系统账户和服务目录。新建前核对宿主机环境和现有规则，建议先用临时环境验证。

| 范围 | 端口 | 用途 |
| --- | --- | --- |
| 公网服务器 | TCP、UDP 11010 | EasyTier 私有发现 |
| 公网服务器 | TCP 21115、TCP 和 UDP 21116 | 自建 RustDesk ID 与 NAT 协调 |
| 公网服务器 | TCP 21117 | 限额中继 |
| 被控端的专网地址 | TCP 21118 | 直接 IP 访问，仅限指定终端 |
| 本机回环地址 | TCP 15888 | EasyTier 管理接口 |

服务器不需要面向公网开放 21118、21119 或 15888。云防火墙、宿主机防火墙和现有应用的端口占用需要分别检查。不要清空整个规则集。

示例专网为 `10.203.85.0/24`，Windows、Mac 和 Android 分别使用尾号 11、12、13。节点名和子网参与 Windows 防火墙范围、状态工具和配对校验。更改时请同步更新所有引用，尤其是防火墙允许地址及其补集。示例中的 `192.0.2.10` 是文档地址。

## 2. 服务端

先检查 [provision.py](../deploy/provision.py)、[服务单元](../deploy/) 和 [quota.py](../deploy/quota.py)。设置 `WARN`、`HARD`、`RESET_DAY` 和 `RESET_TIME`，其中 0 < WARN < HARD，日期支持每月 1–28 日，时间按 UTC+8。带宽配置与安装脚本的校验值需要一致。账期和额度应在首次初始化前确定。

在一个仅管理员可写的干净暂存目录中准备以下文件，勿复制整个私有工作区。

| 内容 | 暂存位置 |
| --- | --- |
| 仓库中 `deploy/` 下的脚本、规则和服务文件 | 暂存目录根部 |
| [discovery.toml.example](../easytier/discovery.toml.example) 和 [hbbr.env.example](../rustdesk/hbbr.env.example) | 同一目录，保留文件名 |
| [EasyTier Linux x86_64 v2.7.2](https://github.com/EasyTier/EasyTier/releases/tag/v2.7.2) 的 `easytier-linux-x86_64-v2.7.2.zip` | `et-verified.zip` |
| [RustDesk Server OSS 1.1.16](https://github.com/rustdesk/rustdesk-server/releases/tag/1.1.16) 的 `rustdesk-server-linux-amd64.zip` | `rd.zip` |

确认当前目录内容可信后，按下列顺序操作。准备脚本会核对发布包摘要、检查冲突、创建系统账户及私有目录，生成独立密钥和初始账本。它仅适合新建环境。若部分失败，先检查已经创建的资源，不要重复覆盖。

```sh
sudo /usr/bin/python3 -IB provision.py
sudo systemctl daemon-reload
sudo systemctl enable --now pr-et.service pr-id.service pr-quota.service
sudo /usr/bin/python3 -IB /srv/personal-remote/quota.py status
```

`pr-edge` 由其他单元拉起，`pr-hbbr` 由 `pr-quota` 根据剩余额度控制。不要单独启用中继。临时暂停中继时停止 `pr-quota`，恢复时启动同一单元。变更账本或额度前先停服务、备份并核实迁移方案，避免丢失当期计量。

## 3. 终端私有文件

在受限的本机目录准备资料。Windows 脚本默认读取工作区下的 `配对资料/`，必须关闭权限继承，只给本人、SYSTEM 和本机管理员访问。该目录已经由 Git 忽略。分发到 Mac 时将专用副本放在 Git 工作区之外。

- 从 [设备模板](../easytier/device.toml.example) 生成 `Windows.toml`、`Mac.toml` 和 `Android.toml`，设置三个不同的设备名及对应虚拟地址。两条 peer 指向同一台服务器，分别使用 TCP 和 UDP。
- 在安全通道内取得服务器 `/etc/personal-remote/easytier.toml` 中的组网名称和组网密码，以及 `/etc/personal-remote/et.pub` 中的发现节点公钥。只传递终端所需字段，不要复制发现节点的私钥。
- 从 [RustDesk 模板](../rustdesk/server.json.example) 创建 `RustDesk.json`。host 和 relay 使用相同的服务器地址，api 留空，key 来自 `/var/lib/personal-remote/hbbs/id_ed25519.pub`。不要复制旁边的私钥。
- 参考 [管理参数模板](../tools/server.local.json.example) 创建 `server.local.json`，填入相同的服务器 IPv4、SSH 用户名及本机 `.ssh` 下的私钥文件名。状态查询需要预先可信的主机指纹和执行指定只读计量命令的权限。不要把私钥放入这个文件。
- 在 Python 3.11+ 环境安装 Pillow、ReportLab，运行 `python tools/make_pairing.py` 校验配置并生成导入串及二维码。生成文件同样属于私有资料。

## 4. Windows 与 Android

Windows 需要 64 位 Windows PowerShell 5.1，且尚未安装本方案涉及的服务。先运行 `python tools/fetch_windows.py`。将校验后的 EasyTier ZIP 解压至 `artifacts/et-cli/`，保留解压目录 `easytier-windows-x86_64`。RustDesk 安装包保留在 `artifacts/`。

在管理员会话中审阅并执行 [安装脚本](../tools/install-windows.ps1)。它会注册服务、创建虚拟网卡、限制入站来源、配置无人值守，并在受限目录生成永久密码。脚本通过厂商命令行配置密码，本机进程审计可能记录命令参数。不要将安装机的原始审计记录公开。安装完成后用 `tools/status.ps1 -LocalOnly` 做本机检查，或用根目录的状态快捷方式同时检查服务器。

运行 `python tools/cache_clients.py` 取得客户端并校验。在 Windows 运行 `tools/bundle.ps1` 为各平台生成独立子目录。只交付目标设备的两个安装包、对应 TOML 和 RustDesk 导入串。接入 Android 时启动 EasyTier、授权建立专网、导入 RustDesk 设置，保留强制中继关闭。手机作为主控时，文件可在 RustDesk 自带工作区内收发。

## 5. Mac

按[独立接入说明](macos.md)校验对应芯片的 DMG 和私有配置。Mac 控制 Windows 不需要打开自己的 21118。作为被控端时，使用独立永久密码和官方系统服务。先在自建 ID 路径验证，再检查入站范围和专网直连。不可让 GUI 和常驻服务用同一份身份同时组网。

## 6. 验收与维护

使用异地网络分别测试专网地址和自建 ID。查看对端状态、连接类型、显示分辨率及传输前后的服务端计数。用新建随机文件做双向校验，不要使用私人文档做样本。

[基础配额测试](../deploy/check_quota.py) 与 [中继进程测试](../deploy/check_relay_limit.py) 需要单独的 Linux 网络命名空间和临时账本。后者还需要已安装的服务二进制文件和专用账户。日常开发请使用仓库的离线单元测试。不要直接调整生产配额验证断流。
