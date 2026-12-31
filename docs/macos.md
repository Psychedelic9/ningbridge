# 从 Mac 接手

这份指南适用于已有自建服务器和 Windows 被控端的环境。建议先验证 **Mac 控制 Windows**，再在需要反向控制时配置 Mac 被控端。已有服务器无需重装。公开仓库没有现网地址、专网密钥和任何登录密码。

## 1. 代码与配对资料分开交接

从仓库下载代码。通过可信的本地通道单独取得对应芯片的 Mac 配对包，放在仓库外，例如 `~/NingBridge-Private`。同一个 Mac 身份只能由一台在线设备使用。两套芯片安装包共用同一份 Mac 配置，不可据此把两台 Mac 同时接入。

| 文件 | 用途 |
| --- | --- |
| `Mac.toml` | EasyTier 私有网络身份、虚拟地址和发现节点公钥。包含组网秘密 |
| `RustDesk导入.txt` | 自建 ID 服务器、中继地址、服务器公钥 |
| 两个 DMG | 对应芯片的 EasyTier 与 RustDesk 客户端 |

另外单独获取 Windows 的专网地址、备用数字 ID 和无人值守密码。Mac 不需要服务器的 SSH 私钥、服务端签名私钥或其他终端的 TOML。不要将真实值写入 Issue、提交说明或终端截图。

## 2. 离线检查

在「关于本机」确认芯片。进入仓库根目录，使用 Python 3.11 或更高版本。以下命令只核对输入，不会启动远程会话、修改配置或显示密钥。

**Apple 芯片**

```sh
python3 -B tools/check_mac.py "$HOME/NingBridge-Private" --chip apple-silicon
```

**Intel 芯片**

```sh
python3 -B tools/check_mac.py "$HOME/NingBridge-Private" --chip intel
```

若只有两个配对文件，先去掉 `--chip` 和芯片名检查配置。再按芯片执行下面两条命令中的一条，从官方发布页下载并校验对应的两个安装包。

```sh
python3 -B tools/cache_clients.py --apple-silicon
python3 -B tools/cache_clients.py --intel
```

安装包及 SHA-256 清单位于 `安装包/Mac-Apple-Silicon/` 或 `安装包/Mac-Intel/`。添加 `--verify` 只校验已有安装包。版本和校验值固定在 [下载工具](../tools/cache_clients.py) 内，来源为 [EasyTier v2.7.2](https://github.com/EasyTier/EasyTier/releases/tag/v2.7.2) 与 [RustDesk 1.5.5](https://github.com/rustdesk/rustdesk/releases/tag/1.5.5)。校验失败时停止安装，核对文件来源和架构。

## 3. Mac 作为主控

1. 将对应客户端安装到「应用程序」。按系统提示完成必要的网络授权，不要关闭系统安全保护。
2. 在 EasyTier 中导入私下收到的 `Mac.toml` 并启动。核实虚拟地址不冲突，Windows 对等节点状态为 `p2p`。只有发现节点在线时，请先等打洞，或改用备用入口。
3. 在 RustDesk 网络设置中导入 `RustDesk导入.txt` 的内容。检查 ID 服务器和中继地址均属于自己的部署，API 留空，关闭强制中继。
4. 优先输入实际 Windows 专网地址和端口 21118。若连不上，改用 Windows 数字 ID 登录。不要将仓库示例地址当成现网地址。
5. 用小型、无敏感信息的文件测试两个方向。先重命名原件再回传，避免覆盖。Mac 可用 `shasum -a 256` 与原件比较，Windows 可用 `Get-FileHash -Algorithm SHA256`。

## 4. 只有 Mac 需要被控时才做

按 [RustDesk macOS 文档](https://rustdesk.com/docs/en/client/mac/) 设置独立的无人值守凭据。在系统设置中检查 [屏幕录制](https://support.apple.com/guide/mac-help/control-access-screen-system-audio-recording-mchld6aa7d23/mac) 与 [辅助功能](https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac) 授权。先用自建 ID 验证。启用直接 IP 访问之前，先将 Mac 的 TCP 21118 入站限定到受信任的专网终端，并从其他来源验证拒绝访问。未确认范围前保持直接 IP 访问关闭。

## 5. 后续验收清单

- [ ] 记录芯片、macOS 和客户端版本，核对应用签名与来源。
- [ ] 用异地网络验证 Mac → Windows 的桌面、中文输入、键鼠、剪贴板和文件双向散列。
- [ ] 比较空闲桌面与滚动代码时的实际分辨率、FPS 和延迟。目标为至少 1080p 的日常办公。
- [ ] 暂停 Mac 的 EasyTier，用自建 ID 独立验证备用路径。记录是直连还是加密中继，检查服务端计数后恢复专网。
- [ ] 若需控制 Mac，另测授权、锁屏、休眠和重启后的行为，记录 FileVault 首次解锁边界。
- [ ] 对外只发脱敏结果。不要附上设备列表、原始日志、网络端点或真实配置。
