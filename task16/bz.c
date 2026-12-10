#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <softPwm.h>
#include <wiringPi.h>

/* WiringPi 编号。避障探头检测到障碍物时输出低电平。 */
enum { LEFT_SENSOR = 26, RIGHT_SENSOR = 27 };
enum { PWMA = 1, AIN2 = 2, AIN1 = 3, PWMB = 4, BIN2 = 5, BIN1 = 6 };
enum Action { STOP, FORWARD, LEFT, RIGHT };
static const char *const action_names[] = {"停车", "前进", "左转", "右转"};
static const int motor_pins[] = {PWMA, AIN2, AIN1, PWMB, BIN2, BIN1};
static volatile sig_atomic_t interrupted;
static int pwm_a_ready, pwm_b_ready;

static enum Action choose_action(int left, int right)
{
    if (left == HIGH && right == HIGH) return FORWARD;
    if (left == LOW && right == HIGH) return RIGHT;
    if (left == HIGH && right == LOW) return LEFT;
    return STOP;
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
    if (pwm_a_ready) softPwmStop(PWMA);
    if (pwm_b_ready) softPwmStop(PWMB);
    for (size_t i = 0; i < sizeof motor_pins / sizeof motor_pins[0]; ++i) {
        digitalWrite(motor_pins[i], LOW);
    }
}

static void drive(enum Action action)
{
    digitalWrite(AIN1, action == LEFT ? LOW : HIGH);
    digitalWrite(AIN2, action == LEFT ? HIGH : LOW);
    digitalWrite(BIN1, action == RIGHT ? LOW : HIGH);
    digitalWrite(BIN2, action == RIGHT ? HIGH : LOW);
    softPwmWrite(PWMA, 25);
    softPwmWrite(PWMB, 25);
}

static void report_action(int left, int right, enum Action action)
{
    printf("左=%d 右=%d -> %s\n", left, right, action_names[action]);
    fflush(stdout);
}

static int read_argument(const char *text)
{
    if (strcmp(text, "0") == 0) return LOW;
    if (strcmp(text, "1") == 0) return HIGH;
    return -1;
}

int main(int argc, char **argv)
{
    if (argc == 4 && strcmp(argv[1], "decide") == 0) {
        int left = read_argument(argv[2]);
        int right = read_argument(argv[3]);
        if (left < 0 || right < 0) return 2;
        puts(action_names[choose_action(left, right)]);
        return 0;
    }

    /* 默认只观察，实际行驶需要明确指定 drive。 */
    if (argc > 2 || (argc == 2 && strcmp(argv[1], "observe") != 0 &&
                     strcmp(argv[1], "drive") != 0)) {
        fprintf(stderr, "用法：%s [observe|drive]，或 %s decide 左电平 右电平\n", argv[0], argv[0]);
        return 2;
    }
    int move = argc == 2 && strcmp(argv[1], "drive") == 0;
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
    }

    const unsigned duration = move ? 1500 : 2500;
    unsigned start = millis();
    unsigned stopped_at = start;
    enum Action active = STOP;
    enum Action previous = (enum Action)-1;

    while (!interrupted && (unsigned)(millis() - start) < duration) {
        int left = digitalRead(LEFT_SENSOR);
        int right = digitalRead(RIGHT_SENSOR);
        enum Action action = choose_action(left, right);
        if (move && action != active) {
            if (active != STOP) {
                stop_motors();
                active = STOP;
                stopped_at = millis();
            } else if (!interrupted && (unsigned)(millis() - stopped_at) >= 50) {
                drive(action);
                active = action;
            }
        }
        if (action != previous) {
            report_action(left, right, action);
            previous = action;
        }
        if (move && action == STOP) break;
        delay(10);
    }
    if (move) {
        stop_motors();
        puts("行驶测试已结束，电机已停止。");
    }
    return interrupted ? 130 : 0;
}
