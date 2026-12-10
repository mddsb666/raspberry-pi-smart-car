#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wiringPi.h>
#include <wiringPiI2C.h>
#include "pca9685.h"

enum { ADDRESS = 0x40, FREQUENCY = 50, PIN_BASE = 300, DEFAULT_CHANNEL = 12 };
static volatile sig_atomic_t interrupted;

static void stop_signal(int signal_number)
{
    (void)signal_number;
    interrupted = 1;
}

int main(int argc, char **argv)
{
    if ((argc < 2 || argc > 3) || (strcmp(argv[1], "check") && strcmp(argv[1], "test"))) {
        fprintf(stderr, "用法：%s [check|test] [通道 0～15，默认 %d]\n", argv[0], DEFAULT_CHANNEL);
        return 2;
    }

    int channel = DEFAULT_CHANNEL;
    if (argc == 3) {
        char *end = NULL;
        long value = strtol(argv[2], &end, 10);
        if (end == argv[2] || *end || value < 0 || value > 15) {
            fputs("通道编号必须在 0～15 之间。\n", stderr);
            return 2;
        }
        channel = (int)value;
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
    close(fd);
    if (mode < 0 || off < 0) {
        perror("读取舵机驱动失败");
        return 1;
    }
    if (strcmp(argv[1], "check") == 0) {
        printf("驱动板地址 0x40 可读，MODE1=0x%02x，通道 %d 的输出寄存器状态为 0x%02x。\n", mode, channel, off);
        return 0;
    }

    signal(SIGINT, stop_signal);
    signal(SIGTERM, stop_signal);
    signal(SIGHUP, stop_signal);
    if (wiringPiSetup() < 0) return 1;
    fd = pca9685Setup(PIN_BASE, ADDRESS, FREQUENCY);
    if (fd < 0) return 1;

    const unsigned angles[] = {90, 75, 105, 90};
    for (size_t i = 0; i < sizeof angles / sizeof angles[0] && !interrupted; ++i) {
        /* 沿用车上源码的标称角度换算，实际角度取决于舵机安装。 */
        double pulse_ms = 0.5 + angles[i] / 90.0;
        int ticks = (int)(pulse_ms * FREQUENCY * 4096 / 1000 + 0.5);
        printf("发送标称角度 %u 度。\n", angles[i]);
        fflush(stdout);
        pca9685PWMWrite(fd, channel, 0, ticks);
        for (int ms = 0; ms < 800 && !interrupted; ms += 20) delay(20);
    }
    pca9685FullOff(fd, channel, 1);
    off = wiringPiI2CReadReg8(fd, off_register);
    close(fd);
    if (off < 0 || !(off & 0x10)) {
        fprintf(stderr, "未能确认通道 %d 已停止输出。\n", channel);
        return 1;
    }
    printf("通道 %d 的输出已关闭。\n", channel);
    return interrupted ? 130 : 0;
}
