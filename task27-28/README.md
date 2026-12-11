# 任务 27–28 · 演示评分与项目总结

本文档汇总基于 Raspberry Pi 3B+ 智能小车课程实验的现场演示流程、实车补测清单以及项目总结，供课程验收与汇报使用。

---

## 一、任务 27：现场演示与验收清单

### 1. 演示前检查（必做）

1. **供电检查**：确认电池电量充足；接入树莓派后执行 `vcgencmd get_throttled`，优先保证当前无欠压告警（低 4 位为 `0`），避免电机启动或手掌识别时出现降频或预览卡顿。
2. **网络确认**：电脑、手机与树莓派接入同一 2.4 GHz 热点，获取树莓派当前 IP：
   ~~~bash
   PI_IP=$(ip -4 -o addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
   echo "$PI_IP"
   ~~~
3. **冲突清理**：演示各项功能前，确保没有残留的电机、红外、云台或摄像头进程（尤其是 8000、8001、8080、8090 端口）。
4. **统一编译**：在树莓派项目根目录编译所有 C 程序（产物写入 `build/`）：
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
   gcc -std=c11 -O2 -Wall -Wextra -Werror task23/net_echo.c -o build/net_echo
   ~~~

### 2. 推荐演示顺序与命令

| 顺序 | 演示模块 | 树莓派命令 | 预期现象 |
| --- | --- | --- | --- |
| 1 | 外设基础（08–10） | `./build/led test`、`./build/fmq test`、`./build/button 15` | 红绿灯闪烁、蜂鸣器发声、短按按键切换 LED |
| 2 | 运动与一分钟自动行驶（11–12） | `./build/drive plan`（预演）；空旷地面执行 `./build/drive auto 25 60` | 按 4 轮 × 15 秒节奏完成前进、转向、后退与停车缓冲，随时可 Ctrl+C 急停 |
| 3 | 红外遥控（21–22） | 先 `./build/ircontrol` 核对键值，再 `./build/ircontrol --drive` | 遥控器 `2/8/4/6/5` 对应前、后、左、右、停，单次最长 0.5 秒 |
| 4 | 手机网页综合遥控（26） | `python3 -m task26.main --bind "$PI_IP" --port 8080 --live --motor ./build/drive --servo ./build/servo_test` | 手机打开 `http://$PI_IP:8080/`，可同屏控制车轮四向、停车及云台左右（PW13 中位 80°）/上下（PW14 中位 10°）与回中 |
| 5 | 拓展：桌面摄像头手动 | 车端 `python3 extensions/manual/car_server.py`，电脑端 `python3 extensions/manual/desktop.py <PI_IP>` | 电脑看实时画面，按住 `W/A/S/D` 行驶，松开、失焦或断网约 0.7 秒内自动停车 |
| 6 | 拓展：视觉跟随 | 黑卡：`python3 extensions/follow/follow_blue.py --target black --preview --tilt --servo ./build/servo_test`；电脑端 `--view` 预览 | 连续识别 3 帧起步，车轮修正横向偏差、PW14 修正上下偏差，丢目标或过近自动停车 |

### 3. 上车补测速查（剩余实车验证项）

演示前若需补齐剩余实车记录，可直接运行：

- **任务 14 自动循迹测试**：先 `./build/track decide 0 0`、`./build/track observe 10` 确认黑白电平与转向决策，再在黑线赛道执行 `./build/track drive 25 15`。
- **任务 16 右侧避障复测**：先 `./build/avoid observe` 确认右侧遮挡输出左转决策，再短时执行 `./build/avoid drive`。
- **任务 17–18 超声波两组固定距离校准**（建议选 20 cm 与 40 cm 两组）：
  ~~~bash
  ./build/measure calibrate 20 15
  ./build/measure calibrate 40 15
  ~~~
- **任务 19 30 cm 阈值静止判定**：`./build/measure threshold 30 5`

### 4. 现场排障速查

- **车轮不停**：优先 `Ctrl+C`，必要时执行 `./build/drive stop` 或直接关闭小车电源。
- **8090 / 8080 / 8000 端口占用**：先退出前一个网页或拓展服务再启动下一项。
- **红外遥控无响应**：用 `sudo ir-keytable` 检查 `gpio_ir_recv` 设备号与键表加载状态。
- **手掌跟随偶发黑屏**：先切 `--look` 观察，再用 `vcgencmd get_throttled` 检查是否触发欠压。

---

## 二、任务 28：项目总结

### 1. 系统架构与硬件映射

项目基于 **Raspberry Pi 3B+（32 位 Raspberry Pi OS Bookworm）**，采用「**底层 C/WiringPi 独立硬件程序 + 上层 Python Web/视觉控制**」的分层结构：底层程序负责电机 PWM、红外、超声波与 PCA9685 舵机等实时控制，并内建信号捕获和退出释放；上层通过 Flask / Bottle / HTTP 流与 OpenCV / MediaPipe 提供远程交互与视觉跟随。

| 子系统 | 引脚 / 接口 | 说明 |
| --- | --- | --- |
| 电机驱动（A/B 路） | WiringPi `1,2,3,4,5,6`（BCM `18,27,22,23,24,25`） | 占空比默认 25%、安全上限 40%，换向前先撤销 PWM |
| 循迹探头（左/右） | WiringPi `23,25` | 实测白 0、黑 1 |
| 红外避障（左/右） | WiringPi `26,27` | 实测有遮挡 0、无遮挡 1 |
| 超声波（Trig/Echo） | WiringPi `28,29`（BCM `20,21`） | 支持原始测距、中值滤波、固定距离校准与阈值判定 |
| 舵机驱动（PCA9685） | I²C 地址 `0x40` | PW12 超声波探头；PW13 云台左右（中位 80°）；PW14 云台上下（中位 10°） |
| 红外接收 | BCM GPIO `4`（`/dev/lirc0`） | NEC 协议，支持 `2/8/4/6/5` 五键 |

### 2. 关键工程问题与解决经验

1. **安全停车机制贯穿全链路**：
   - 底层电机程序捕获 `SIGINT`/`SIGTERM`/`SIGHUP` 并在 `atexit` 中归零全部引脚；
   - 红外遥控和网页遥控采用单次限时（0.5 s）驱动并拒绝重叠方向指令；
   - 拓展桌面手动与视觉跟随引入独立看门狗，指令超时（约 0.7 s）或摄像头无新帧（约 0.5 s）时自动停车并清空旧画面。
2. **红外驱动重启失效恢复**：通过 `/boot/firmware/config.txt` 配置 `dtoverlay=gpio-ir,gpio_pin=4,rc-map-name=rc-empty` 与 `/etc/rc_maps.cfg` 自动加载 NEC 键表，解决重启后遥控失效的问题。
3. **非阻塞网络与多端联调**：任务 23 用 `O_NONBLOCK` + `poll` 验证非阻塞回显；任务 24–26 实现局域网网页与手机端一体化控制，并处理慢连接与互斥锁，避免多服务并发抢占车轮。
4. **云台机械中位与缓动保护**：针对实车云台装配偏差，标定实车中位（左右 80°、上下 10°），以约 22°/s 缓动到位后关闭 PWM 输出，减少舵机堵转与抖动。
5. **轻量视觉跟随与资源约束**：在 3B+ 算力限制下，蓝卡/黑卡采用 320×240 HSV 颜色/亮度分割，手掌采用 MediaPipe 轻量 TFLite 模型；黑卡最小触发面积下调至 0.8% 以提升远处识别率，同时定位到电机与视觉并行时的电源欠压瓶颈。

### 3. 完成度评估与后续改进

- **已完成**：基础外设（08–11）、左右转向与一分钟自动行驶（12）、传感器标定（13、15）、舵机（20）、红外解码与遥控（21–22）、网络与 Wi-Fi/手机网页控制（23–26）均完成实车验证；任务 17–19 滤波校准与阈值判定代码及拓展功能代码（桌面手动、卡纸/手掌跟随）均已完成并通过本地自测。
- **待实车补测**：任务 16 右侧避障复测、任务 17–18 两组固定距离实测校准、拓展视觉跟随实车稳定性复测；任务 14 完整黑线赛道闭环循迹因器材条件暂缓。
- **后续可改进方向**：
  - 改善树莓派与电机电源隔离，消除高负载下的欠压降频；
  - 完成超声波固定距离校准后，在视觉跟随中启用 `--ultrasonic` 融合避障；
  - 具备完整赛道后补齐任务 14 闭环循迹调参。
