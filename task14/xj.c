#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <softPwm.h>
#include <wiringPi.h>

/*
 * 任务 14：双路红外自动循迹（WiringPi 编号）
 * 任务 13 实车标定：左探头 WiringPi 23 (BCM 13)、右探头 WiringPi 25 (BCM 26)
 * 实测电平：白色为 LOW (0)，黑色为 HIGH (1)
 */
enum { LEFT_SENSOR = 23, RIGHT_SENSOR = 25 };
enum { PWMA = 1, AIN2 = 2, AIN1 = 3, PWMB = 4, BIN2 = 5, BIN1 = 6 };
enum {
    DEFAULT_SPEED = 25,
    MAX_SPEED = 40,
    DEFAULT_OBSERVE_SEC = 10,
    DEFAULT_DRIVE_SEC = 15,
    MAX_DURATION_SEC = 120,
    SWITCH_DEADTIME_MS = 30,
    BOTH_BLACK_STOP_MS = 500,
    LOOP_DELAY_MS = 10
};

enum Action { STOP = 0, FORWARD, LEFT, RIGHT };
static const char *const action_names[] = {"停车", "前进", "左转", "右转"};
static const int motor_pins[] = {PWMA, AIN2, AIN1, PWMB, BIN2, BIN1};

static volatile sig_atomic_t interrupted = 0;
static int pwm_a_ready = 0;
static int pwm_b_ready = 0;

/* 双路循迹决策：白=0、黑=1；双白直行，单侧压黑线向该侧修正，双黑停车。 */
static enum Action choose_action(int left, int right)
{
    if (left == LOW && right == LOW) return FORWARD;
    if (left == HIGH && right == LOW) return LEFT;
    if (left == LOW && right == HIGH) return RIGHT;
    return STOP;
}

static const char *level_label(int level)
{
    return level == HIGH ? "黑" : "白";
}

static void handle_signal(int signal_number)
{
    (void)signal_number;
    interrupted = 1;
}

static void stop_motors(void)
{
    if (pwm_a_ready) softPwmWrite(PWMA, 0);
    if (pwm_b_ready) softPwmWrite(PWMB, 0);
    digitalWrite(AIN1, LOW);
    digitalWrite(AIN2, LOW);
    digitalWrite(BIN1, LOW);
    digitalWrite(BIN2, LOW);
}

static void cleanup(void)
{
    stop_motors();
    if (pwm_a_ready) {
        softPwmStop(PWMA);
        pwm_a_ready = 0;
    }
    if (pwm_b_ready) {
        softPwmStop(PWMB);
        pwm_b_ready = 0;
    }
    for (size_t i = 0; i < sizeof motor_pins / sizeof motor_pins[0]; ++i) {
        digitalWrite(motor_pins[i], LOW);
    }
}

/* 与 task12/drive.c、task16/bz.c 极性保持一致。 */
static void drive_action(enum Action action, unsigned speed)
{
    if (action == STOP) {
        stop_motors();
        return;
    }
    digitalWrite(AIN1, action == LEFT ? LOW : HIGH);
    digitalWrite(AIN2, action == LEFT ? HIGH : LOW);
    digitalWrite(BIN1, action == RIGHT ? LOW : HIGH);
    digitalWrite(BIN2, action == RIGHT ? HIGH : LOW);
    softPwmWrite(PWMA, (int)speed);
    softPwmWrite(PWMB, (int)speed);
}

/* 3 次快速多数表决滤波，抑制单次光学/电平毛刺。 */
static void read_sensors_filtered(int *left, int *right)
{
    int left_ones = 0;
    int right_ones = 0;
    for (int i = 0; i < 3; ++i) {
        left_ones += digitalRead(LEFT_SENSOR) == HIGH ? 1 : 0;
        right_ones += digitalRead(RIGHT_SENSOR) == HIGH ? 1 : 0;
        if (i < 2) delay(1);
    }
    *left = left_ones >= 2 ? HIGH : LOW;
    *right = right_ones >= 2 ? HIGH : LOW;
}

static void report_state(unsigned elapsed_ms, int left, int right, enum Action action)
{
    printf("[%5.1f s] 左=%d(%s) 右=%d(%s) -> %s\n",
           elapsed_ms / 1000.0,
           left, level_label(left),
           right, level_label(right),
           action_names[action]);
    fflush(stdout);
}

static int parse_bit(const char *text)
{
    if (strcmp(text, "0") == 0) return LOW;
    if (strcmp(text, "1") == 0) return HIGH;
    return -1;
}

static int parse_range(const char *text, long low, long high, unsigned *result)
{
    char *end = NULL;
    long value = strtol(text, &end, 10);
    if (!*text || *end || value < low || value > high) return -1;
    *result = (unsigned)value;
    return 0;
}

