# 任务 24 · Wi-Fi 控制小车

树莓派运行网页控制服务，电脑或手机接入同一热点后打开控制页。按键发送一条方向或停车指令，树莓派调用任务 12 已验证的电机程序。

| 任务要求 | 操作步骤 | 对应代码 | 当前完成情况 |
| --- | --- | --- | --- |
| 制定通信协议 | 网页将方向或停车编码为 JSON，并显示树莓派应答 | [网页](templates/index.html)、[服务端](server.py) | 五条指令已从 Windows 实际发送到树莓派，错误参数返回 400 |
| 实现局域网连接及非阻塞监听 | 在树莓派 WLAN 地址上启动服务，浏览器连接；用慢连接验证其他请求可以继续处理 | `setblocking(False)`、`select.select()` 和独立的 HTTP 请求线程 | 局域网联调通过 |
| 远程行驶和停车 | 短按网页方向键，等车停下后再尝试下一方向 | [任务 12 电机程序](../task12/drive.c) | 实车端执行了全部四个方向，每次均记录自动停车；停车接口回执正常 |

## 启动服务

在树莓派上需要 Python 3 和 Flask。先启动观察模式，网页会确认收到的指令。`PI_IP` 为树莓派当前连接热点时的地址。

~~~bash
PI_IP=$(ip -4 -o addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
python3 task24/server.py --bind "$PI_IP" --port 8000
~~~

在电脑或手机浏览器打开 `http://树莓派IP:8000/`，地址到末尾的斜杠为止。先检查五个按钮的回执，再按 Ctrl+C 退出观察模式。测试实车前退出任务 22 的红外遥控，把小车放在平整空旷的地面。若按根目录的编译说明生成了 `build/drive`，用下列命令启用实车模式。

~~~bash
python3 task24/server.py --bind "$PI_IP" --port 8000 --drive --motor ./build/drive
~~~

在实际小车的部署目录 `/home/zoey/car-course/task24` 中，可省略 `--motor`，服务会使用同级任务 12 目录里已部署的 `drive`。每次短按以 25% 占空比运行约 0.5 秒，随后由电机程序停车。按「停车」会中止当前动作，退出服务也会结束电机子进程。实车服务启动时会检查红外接收器锁，避免两个控制程序同时驱动车轮。控制页面仅用于受信任的实验局域网。

## 网页协议

浏览器通过 TCP 上的 HTTP 向 `POST /api/action` 发送 `application/json`，例如 `{"action":"forward"}`。支持 `forward`、`backward`、`left`、`right`、`stop`。成功返回动作、中文标签和工作模式，表示服务已接收指令。运动期间的第二条方向指令返回 409。监听套接字使用非阻塞模式，`select` 等到接入事件后发起处理，慢客户端由独立线程处理。 [Python select 文档](https://docs.python.org/3/library/select.html#select.select)

已用模拟电机验证「停车」可中断正在运行的动作。实车试验结束后，已确认电机进程和临时网页服务均已关闭。
