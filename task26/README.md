# 任务 26 · 手机网页遥控

树莓派用 Python Bottle 建立 Web 服务。手机在同一热点打开网页，就能用一套界面控制车轮和摄像头云台。

| 任务要求 | 操作步骤 | 对应代码 | 当前完成情况 |
| --- | --- | --- | --- |
| 编写小车运行控制 | 接收方向、停车、云台角度和回中指令，调用前两项实验的执行程序 | [index.py](index.py) · [车轮控制](../task24/server.py) · [云台控制](../task25/server.py) | 已验证限时电机指令、拒绝重叠动作、两轴定位和回中 |
| 使用 Bottle 建立 Web 服务 | 在树莓派启动 Python 服务，由网页发送 JSON 指令 | [main.py](main.py) | 已在树莓派安装 Bottle，并通过实际热点联调 |
| 用手机网页遥控小车 | 用同一热点的手机打开遥控页，先确认观察模式回执，再切换实车模式 | [index.html](index.html) | 手机实测前进、后退、两轴调整和回中正常，停车接口已核验 |

## 启动

树莓派需要 Python 3、Bottle、Flask 和 Werkzeug。已部署的电机和舵机执行程序分别位于 `task12/drive` 与 `task25/servo_angle`。需要重编译时见[根目录编译说明](../README.md#编译和运行)，其中舵机可执行文件名为 `build/servo_test`。

~~~bash
sudo apt install python3-bottle python3-flask
PI_IP=$(ip -4 -o addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
python3 -m task26.main --bind "$PI_IP" --port 8080
~~~

在同一热点的手机浏览器打开 `http://树莓派IP:8080/`。观察模式会显示按钮回执。准备试车时按 Ctrl+C 退出，关闭之前的红外或单项网页实车服务，把小车放在平整空旷的地面，然后运行：

~~~bash
python3 -m task26.main --bind "$PI_IP" --port 8080 --live
~~~

若执行程序编译在仓库的 `build/` 目录，可追加 `--motor ./build/drive --servo ./build/servo_test`。

车轮方向键以 25% 占空比运行约 0.5 秒，随后自动停车。「停车」可中止正在执行的动作。云台左右轴用 PW13，上下轴用 PW14。两轴缓动范围均为标称 0°～180°，左右每格 1°，上下每格 10°。「回中」的目标是左右 80°、上下 10°。

## 网页协议

- `GET /api/status` 返回当前模式和两轴的通道、范围、步长与中位。
- `POST /api/action` 接收 `{"action":"forward"}` 等行驶指令。支持 `forward`、`backward`、`left`、`right` 和 `stop`。
- `POST /api/pose` 接收 `{"action":"pan-80"}`、`{"action":"tilt-10"}` 或 `{"action":"center"}`。云台调整时行驶区的「停车」按钮仍可用。

Bottle 负责网页和接口路由，车轮与舵机继续使用独立的硬件执行程序。 [Bottle 使用指南](https://bottlepy.org/docs/stable/tutorial.html)

实车测试结束后已关闭临时服务，并核验车轮进程退出、PW13 和 PW14 输出关闭。测试前后 `get_throttled` 从 `0x0` 变为 `0x50000`，表示期间曾发生欠压和降频，结束检查时当前状态位为零。 [树莓派状态位说明](https://www.raspberrypi.com/documentation/computers/os.html#get_throttled)
