# 基于树莓派的智能小车课程实验

本项目记录一台 Raspberry Pi 3B+ 实验小车的调试过程。实验环境为 32 位 Raspberry Pi OS Bookworm。已在实车上验证电机低速运动、转向、舵机和红外遥控，并保留循迹、红外避障和超声波的阶段性结果。

## 实验进度

| 任务 | 目标与操作 | 对应代码或数据 | 当前结果 |
| --- | --- | --- | --- |
| 08 LED | 控制红、绿灯点亮和熄灭 | [led.c](task08/led.c) | 实车观察通过 |
| 09 蜂鸣器 | 运行短时发声测试 | [fmq.c](task09/fmq.c) | 实车听到蜂鸣 |
| 10 独立按键 | 短按按键，观察 LED 状态变化 | [button.c](task10/button.c) | 实车观察通过 |
| 11 前进和后退 | 以 25% 占空比运行 0.5 秒，观察方向与停车 | [drive.c](task11/drive.c) | 前进、后退及停车已验证 |
| 12 左右转向 | 分别执行短时左转和右转，并支持一分钟自动行驶 | [drive.c](task12/drive.c) | 左右转向及一分钟自动行驶（`auto` 60 秒）均已实车验收通过 |
| 13 循迹传感器 | 用白纸和黑色表面分别标定左右探头 | [代码](task13/read_sensors.c) · [采样](task13/samples/) | 实测白色为 0、黑色为 1 |
| 14 自动循迹 | 先观察双路探头决策，再在黑线赛道上进行低速闭环循迹 | [xj.c](task14/xj.c) · [早期脚本](previous-fixes/line-following/xj.py) | 已补齐适配实车双路探头的 WiringPi 版（支持 `decide`/`observe`/`drive`），待实车测试 |
| 15 红外避障传感器 | 分别遮挡左、右探头并记录电平 | [采样](task15/samples/) | 两侧已标定，有遮挡为 0、无遮挡为 1 |
| 16 红外自动避障 | 先观察避让决策，再进行短时试车 | [bz.c](task16/bz.c) | 左侧有障碍时右转并停车已实测，另一方向待复测 |
| 17–18 超声波测距 | 读取回波、中值滤波并统计固定距离校准误差 | [cj.c](task17-19/cj.c) | 已收到回波，已补齐 `filter`/`calibrate` 模式，两组固定距离实车校准待做 |
| 19 超声波避障 | 在静止测试中观察 30 厘米五次读数阈值判断 | [测距程序](task17-19/cj.c) · [阈值说明](#超声波测距与阈值实验) | 已内建 `threshold` 判定并观察到跨阈值输出“应停车”，实车避障暂缓 |
| 20 舵机 | 检查 PCA9685，在通道 12 小幅转动探头 | [servo_test.c](task20/servo_test.c) | 地址 `0x40` 和通道 12 已实测，测试结束关闭该通道输出 |
| 21 红外解码 | 用 GPIO 4 接收遥控器信号并读取 NEC 扫描码 | [NEC 按键映射](task21/car-course-nec.toml) | 五个按键已解码，接收驱动及映射已配置开机加载 |
| 22 红外遥控行驶 | 先显示动作，再启用限速行驶 | [ircontrol.c](task22/ircontrol.c) | 实车遥控已由现场确认；重启导致接收失效后已恢复驱动 |
| 23 网络编程基础 | 检查局域网连接，验证 IPv4 转换、TCP、UDP 和非阻塞 I/O | [代码](task23/net_echo.c) · [实验记录](task23/README.md) | 实测双向 ping、SSH、TCP 和 UDP 回显通过，已触发非阻塞等待 |
| 24 Wi-Fi 控制小车 | 用电脑或手机网页发送方向和停车指令 | [服务端](task24/server.py) · [实验记录](task24/README.md) | 实车端执行了全部四个方向，自动停车日志及停车接口回执正常 |
| 25 Wi-Fi 控制摄像头云台 | 用网页让摄像头云台转动、手动调角和回中 | [服务端](task25/server.py) · [实验记录](task25/README.md) | 两轴均可在标称 0°～180° 内缓动，实车中位为左右 80°、上下 10° |
| 26 手机网页行驶与云台控制 | 从手机同一网页控制方向、停车和云台 | [Bottle 服务](task26/main.py) · [实验记录](task26/README.md) | 手机实车通过，车轮与两路云台均有响应，停车和关闭输出已核验 |
| 27–28 演示评分与项目总结 | 按验收要求准备演示清单与项目总结 | [演示与总结](task27-28/README.md) | 演示流程与总结文档已整理，待现场演示评分 |
| 拓展 桌面手动 | 电脑窗口看摄像头，按住 W/A/S/D 行驶，松开停车 | [车端](extensions/manual/car_server.py) · [电脑端](extensions/manual/desktop.py) | 实车摄像头画面已验证 |
| 拓展 卡纸跟随 | 识别蓝卡或黑卡，车轮转向，PW14 跟随上下偏差 | [跟随](extensions/follow/follow_blue.py) · [说明](extensions/README.md#黑卡跟随) | 黑卡面积阈值已调至 0.8%，预览和模拟停车通过 |
| 拓展 手掌跟随 | 识别手掌位置，控制车轮转向和云台俯仰 | [检测](extensions/follow/palm.py) · [说明](extensions/README.md#手掌跟随) | 实车观察模式通过，行驶稳定性待复测 |

## 拓展功能

安装、标定、运行和自测命令见 [拓展说明](extensions/README.md)。

- 桌面手动：树莓派推出摄像头画面。电脑打开窗口后，按住 W、A、S、D 行驶，松开或失联约 0.7 秒后停车。占空比 25%。
- 视觉跟随：支持蓝卡、黑卡和手掌。车轮修正横向偏差，启用 `--tilt` 后用 PW14 修正上下偏差。目标丢失、靠得太近或画面过期时停车。

运行前先停下红外遥控、网页控制和其他摄像头程序。两个拓展不要同时开，它们共用电机和 8090 端口。

## 编译和运行

在树莓派上使用 GCC 和 WiringPi。带 `-lwiringPi` 的程序需要已安装 WiringPi 的头文件和库。任务 21 使用 `ir-keytable`，任务 20 的检测命令使用 `i2c-tools`。如需安装这两个工具，可运行 `sudo apt install ir-keytable i2c-tools`。

在已克隆的项目根目录执行以下命令。编译产物写入 `build/`。

~~~bash
mkdir -p build
gcc -O2 task08/led.c -o build/led -lwiringPi
gcc -O2 task09/fmq.c -o build/fmq -lwiringPi
gcc -O2 task10/button.c -o build/button -lwiringPi
gcc -O2 task11/drive.c -o build/drive-straight -lwiringPi
gcc -O2 task12/drive.c -o build/drive -lwiringPi
gcc -O2 task13/read_sensors.c -o build/read_sensors -lwiringPi
gcc -O2 task14/xj.c -o build/track -lwiringPi
gcc -O2 task16/bz.c -o build/avoid -lwiringPi
gcc -O2 task17-19/cj.c -o build/measure -lwiringPi
gcc -O2 task20/servo_test.c task20/pca9685.c -o build/servo_test -lwiringPi
gcc -std=c11 -O2 "-DDRIVE_PATH=\"$PWD/build/drive\"" task22/ircontrol.c -o build/ircontrol
~~~

- 指示灯、蜂鸣器和按键分别用 `./build/led test`、`./build/fmq test`、`./build/button 15` 测试。
- `./build/drive forward 25 500` 表示以 25% 占空比前进 500 毫秒。还可以使用 `backward`、`left`、`right`、`stop`，以及任务 12 的一分钟自动行驶模式 `./build/drive auto 25 60`（可先用 `./build/drive plan` 预演路线与时长）。初次确认转向时先架空车轮。
- `./build/read_sensors` 读取循迹探头，左右分别为 WiringPi 23、25。任务 14 先用 `./build/track decide 0 0` 和 `./build/track observe 10` 验证决策与探头响应，再用 `./build/track drive 25 15` 进行低速循迹（遇持续双黑自动停车）。`./build/avoid observe` 读取左右避障探头 WiringPi 26、27，只显示决策。任务 16 的 `drive` 模式会驱动车轮。
- 任务 20 先用 `sudo raspi-config` 启用 I²C。用 `sudo i2cdetect -y 1 0x40 0x40` 检查地址，再用 `./build/servo_test check` 读取寄存器。`./build/servo_test test` 会让接在 PW12 的舵机按标称 90°、75°、105°、90° 转动，随后关闭输出。

电机程序中的 WiringPi 1、2、3、4、5、6 分别对应 BCM GPIO 18、27、22、23、24、25。超声波 Trig 和 Echo 使用 WiringPi 28、29，对应 BCM GPIO 20、21。红外遥控接收使用 **BCM GPIO 4**。

### 超声波测距与阈值实验

运行 `timeout 10s ./build/measure` 查看连续原始距离；使用 `./build/measure filter 5` 做 5 次中值滤波抑制跳变；使用 `./build/measure calibrate 20 15` 对固定距离（如 20 厘米、40 厘米）采集 15 组数据并输出中位数、均值与偏差统计。有回波时以厘米显示，无回波或回波持续过久时显示超时。任务 19 可直接运行 `./build/measure threshold 30 5`，按 30 厘米阈值每组比较五次读数：五次都低于阈值时判定有障碍，五次都达到或超过阈值时判定前方畅通，读数跨阈值或出现超时时输出应停车。

### 红外遥控配置

在新系统的 `/boot/firmware/config.txt` 的 `[all]` 段添加下面一行。如果已有 `gpio-ir` 配置，先核对其引脚和键表，避免同名驱动被重复加载。安装键表并更新自动加载规则后，重启使启动配置生效。 [树莓派启动配置](https://www.raspberrypi.com/documentation/computers/config_txt.html)

~~~ini
dtoverlay=gpio-ir,gpio_pin=4,rc-map-name=rc-empty
~~~

~~~bash
sudo install -m 0644 task21/car-course-nec.toml /etc/rc_keymaps/car-course-nec.toml
~~~

在 `/etc/rc_maps.cfg` 的其他匹配规则之前添加下行。 [Debian 键表说明](https://manpages.debian.org/bookworm/ir-keytable/rc_keymap.5.en.html)

~~~text
gpio_ir_recv rc-empty /etc/rc_keymaps/car-course-nec.toml
~~~

使用 `sudo ir-keytable` 查看驱动 `gpio_ir_recv` 的设备编号。实测接收器为 `rc1`，可用 `sudo timeout 15s ir-keytable -s rc1 -p nec -t` 查按键扫描码。程序默认读取 `/dev/lirc0`，设备编号不同时在编译命令里加 `'-DRECEIVER_PATH="/dev/lirc1"'`，其中 `/dev/lirc1` 换成实际节点。

~~~bash
./build/ircontrol
~~~

| 键 | NEC 扫描码 | 动作 |
| --- | --- | --- |
| 2 | `0x18` | 前进 |
| 8 | `0x52` | 后退 |
| 4 | `0x08` | 左转 |
| 6 | `0x5A` | 右转 |
| 5 | `0x1C` | 停车 |

确认只读模式能显示按键后，用 Ctrl+C 退出，将小车置于平整、空旷的地面，再执行 `./build/ircontrol --drive`。每次短按最多运动 0.5 秒，PWM 占空比 25%，重复帧不续跑。按 `5` 或用 Ctrl+C 退出可中断当前动作。开机后需要手动启动遥控程序。

### 热点与 SSH

让电脑和小车接入同一热点，优先使用 2.4 GHz。小车地址以热点的已连接设备列表为准。在电脑终端运行 `ssh 用户名@小车IP`，看到树莓派提示符后执行 Linux 命令。树莓派重启时 SSH 会断开，等设备重新出现在热点列表后再连接。热点显示“无 Internet”时，如果两台设备仍能在局域网互访，SSH 和本地网页控制仍可使用。

## 早期修复代码

- [循迹脚本](previous-fixes/line-following/xj.py) 使用 RPi.GPIO，包含边沿检测和速度调整。闭环赛道验收待做。
- [早期 TCP 控制](previous-fixes/tcp-control/) 在约 700 毫秒内收不到有效指令时停车。任务 24 本次验收使用[网页控制版](task24/README.md)。
- [Flask 网页控制](previous-fixes/web-control/) 使用 Flask 和 RPi.GPIO，提供方向控制和摇杆接口，失联超时为 0.7 秒。网页视频需要独立的 8080 端口视频流。控制接口没有身份认证，只在受信任的实验局域网使用。
- [早期避障源码](previous-fixes/legacy-obstacle/bz.c) 留作回看。复现实验时采用已按这台小车标定的 [任务 16 版本](task16/bz.c)。

任务 20 的 `pca9685.c` 和 `pca9685.h` 来源于随课程提供的 WiringPi 扩展，版权归 Reinhard Sprung（2014），原文件标注 LGPL 3.0 或更高版本。授权文本见 [LGPL 3.0](task20/licenses/LGPL-3.txt) 和 [GPL 3.0](task20/licenses/GPL-3.txt)。
