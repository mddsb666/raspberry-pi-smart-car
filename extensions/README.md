# 拓展功能

两项拓展都使用已验证的电机引脚，占空比默认 25%，上限 40%。手动控制在大约 0.7 秒收不到新指令时停车。两种模式约 0.5 秒没有新画面时也会停车。

蓝卡选纯蓝色卡纸，竖着举在镜头前。树莓派 3B+ 用颜色跟踪就能跟上，不依赖神经网络。蓝色也和黑线、灰地砖、木地板、皮肤以及车上的红绿指示灯区分开。画面里不要有第二块大面积蓝色，操作时不要穿蓝衣服。

已在树莓派上验证桌面摄像头、黑卡预览和手掌观察模式。自动跟随的行驶稳定性待复测。下面的命令都在项目根目录执行。

## 不要同时运行的程序

同一时间只开一个会占用电机或摄像头的程序。开始前退出红外遥控、任务 16 避障、Flask 网页控制和别的推流程序。桌面手动和视觉跟随都使用 8090 端口。

控制接口没有身份认证，只在实验热点里使用。找小车 IP 的方法和 [主说明里的热点与 SSH](../README.md#热点与-ssh) 相同。

## 安装

树莓派使用系统包，不要用电脑那份 `requirements.txt`：

~~~bash
sudo apt update
sudo apt install python3-opencv python3-numpy python3-picamera2 python3-rpi.gpio
~~~

官方 CSI 摄像头走 `picamera2`。没有 CSI 时，程序会改用 `/dev/video0` 上的 USB 摄像头。若提示权限不足，把用户加入 `video` 和 `gpio` 组后重新登录，或在确认没有其他程序占用引脚时用 `sudo` 运行。

电脑需要能打开窗口的 Python，以及 OpenCV、NumPy、pygame：

~~~bash
python3 -m pip install -r extensions/manual/requirements.txt
~~~

如果系统不允许直接 pip，用发行版软件包。Fedora 可以执行 `sudo dnf install python3-opencv python3-pygame python3-numpy`。Debian 或 Ubuntu 可以执行 `sudo apt install python3-opencv python3-pygame python3-numpy`。

不接小车时，可以在电脑上检查云台、决策、分包和服务端协议：

~~~bash
python3 extensions/common/gimbal.py
python3 extensions/manual/drive_state.py
python3 extensions/manual/jpeg_stream.py
python3 extensions/manual/desktop.py --self-test
python3 extensions/manual/car_server.py --self-test
python3 extensions/follow/guide.py
python3 extensions/follow/follow_blue.py --self-test
~~~

七条命令都应打印“自测通过”。不接硬件也可以直接运行本地 3D 模拟演示模式体验网页驾驶舱：

~~~bash
python3 extensions/manual/car_server.py --demo
~~~

随后在浏览器打开 `http://127.0.0.1:8090/` 即可体验 WASD 连续移动与鼠标转动云台。

## 远程摄像头游戏式控制（网页驾驶舱 + 桌面窗口）

先把小车放在空旷地面。树莓派上启动服务端：

~~~bash
python3 extensions/manual/car_server.py
~~~

默认画面 640×480、目标 24 FPS、按需 JPEG 编码、监听 8090 端口，并自动接管 PCA9685 双轴云台（PW13 左右轴中位 80°、范围 10°～150°；PW14 上下轴中位 10°、范围 0°～50°；空闲约 0.65 秒自动断电省电防抖）。若未接云台或暂不想启用，可加 `--no-gimbal`。

### 方式一：浏览器网页驾驶舱（推荐，无需电脑安装依赖）

在同一热点下的电脑或手机浏览器直接打开：

~~~text
http://小车IP:8090/
~~~

支持类游戏操控手感：

| 操作 | 动作 |
| --- | --- |
| 按住 W / S | 连续前进 / 后退 |
| 按住 A / D | 原地左转 / 原地右转 |
| 组合按住 W+A / W+D / S+A / S+D | 连续弧线差速转向（前进/倒车时平滑转弯） |
| 按住 Shift | 临时冲刺加速（当前档位 +10%，硬上限 40%） |
| 按住画面拖动鼠标 | 自由拖动平滑转动云台视角（手机同样支持单指拖动） |
| 点击「锁定鼠标视角」或按 F / 双击画面 | 进入 FPS 指针锁定模式，移动鼠标直接转云台，按 Esc 退出锁定 |
| 方向键 ↑ ↓ ← → | 键盘微调云台上下左右 |
| R 或鼠标中键 | 云台一键回中（80° / 10°） |
| 1 / 2 / 3 或 +/- | 切换精准 (18%) / 标准 (25%) / 疾驰 (35%) 档位或微调占空比 |
| P | 保存当前画面高清截图 |
| 松开移动键或按空格 | 立即停车 |

右上角「设置」抽屉可实时调节鼠标灵敏度、反转 Pan/Tilt 方向、云台单轴精调滑杆与图传 JPEG 画质（弱网时可调低画质降延迟）。

### 方式二：Pygame 桌面窗口（同样支持鼠标转云台与只读预览）

电脑上把地址换成小车 IP：

~~~bash
python3 extensions/manual/desktop.py 192.168.1.20
~~~

桌面窗口采用 HTTP/1.1 Keep-Alive 长连接和低延迟流读取，支持相同的 WASD 组合弧线行驶、Shift 加速、1/2/3 换档、左键拖拽或按 F/Tab 锁定鼠标转云台、R 回中、P 截图、空格急停、Q/Esc 退出。

窗口失焦、切标签页或关闭时都会立即停车。按住期间前端大约每 0.18 秒发送一次心跳；小车超过 0.7 秒没有收到指令会自动停车。摄像头首次读取失败或超过 0.5 秒无新帧时，车端清空旧画面并拒绝行驶指令（返回 503），停车与云台查询仍可正常响应。用 Ctrl+C 或 SIGTERM 可安全停止电机并关闭云台 PWM 输出。

摄像头装反时可加 `--rotate 180`，左右相反加 `--mirror`，也可通过 `--fps`、`--quality`、`--pan-center`、`--tilt-center`、`--pan-min`、`--pan-max`、`--tilt-min`、`--tilt-max`、`--no-reverse-pan`、`--no-reverse-tilt` 调整相机与云台参数。

只看画面、不开车时（也用于视觉跟随预览）：

~~~bash
python3 extensions/manual/desktop.py 192.168.1.20 --view
~~~

## 蓝卡跟随

准备一张 A5 或 A4 纯蓝卡纸。第一次使用先让它充满画面中央，采样颜色：

~~~bash
python3 extensions/follow/follow_blue.py --sample
~~~

采样只看画面正中大约 20% 的区域。测到的颜色不像蓝色时不会改配置。通过后，结果写入 [blue_card.json](follow/blue_card.json)。

然后只观察、不驱动电机：

~~~bash
python3 extensions/follow/follow_blue.py --look
~~~

电脑上用 `--view` 打开预览。画面中间的白线是中心，两侧灰线是直行范围。左上角是颜色掩膜，蓝卡在掩膜里应显示为白。绿框表示当前会前进或转向，红框表示会停车。确认框能套住蓝卡、掩膜没有沾上背景之后，再让车动。

跟随：

~~~bash
python3 extensions/follow/follow_blue.py
~~~

边走边看时把 `--look` 换成 `--preview`，电脑仍然用 `--view`。不要对跟随程序打开不带 `--view` 的桌面程序，那个程序会向 8090 发送行驶指令，而跟随服务不接受这些指令。

需要摄像头随蓝卡上下移动时，先用任务 25 校准的中位让云台回中，再退出该网页服务。在树莓派运行：

~~~bash
python3 extensions/follow/follow_blue.py --preview --tilt
~~~

程序只向 PW14 发送俯仰命令，PW13 保持当前朝向。俯仰从 10° 中位附近开始，每次最多调整 3°，范围为标称 0°～30°；横向偏差继续由左右车轮修正。丢卡或识别结果过期后停车，云台保持最后位置。若现场发现上仰与下俯方向相反，在上述命令末尾加 `--reverse-tilt`。默认复用任务 25 车上的 `task25/servo_angle`，也可用 `--servo ./build/servo_test` 指定已编译的执行文件。

启动后先停 1 秒。蓝卡连续出现约 0.3 秒才开始动。之后的规则是：

- 卡纸中心在两条灰线之间：两轮 25% 前进。
- 卡纸偏左：左轮变慢，右轮保持前进，车向左靠。
- 卡纸偏右：右轮变慢，左轮保持前进。
- 色块面积小于画面的 2%，或根本没有蓝卡：停车，不原地转圈寻找。
- 色块达到画面的 45%：认为太近，停车。
- 跟随过程只前进或停车，不会为了找卡纸而后退。

摄像头没有新画面时，独立计时器会撤销前一次驱动，避免等待摄像头时继续行驶。Ctrl+C 会停车并释放电机引脚。

默认画面是 320×240，便于 3B+ 及时反应。配置里的字段：

| 字段 | 含义 | 初始值 |
| --- | --- | --- |
| `hsv_lower`、`hsv_upper` | OpenCV 的 HSV 范围，H 取 0～179 | `[95, 70, 40]` 到 `[135, 255, 255]` |
| `min_area_ratio` | 色块占画面比例低于此值就当没看到 | `0.02` |
| `max_area_ratio` | 达到此值视为太近并停车 | `0.45` |
| `deadzone` | 偏离画面中心多少以内仍然直行 | `0.18` |
| `speed` | 前进占空比，最大 40 | `25` |
| `stop_distance_cm` | 只在加上 `--ultrasonic` 时使用 | `30` |

任务 17 的超声波已经能读到回波，但读数仍会跳变，固定距离也还没校准，所以跟随默认不用它。确认测距稳定后，可以加 `--ultrasonic`。一次有效读数低于 30 厘米就停车；读数超时不当成障碍，避免没有回波时一直停车。

## 黑卡跟随

用哑光黑卡，在明亮、浅色的背景前测试。先在树莓派运行观察模式，再在电脑上用 `--view` 查看框选结果。

~~~bash
python3 extensions/follow/follow_blue.py --target black --look
~~~

黑卡默认按 HSV 亮度识别，忽略与画面边缘相连的暗区。黑衣服和阴影也可能被识别出来。若灯光下黑卡识别不稳，先退出预览，用黑卡填满画面中央，运行 `python3 extensions/follow/follow_blue.py --target black --sample`，再重新预览。

确认框能稳定套住黑卡后，先用 Ctrl+C 结束观察，再启动实车跟随。

~~~bash
python3 extensions/follow/follow_blue.py --target black --preview --tilt
~~~

黑卡参数在 [black_card.json](follow/black_card.json)。最小触发面积为画面的 0.8%，连续识别三帧后可起步。触发距离随卡片大小和光线变化。车轮负责转向，PW14 负责上下跟随。丢失目标或色块达到画面 45% 时停车。

## 手掌跟随

手掌模式用 [MediaPipe 轻量手掌模型](https://github.com/google-ai-edge/mediapipe/blob/master/docs/solutions/hands.md)。测试时先让一只张开的手掌面向镜头。电脑端仍用 `desktop.py 小车IP --view` 看预览。

首次安装时，在树莓派上执行以下命令。已有环境和模型可直接使用。

~~~bash
mkdir -p ~/.local/share/car-course
python3 -m venv --without-pip --system-site-packages ~/.local/share/car-course/palm-venv
python3 -m pip --python ~/.local/share/car-course/palm-venv install --no-deps tflite-runtime==2.14.0
curl -fL https://storage.googleapis.com/mediapipe-assets/palm_detection_lite.tflite -o extensions/follow/palm_detection_lite.tflite
printf '%s\n' 'e9a4aaddf90dda56a87235303cf00e4c2d3fb28725f68fd88772997dac905c18  extensions/follow/palm_detection_lite.tflite' | sha256sum -c -
~~~

先运行观察模式，检查左右、上下移动手掌时框是否跟着走，移开手掌后框应消失。

~~~bash
~/.local/share/car-course/palm-venv/bin/python extensions/follow/follow_blue.py --target palm --look
~~~

确认框选稳定后，先按 Ctrl+C 结束观察，再在空旷地面启动实车跟随。

~~~bash
~/.local/share/car-course/palm-venv/bin/python extensions/follow/follow_blue.py --target palm --preview --tilt
~~~

连续识别三帧后才开始驱动。车轮修正左右偏差，PW14 修正上下偏差。拿开手掌或画面超时时停车。面积阈值和速度可在 [palm.json](follow/palm.json) 查看。

首次克隆项目时，按 [任务 25 的说明](../task25/README.md#编译和启动)编译舵机程序，再给实车跟随命令加上 `--servo ./build/servo_angle`。

## 实车时建议记录

- 电脑窗口能否连续显示摄像头，断开网络后画面是否会重连。
- W、A、S、D 的方向是否与任务 12 一致。
- 松开按键、关闭窗口，以及拔掉网络后，车是否在大约 0.7 秒内停车。
- `--sample` 是否写出当前蓝卡的 HSV。
- `--look` 时绿框是否套住蓝卡，掩膜是否只覆盖蓝卡。
- 跟随：卡纸在中间时前进，左右移动时转向，拿走卡纸或把卡纸贴到镜头前时停车。

## 遇到问题时

- 打不开摄像头：确认已经安装 `python3-picamera2`，并且没有第二个程序占用相机。USB 摄像头应出现在 `/dev/video0`。
- 电脑没有画面：两台设备在同一热点下，地址和 8090 端口正确。热点显示无 Internet 时，只要局域网互通，仍然可以看画面。
- 手掌跟随偶尔黑屏：一次实车排查中，树莓派本机预览流出现过约 2.15 秒的画面间隔，内核在跟随期间反复记录欠压。先用 `--look` 对照，再用 `vcgencmd get_throttled` 和 `journalctl -k -b` 查看供电状态。车端停车保护约为 0.5 秒，电脑端约 0.8 秒未收到新帧就会清空画面。[树莓派供电状态说明](https://www.raspberrypi.com/documentation/computers/os.html#get_throttled)
- 方向和任务 12 相反：不要改电机引脚。画面上下颠倒时加 `--rotate 180`，左右相反时加 `--mirror`。手动控制和跟随要使用同一组参数。
- 蓝卡框抖动或套到背景：重新 `--sample`，并拿走其他蓝色物体。光线变化大时也可以直接改 `blue_card.json` 里的 HSV。
- 8090 端口被占用：先退出另一套拓展预览或手动控制服务。
- 车轮停不下来：先关闭小车电源，检查程序及接线后再通电。
