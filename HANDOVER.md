# 项目交接文档 · 树莓派智能小车与远程摄像头扩展

> 更新日期：2026-12-11  
> 当前开发分支：`feat/local-tasks-prep`（基于 `origin/main` `ef8d58c`）  
> 远程同步状态：已推送至 `origin/feat/local-tasks-prep`，可在 GitHub 发起 Pull Request 合并至 `main`。

---

## 一、本轮全部改动总览

### 1. 课程任务补齐
- **任务 12 / 17–19 / 27–28**（已有提交 `4dc99f3`、`8dccffc`）：补齐任务 12 一分钟自动行驶（已实车验收）、任务 17–19 超声波滤波与校准模式、任务 27–28 演示与总结文档。
- **任务 14 自动循迹**：新增 [task14/xj.c](task14/xj.c)（WiringPi 双路红外循迹，适配任务 13 标定：左 WiringPi 23 / 右 WiringPi 25，白=0 / 黑=1，支持 `decide`、`observe`、`drive` 模式与持续双黑自动停车），并同步更新 [README.md](README.md) 与 [task27-28/README.md](task27-28/README.md)。

### 2. 远程摄像头扩展全面优化（`extensions/`）
实现类游戏操控体验（按住移动键连续行驶 + 组合弧线转向 + 鼠标转动双轴云台）与离线可用的美化 FPV 网页驾驶舱：

| 文件 | 变更类型 | 核心职责与优化内容 |
| --- | --- | --- |
| [extensions/common/http_stream.py](extensions/common/http_stream.py) | 优化 | 新增 `FrameBroker` 条件变量广播与**按需 JPEG 编码**（无观众不编码、新帧到达立即推送、不重复发旧帧）；服务端启用 `TCP_NODELAY`。 |
| [extensions/common/camera.py](extensions/common/camera.py) | 优化 | 新增 `--fps`、`--device` 参数；CSI 支持帧率限制；Linux USB 摄像头自动协商 `MJPG` 格式以提升帧率。 |
| [extensions/common/motors.py](extensions/common/motors.py) | 优化 | 仅在电机方向发生变化时先归零 PWM，消除连续差速调速时的轻微顿挫；保持 40% 占空比硬上限。 |
| [extensions/common/gimbal.py](extensions/common/gimbal.py) | 新增 | 零第三方依赖的 Linux `/dev/i2c-1` PCA9685 直驱（兼容 `task25`/`task26` 的 `flock` 排他锁），50 Hz 限速平滑插值，空闲 0.65 秒自动断电防抖，支持虚拟驱动自测与演示。 |
| [extensions/manual/drive_state.py](extensions/manual/drive_state.py) | 优化 | 新增 `DriveKeys` 与 `mix_vector`，支持 8 向连续移动与弧线转向（`W+A`/`W+D`/`S+A`/`S+D`）、对向键互消、档位速度（18%/25%/35%）与临时加速（+10%，上限 40%）。 |
| [extensions/manual/car_server.py](extensions/manual/car_server.py) | 优化 | 升级为 HTTP/1.1 Keep-Alive 长连接；新增统一游戏控制接口 `/api/control`、云台 `/api/gimbal`、速度 `/api/speed`、画质 `/api/quality`、状态 `/api/status`、截图 `/snapshot`；保留旧版 `POST /drive` 兼容与 0.5 秒无画面/0.7 秒失联自动停车；新增 `--demo` 3D 模拟模式；修复长连接空闲超时日志异常。 |
| [extensions/manual/web/](extensions/manual/web/index.html) | 新增 | 纯静态离线 **PI-ROVER FPV 网页驾驶舱**（`index.html`、`app.css`、`app.js`）：动态水平方位刻度尺、右侧俯仰标尺、中心光学准星、实时机械键帽与左右轮力矩条、FPS/RTT/温度遥测、指针锁定 FPS 鼠标视角 + 拖拽转云台、右侧调校抽屉、移动端自适应。 |
| [extensions/manual/desktop.py](extensions/manual/desktop.py) | 优化 | 改用 `read1` 消除 4096 字节缓冲导致的整帧延迟、仅解码最新帧、按帧缓存缩放结果、HTTP/1.1 Keep-Alive 长连接；同步支持组合弧线、`Shift` 加速、拖拽或 `F`/`Tab` 锁定鼠标转云台、`R` 回中、`P` 截图；保留 `--view` 供视觉跟随预览使用。 |
| [extensions/README.md](extensions/README.md) | 更新 | 补齐网页驾驶舱、游戏快捷键、云台参数、`--demo` 模式与 7 项自测说明。 |

---

## 二、硬件映射与默认安全参数

- **电机（BCM 编号，与任务 12 一致）**：`AIN1=22`、`AIN2=27`、`BIN1=25`、`BIN2=24`、`PWMA=18`、`PWMB=23`；PWM 1000 Hz，默认占空比 `25%`，硬上限 `40%`。
- **云台（PCA9685 I²C 地址 `0x40`，50 Hz）**：
  - 左右轴（Pan）：`PW13`，中位 `80°`，安全范围 `10°～150°`，默认 `reverse_pan=True`（与 `task25/start_camera_gimbal.sh` 一致）。
  - 上下轴（Tilt）：`PW14`，中位 `10°`，安全范围 `0°～50°`，默认 `reverse_tilt=True`（与 `task25`、`extensions/follow/tilt.py` 一致）。
  - 空闲 `0.65 秒` 自动关闭 PWM 输出；进程退出自动停止电机并关闭云台 PWM。
