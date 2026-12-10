# 任务 23 · 网络编程基础

电脑与树莓派连接同一个手机热点。实验以树莓派为回显服务器、Windows 电脑为客户端，验证 IPv4、TCP、UDP 和非阻塞 I/O。

| 任务要求 | 操作步骤 | 对应代码 | 当前完成情况 |
| --- | --- | --- | --- |
| 确认局域网连接 | 查看电脑和树莓派的 IPv4、网段、网关，再双向 ping 并连接 SSH | `ipconfig`、`ip -br -4 addr`、`ip -4 route`、`ping`、`ssh` | 树莓派和电脑在同一个 `/24` 子网，双向 ping 无丢包，SSH 正常 |
| 进行 IPv4 地址和端口转换 | 传入本机 IPv4 与监听端口，检查程序输出的绑定地址和端口 | [net_echo.c](net_echo.c) 中的 `inet_pton`、`inet_ntop`、`htons`、`ntohs` | 正常绑定成功，无效地址被拒绝，端口 `0` 可由系统分配 |
| 练习 TCP 通信 | Windows 建立连接，发送两段字节并逐字节比较回显 | `socket`、`bind`、`listen`、`accept`、`recv`、`send` | 10 字节和 12,288 字节均回显一致 |
| 练习 UDP 通信 | Windows 向树莓派发送数据报，比较收到的数据和回包地址 | `sendto`、`recvfrom` | 10 字节、8 字节及空数据报均回显一致 |
| 实现非阻塞 socket | TCP 建连后先保持静默，再发送第一段数据 | `fcntl` 设置 `O_NONBLOCK`，收到 `EAGAIN` 或 `EWOULDBLOCK` 时用 `poll` 等待 | 已观察到“TCP 暂无数据，等待可读事件”，后续数据正常回显 |

在这个实验里，热点承载本地无线连接，IPv4 负责寻址，TCP 或 UDP 把数据送到端口，回显程序处理收到的数据。TCP 建立连接并提供有序字节流，UDP 发送独立数据报，单次回显成功只表示这次发送收到回复。 [Linux socket 接口](https://man7.org/linux/man-pages/man7/socket.7.html)

`recv()` 遇到空接收缓冲区时立即返回。程序再用 `poll()` 等待可读事件，并在 15 秒内无事件时退出。这样可避免在 `recv()` 上无限期等待，也无需反复查询。 [poll 手册](https://man7.org/linux/man-pages/man2/poll.2.html)

## 复现步骤

在树莓派的项目根目录编译。只需 GCC，无需 WiringPi。

~~~bash
mkdir -p build
gcc -std=c11 -O2 -Wall -Wextra -Werror task23/net_echo.c -o build/net_echo
ip -br -4 addr show wlan0
ip -4 route
~~~

下列命令在树莓派运行。先准备好电脑端命令，启动服务器后在 15 秒内执行客户端。若要测试 UDP，将 `tcp` 改成 `udp`。服务只处理一条 TCP 连接或一个 UDP 数据报，随后退出。

~~~bash
PI_IP=$(ip -4 -o addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
./build/net_echo tcp "$PI_IP" 50123
~~~

在 Windows PowerShell 输入以下命令。`$Protocol` 要与树莓派选择的协议一致。运行后应显示 `回显验证通过`。

~~~powershell
$PiIp = Read-Host '输入树莓派的 IPv4 地址'
$Protocol = 'tcp'
@'
import socket, sys

target = sys.argv[1], 50123
data = b"hello-task23"
if sys.argv[2] == "tcp":
    with socket.create_connection(target, timeout=4) as sock:
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        reply = b"".join(iter(lambda: sock.recv(4096), b""))
else:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(4)
        sock.sendto(data, target)
        reply, peer = sock.recvfrom(4096)
        assert peer == target
assert reply == data
print("回显验证通过", reply.decode())
'@ | python - $PiIp $Protocol
~~~

本次验证使用系统分配的临时端口。编译、回显比较和等待分支验证均在实际热点网络上完成。测试结束后确认临时监听已关闭。
