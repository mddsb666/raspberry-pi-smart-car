# 任务 25 · Wi-Fi 控制摄像头云台

使用同一热点内的电脑或手机网页控制摄像头的左右轴和上下轴。网页只向舵机发送指令，车轮保持静止。摄像头角度由现场观察，网页显示的是指令目标。

| 任务要求 | 操作步骤 | 对应代码 | 当前完成情况 |
| --- | --- | --- | --- |
| 确认云台硬件和通道 | 沿两只舵机的线确认 PW 插座，读取 PCA9685 状态 | [舵机程序](../task20/servo_test.c) | PCA9685 地址 `0x40` 可读，接线为 PW13 和 PW14，按左右、上下的顺序配置 |
| 设计通信协议并支持网页操作 | 在同一热点打开网页，依次发送左转、右转、上仰、下俯和回中 | [服务端](server.py) · [网页](templates/index.html) | 观察模式的五种指令、通道与角度映射通过局域网联调 |
| 验证实际转动 | 分别定位左右轴和上下轴，记录中位，再验证回中指令 | [单角度定位](../task20/servo_test.c) · [实车启动脚本](start_camera_gimbal.sh) | 现场确认两轴均能转动，记录左右中位 80°、上下中位 10°，两种网页模式的回中指令已通过验证 |

超声波探头的舵机接 PW12，与本任务的摄像头云台分开。实验用 PCA9685 的指定通道输出约 50 Hz PWM，读取脉冲寄存器核对写入，再关闭该通道输出。 [PCA9685 数据手册](https://www.nxp.com/docs/en/data-sheet/PCA9685.pdf)

## 编译和启动

在树莓派的项目根目录执行。需要 GCC、WiringPi、Python 3 和 Flask。启动脚本会从 `wlan0` 读取当前热点分配的 IPv4 地址。

~~~bash
mkdir -p build
gcc -O2 task20/servo_test.c task20/pca9685.c -o build/servo_angle -lwiringPi
./build/servo_angle check 13
./build/servo_angle check 14
sh task25/start_camera_gimbal.sh
~~~

在电脑或手机打开 `http://树莓派IP:8001/`，观察按钮回执。然后按 Ctrl+C 退出，确认手和线缆避开转轴，再启动实物模式。

~~~bash
sh task25/start_camera_gimbal.sh --move --servo ./build/servo_angle
~~~

在实车可直接运行 `sh /home/zoey/car-course/task25/start_camera_gimbal.sh --move`。该脚本识别 `wlan0` 地址，使用 PW13 左右轴、PW14 上下轴。每轴缓动到目标后会关闭输出。

手动调整时加入 `--calibrate`，网页会显示左右、上下两条滑杆。两轴均为标称 0°～180°，左右轴每格 1°，上下轴每格 10°。松手后，舵机从驱动板保留的上次目标缓慢移动，标称速度约为每秒 22°，到位后停约半秒再关闭 PWM。驱动板没有有效的上次记录时，从标称 90° 建立初始输出。首次靠近任一轴的端点时逐步调整，以支架和线缆的实际行程为准。实车启动命令如下。

~~~bash
sh /home/zoey/car-course/task25/start_camera_gimbal.sh --calibrate --move
~~~

实车中位按现场校准值保存为左右轴 PW13 的 80°、上下轴 PW14 的 10°。「回中」会依次把两轴缓动到这些位置，网页初次打开只显示目标值。以后重新校准时，可通过 `--pan-center` 和 `--tilt-center` 调整中位。普通按钮模式下，四个方向选择中位两侧 10° 的目标，角度限制在 0°～180°。

## 网页协议

`POST /api/pose` 接收 JSON，例如 `{"action":"left"}`。支持 `left`、`right`、`up`、`down`、`center`。成功时返回轴、通道、目标角度和工作模式。上一条指令执行中会拒绝重叠动作；舵机操作失败时返回错误，并尝试关闭相应通道输出。