static void print_usage(const char *prog)
{
    fprintf(stderr,
            "用法：\n"
            "  %s [observe] [时长1~%d秒，默认%d]             只读探头并显示循迹决策（不驱动电机）\n"
            "  %s drive [占空比1~%d，默认%d] [时长1~%d秒，默认%d]  低速实车自动循迹\n"
            "  %s decide <左电平0|1> <右电平0|1>             纯逻辑测试（白=0，黑=1）\n",
            prog, MAX_DURATION_SEC, DEFAULT_OBSERVE_SEC,
            prog, MAX_SPEED, DEFAULT_SPEED, MAX_DURATION_SEC, DEFAULT_DRIVE_SEC,
            prog);
}

int main(int argc, char **argv)
{
    if (argc == 4 && strcmp(argv[1], "decide") == 0) {
        int left = parse_bit(argv[2]);
        int right = parse_bit(argv[3]);
        if (left < 0 || right < 0) {
            print_usage(argv[0]);
            return 2;
        }
        puts(action_names[choose_action(left, right)]);
        return 0;
    }

    int move = 0;
    unsigned speed = DEFAULT_SPEED;
    unsigned duration_sec = DEFAULT_OBSERVE_SEC;

    if (argc == 1) {
        move = 0;
    } else if (strcmp(argv[1], "observe") == 0) {
        move = 0;
        if (argc > 3 || (argc == 3 && parse_range(argv[2], 1, MAX_DURATION_SEC, &duration_sec) != 0)) {
            print_usage(argv[0]);
            return 2;
        }
    } else if (strcmp(argv[1], "drive") == 0) {
        move = 1;
        duration_sec = DEFAULT_DRIVE_SEC;
        if (argc > 4 ||
            (argc >= 3 && parse_range(argv[2], 1, MAX_SPEED, &speed) != 0) ||
            (argc == 4 && parse_range(argv[3], 1, MAX_DURATION_SEC, &duration_sec) != 0)) {
            print_usage(argv[0]);
            return 2;
        }
    } else {
        print_usage(argv[0]);
        return 2;
    }

    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);
    signal(SIGHUP, handle_signal);

    if (wiringPiSetup() < 0) {
        fputs("GPIO 初始化失败。\n", stderr);
        return 1;
    }

    pinMode(LEFT_SENSOR, INPUT);
    pinMode(RIGHT_SENSOR, INPUT);

    if (move) {
        for (size_t i = 0; i < sizeof motor_pins / sizeof motor_pins[0]; ++i) {
            pinMode(motor_pins[i], OUTPUT);
            digitalWrite(motor_pins[i], LOW);
        }
        if (atexit(cleanup) != 0) return 1;
        pwm_a_ready = softPwmCreate(PWMA, 0, 100) == 0;
        pwm_b_ready = softPwmCreate(PWMB, 0, 100) == 0;
        if (!pwm_a_ready || !pwm_b_ready) {
            fputs("PWM 初始化失败。\n", stderr);
            return 1;
        }
        printf("任务 14 自动循迹（行驶模式）：占空比 %u%%，时长 %u 秒，按 Ctrl+C 随时急停。\n",
               speed, duration_sec);
    } else {
        printf("任务 14 自动循迹（观察模式，不驱动电机）：时长 %u 秒，按 Ctrl+C 退出。\n",
               duration_sec);
    }
    fflush(stdout);

    const unsigned duration_ms = duration_sec * 1000U;
    unsigned start = millis();
    unsigned stopped_at = start;
    unsigned both_black_since = 0;
    int both_black_active = 0;
    enum Action active = STOP;
    enum Action previous = STOP;
    int has_previous = 0;

    while (!interrupted && (unsigned)(millis() - start) < duration_ms) {
        int left = LOW;
        int right = LOW;
        read_sensors_filtered(&left, &right);

        unsigned now = millis();
        unsigned elapsed = (unsigned)(now - start);
        enum Action desired = choose_action(left, right);

        if (!has_previous || desired != previous) {
            report_state(elapsed, left, right, desired);
            previous = desired;
            has_previous = 1;
        }

        if (move) {
            if (desired == STOP) {
                if (active != STOP) {
                    stop_motors();
                    active = STOP;
                    stopped_at = now;
                }
                if (!both_black_active) {
                    both_black_active = 1;
                    both_black_since = now;
                } else if ((unsigned)(now - both_black_since) >= BOTH_BLACK_STOP_MS) {
                    puts("持续检测到双黑停止线，已停车。");
                    break;
                }
            } else {
                both_black_active = 0;
                if (desired != active) {
                    if (active != STOP) {
                        stop_motors();
                        active = STOP;
                        stopped_at = now;
                    } else if (!interrupted && (unsigned)(now - stopped_at) >= SWITCH_DEADTIME_MS) {
                        drive_action(desired, speed);
                        active = desired;
                    }
                }
            }
        }

        delay(LOOP_DELAY_MS);
    }

    if (move) {
        stop_motors();
        printf("任务 14 循迹行驶%s，电机已停止。\n", interrupted ? "已中断" : "已结束");
    } else {
        printf("任务 14 观察%s。\n", interrupted ? "已中断" : "已结束");
    }

    return interrupted ? 130 : 0;
}
