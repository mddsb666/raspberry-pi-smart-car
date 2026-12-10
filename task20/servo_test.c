#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wiringPi.h>
#include <wiringPiI2C.h>
#include "pca9685.h"

enum { ADDRESS = 0x40, FREQUENCY = 50, PIN_BASE = 300, DEFAULT_CHANNEL = 12 };
enum { RAMP_STEP_TICKS = 5, RAMP_INTERVAL_MS = 100 };
static volatile sig_atomic_t interrupted;

static void stop_signal(int signal_number)
{
    (void)signal_number;
    interrupted = 1;
}

static int parse_value(const char *argument, long minimum, long maximum)
{
    char *end;
    long value = strtol(argument, &end, 10);
    return end == argument || *end || value < minimum || value > maximum ? -1 : (int)value;
}

static int angle_ticks(int angle)
{
    /* 沿用车上源码的标称角度换算，实际角度取决于舵机安装。 */
    double pulse_ms = 0.5 + angle / 90.0;
    return (int)(pulse_ms * FREQUENCY * 4096 / 1000 + 0.5);
}

static void wait_ms(int duration)
{
    for (int elapsed = 0; elapsed < duration && !interrupted; elapsed += 20)
        delay(20);
}

static int write_verified(int fd, int channel, int ticks)
{
    pca9685PWMWrite(fd, channel, 0, ticks);
    int on, off;
    pca9685PWMRead(fd, channel, &on, &off);
    return on == 0 && off == ticks;
}

static int move_gradually(int fd, int channel, int target)
{
    int on, off;
    pca9685PWMRead(fd, channel, &on, &off);
    if (on < 0 || off < 0)
        return 0;

    /* 关闭输出时仍保留最后一次计数，缓动从该目标开始。 */
    int current = off & 0x0fff;
    if (on != 0 || current < angle_ticks(0) || current > angle_ticks(180)) {
        current = angle_ticks(90);
        puts("驱动板无有效的上次位置记录，使用标称中位作为缓动起点。");
    }
    while (!interrupted) {
        if (!write_verified(fd, channel, current))
            return 0;
        if (current == target)
            break;
        wait_ms(RAMP_INTERVAL_MS);
        int remaining = target - current;
        if (remaining > RAMP_STEP_TICKS)
            remaining = RAMP_STEP_TICKS;
        if (remaining < -RAMP_STEP_TICKS)
            remaining = -RAMP_STEP_TICKS;
        current += remaining;
    }
    return 1;
}

int main(int argc, char **argv)
{
    int checking = argc >= 2 && argc <= 3 && strcmp(argv[1], "check") == 0;
    int testing = argc >= 2 && argc <= 3 && strcmp(argv[1], "test") == 0;
    int wide = argc == 4 && strcmp(argv[1], "set-wide") == 0;
    int setting = wide || (argc == 4 && strcmp(argv[1], "set") == 0);
    int disabling = argc == 3 && strcmp(argv[1], "off") == 0;
    if (!checking && !testing && !setting && !disabling) {
        fprintf(stderr, "用法：%s check|test [通道]，或 set|set-wide 通道 角度，或 off 通道\n", argv[0]);
        return 2;
    }

    int channel = argc >= 3 ? parse_value(argv[2], 0, 15) : DEFAULT_CHANNEL;
    int minimum = wide ? 0 : 75;
    int maximum = wide ? 180 : 105;
    int target = setting ? parse_value(argv[3], minimum, maximum) : 90;
    if (channel < 0 || target < 0) {
        fprintf(stderr, "通道编号须在 0～15 之间，单次定位角度须在 %d～%d 度之间。\n",
                minimum, maximum);
        return 2;
    }
    /* 每个输出通道占 4 个寄存器，0x09 是 0 号通道的关闭计数高字节。 */
    int off_register = 0x09 + 4 * channel;
    int fd = wiringPiI2CSetupInterface("/dev/i2c-1", ADDRESS);
    if (fd < 0) {
        perror("打开舵机驱动失败");
        return 1;
    }
    int mode = wiringPiI2CReadReg8(fd, 0x00);
    int off = wiringPiI2CReadReg8(fd, off_register);
    if (disabling && off >= 0 && wiringPiI2CWriteReg8(fd, off_register, off | 0x10) == 0)
        off = wiringPiI2CReadReg8(fd, off_register);
    else if (disabling)
        off = -1;
    close(fd);
    if (mode < 0 || off < 0) {
        perror("读取舵机驱动失败");
        return 1;
    }
    if (checking) {
        printf("驱动板地址 0x40 可读，MODE1=0x%02x，通道 %d 的输出寄存器状态为 0x%02x。\n", mode, channel, off);
        return 0;
    }
    if (disabling)
        return (off & 0x10) ? 0 : 1;

    signal(SIGINT, stop_signal);
    signal(SIGTERM, stop_signal);
    signal(SIGHUP, stop_signal);
    if (wiringPiSetup() < 0) return 1;
    fd = pca9685Setup(PIN_BASE, ADDRESS, FREQUENCY);
    if (fd < 0) return 1;

    const int demonstration[] = {90, 75, 105, 90};
    const int *angles = setting ? &target : demonstration;
    const size_t count = setting ? 1 : sizeof demonstration / sizeof demonstration[0];
    int verified = 1;
    for (size_t i = 0; i < count && !interrupted; ++i) {
        int ticks = angle_ticks(angles[i]);
        printf("通道 %d 发送标称角度 %d 度。\n", channel, angles[i]);
        fflush(stdout);
        verified = wide ? move_gradually(fd, channel, ticks) : write_verified(fd, channel, ticks);
        if (!verified) {
            fputs("舵机脉冲读回与目标不一致。\n", stderr);
            break;
        }
        wait_ms(wide ? 500 : 800);
    }
    pca9685FullOff(fd, channel, 1);
    off = wiringPiI2CReadReg8(fd, off_register);
    close(fd);
    if (off < 0 || !(off & 0x10)) {
        fprintf(stderr, "未能确认通道 %d 已停止输出。\n", channel);
        return 1;
    }
    printf("通道 %d 的输出已关闭。\n", channel);
    return interrupted ? 130 : !verified;
}