- **失联与盲开保护**：
  - 摄像头超过 `0.5 秒` 无新画面：车端清空旧帧、强制停车，行驶请求返回 `503`。
  - 控制端超过 `0.7 秒` 无新指令：看门狗自动停车。
  - 网页失焦、切标签页、关闭页面或按 `Space`：立即发送停车指令。

---

## 三、服务端接口速查（默认端口 `8090`）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /` | 网页驾驶舱入口（`extensions/manual/web/index.html`） |
| `GET /assets/<file>` | 静态资源（`app.css`、`app.js`） |
| `GET /stream` | 低延迟 MJPEG 视频流（支持 `?fps=N`） |
| `GET /snapshot` | 获取当前单帧 JPEG 截图 |
| `GET /api/status` | 返回相机（ready/fps/quality）、行驶状态、云台角度与树莓派温度 JSON |
| `POST /api/control` | 统一低延迟游戏接口：`{throttle, steer, speed, dpan, dtilt, pan, tilt, center, base_speed}` |
| `POST /api/gimbal` | 单独控制云台：`{dpan, dtilt}` / `{pan, tilt}` / `{center: true}` / `{reverse_pan, reverse_tilt}` |
| `POST /api/speed` | 调整默认档位占空比：`{speed: 1..40}` |
| `POST /api/quality` | 实时调整图传 JPEG 画质：`{quality: 30..95}` |
| `POST /drive` | 向后兼容接口，支持纯文本动作或 JSON |

---

## 四、实车部署与日常操作

### 1. 树莓派端启动（项目目录 `~/car-course`）
```bash
cd ~/car-course
python3 extensions/manual/car_server.py
```
- 常用参数：`--rotate 180`（画面倒置）、`--mirror`（左右镜像）、`--no-gimbal`（禁用云台）、`--fps 15 --quality 60`（弱网优化）、`--speed 20`（初始速度）。
- 后台运行示例：
  ```bash
  nohup python3 -u extensions/manual/car_server.py >/tmp/car_server.log 2>&1 </dev/null &
  ```
- 查看日志 / 停止服务：
  ```bash
  tail -f /tmp/car_server.log
  pkill -SIGINT -f car_server.py
  ```

### 2. 电脑 / 手机端连接
- **浏览器网页驾驶舱（推荐）**：打开 `http://zoey.local:8090/` 或 `http://<树莓派IP>:8090/`
- **Pygame 桌面窗口**：`python3 extensions/manual/desktop.py <树莓派IP>`（加 `--view` 仅看画面）
- **本地无硬件演示**：`python3 extensions/manual/car_server.py --demo`，浏览器打开 `http://127.0.0.1:8090/`

### 3. 网页端主要快捷键
- `W A S D`：连续移动与组合弧线转向（基于 `event.code`，不受中文输入法影响）
- `Shift`：按住临时加速（+10%，上限 40%）
- 拖动画面 / 按 `F` 或双击锁定鼠标视角：控制云台上下左右（`Esc` 退出指针锁定）
- `↑ ↓ ← →`：键盘微调云台；`R` 或鼠标中键：云台回中
- `1 / 2 / 3` 或 `+/-`：切档 / 调速；`P`：截图；`Space`：急停

---

## 五、已验证项目与后续待办

### 已完成验证
- **7 项模块自测全部通过**（本地 Windows Python 3.13 与树莓派 Python 3.11 均已跑通）：
  ```bash
  python3 extensions/common/gimbal.py
  python3 extensions/manual/drive_state.py
  python3 extensions/manual/jpeg_stream.py
  python3 extensions/manual/desktop.py --self-test
  python3 extensions/manual/car_server.py --self-test
  python3 extensions/follow/guide.py
  python3 extensions/follow/follow_blue.py --self-test
  ```
- **浏览器端 UI 与交互实测通过**：桌面端（1280×800）与移动端（390×844）均无报错、无溢出，鼠标拖拽云台、WASD+Shift 组合弧线、急停、回中与设置抽屉均已核验。
- **树莓派实车联调通过**：已在 `zoey.local` 同步并启动，确认 USB 摄像头 `640×480`（实测 ~19 FPS）、PCA9685 `PW13/PW14` 云台 I²C 直驱与网页驾驶舱正常在线。

### 交接后待继续事项
1. **合并分支**：在 GitHub 将 `feat/local-tasks-prep` 发起 PR 并合入 `main`；合并后树莓派端执行 `git pull` 即可与远程保持一致。
2. **实车操控微调**：若现场发现云台 Pan/Tilt 方向与习惯相反，可直接在网页右上角「设置」中切换反转开关，或启动时传 `--no-reverse-pan` / `--no-reverse-tilt`。
3. **其余课程实验收尾**（见 [task27-28/README.md](task27-28/README.md)）：
   - 任务 14：`./build/track` 黑线赛道实车测试；
   - 任务 16：右侧红外避障复测；
   - 任务 17–18：20 cm / 40 cm 两组固定距离超声波校准；
   - 任务 27–28：现场演示评分。

### 注意事项
- 同一时间只能运行一个占用摄像头 / 电机 / I²C / 8090 端口的程序，切勿在另一终端重复启动旧版 `car_server.py` 或同时运行 `follow_blue.py`、`task25`/`task26`。
- 若树莓派长时间高负载驱动出现图传卡顿，可用 `vcgencmd get_throttled` 检查供电状态，并在网页设置中适当调低 JPEG 画质或启动时加 `--fps 15`。
