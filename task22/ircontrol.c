#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <linux/lirc.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef RECEIVER_PATH
#define RECEIVER_PATH "/dev/lirc0"
#endif

#ifndef DRIVE_PATH
#define DRIVE_PATH "/home/zoey/car-course/task12/drive"
#endif

static const char receiver[] = RECEIVER_PATH;
static const char drive[] = DRIVE_PATH;
static volatile sig_atomic_t exiting;
static pid_t motor;

static const struct {
    unsigned int code;
    char button;
    const char *label;
    const char *command;
} keys[] = {
    {0x18, '2', "前进", "forward"},
    {0x52, '8', "后退", "backward"},
    {0x08, '4', "左转", "left"},
    {0x5a, '6', "右转", "right"},
    {0x1c, '5', "停车", NULL},
};

static void request_exit(int signal_number)
{
    (void)signal_number;
    exiting = 1;
}

static void stop_motor(void)
{
    if (motor == 0)
        return;

    kill(motor, SIGTERM);
    while (waitpid(motor, NULL, 0) < 0 && errno == EINTR)
        continue;
    motor = 0;
}

static int handle_key(const struct lirc_scancode *frame, int armed)
{
    if (frame->rc_proto != RC_PROTO_NEC ||
        (frame->flags & LIRC_SCANCODE_FLAG_REPEAT))
        return 0;

    for (size_t i = 0; i < sizeof keys / sizeof keys[0]; i++) {
        if (keys[i].code != frame->scancode)
            continue;

        printf("按键 %c（0x%02X） → %s\n",
               keys[i].button, keys[i].code, keys[i].label);
        if (!armed)
            return 0;

        stop_motor();
        if (!keys[i].command || exiting)
            return 0;

        /* 每次短按只运行一个限时动作，电机由任务 12 程序关闭。 */
        pid_t child = fork();
        if (child < 0) {
            perror("启动电机程序失败");
            return -1;
        }
        if (child == 0) {
            signal(SIGINT, SIG_DFL);
            signal(SIGTERM, SIG_DFL);
            signal(SIGHUP, SIG_DFL);
            if (exiting)
                _exit(0);
            execl(drive, drive, keys[i].command, "25", "500", (char *)NULL);
            perror("执行电机程序失败");
            _exit(127);
        }
        motor = child;
        return 0;
    }
    return 0;
}

static int listen_for_keys(int fd, int armed)
{
    struct pollfd input = { .fd = fd, .events = POLLIN };

    while (!exiting) {
        if (motor > 0) {
            int status;
            if (waitpid(motor, &status, WNOHANG) == motor) {
                motor = 0;
                if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
                    fputs("电机程序异常退出，结束遥控。\n", stderr);
                    return 1;
                }
            }
        }

        int ready = poll(&input, 1, 50);
        if (exiting)
            break;
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready < 0 || (input.revents & (POLLERR | POLLHUP | POLLNVAL))) {
            fputs("红外接收已中断，结束遥控。\n", stderr);
            return 1;
        }
        if (ready == 0)
            continue;

        struct lirc_scancode frame;
        ssize_t received = read(fd, &frame, sizeof frame);
        if (received < 0 && (errno == EINTR || errno == EAGAIN))
            continue;
        if (received != (ssize_t)sizeof frame) {
            fputs("读取红外按键失败，结束遥控。\n", stderr);
            return 1;
        }
        if (handle_key(&frame, armed) < 0)
            return 1;
    }
    return 0;
}

int main(int argc, char **argv)
{
    int armed = argc == 2 && strcmp(argv[1], "--drive") == 0;
    if (argc != 1 && !armed) {
        fprintf(stderr, "用法：%s [--drive]\n", argv[0]);
        return 2;
    }
    if (armed && access(drive, X_OK) != 0) {
        perror("无法使用任务 12 电机程序");
        return 1;
    }

    int fd = open(receiver, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) {
        perror("打开红外接收设备失败");
        return 1;
    }
    if (flock(fd, LOCK_EX | LOCK_NB) < 0) {
        perror("无法独占遥控程序");
        close(fd);
        return 1;
    }
    unsigned int mode = LIRC_MODE_SCANCODE;
    if (ioctl(fd, LIRC_SET_REC_MODE, &mode) < 0) {
        perror("切换到扫描码接收模式失败");
        close(fd);
        return 1;
    }

    struct sigaction signal_action = { .sa_handler = request_exit };
    sigemptyset(&signal_action.sa_mask);
    sigaction(SIGINT, &signal_action, NULL);
    sigaction(SIGTERM, &signal_action, NULL);
    sigaction(SIGHUP, &signal_action, NULL);
    setvbuf(stdout, NULL, _IOLBF, 0);
    puts(armed ? "红外遥控就绪，每次短按最多运行 0.5 秒。"
               : "红外按键验证就绪，仅显示动作。");

    int result = listen_for_keys(fd, armed);
    stop_motor();
    close(fd);
    return result;
}
