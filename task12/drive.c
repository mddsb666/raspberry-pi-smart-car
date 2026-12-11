#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <wiringPi.h>
#include <softPwm.h>
/* WiringPi 编号；对应 BCM18、27、22、23、24、25。 */
#define PWMA 1
#define AIN2 2
#define AIN1 3
#define PWMB 4
#define BIN2 5
#define BIN1 6
static volatile sig_atomic_t interrupted=0;
static int pwm_a=0,pwm_b=0;
static const int pins[]={PWMA,AIN2,AIN1,PWMB,BIN2,BIN1};
static void stop_signal(int number) { (void)number; interrupted=1; }
static void wait_ms(unsigned duration) {
    for (unsigned elapsed=0; elapsed<duration && !interrupted; elapsed+=10) delay(10);
}
void t_stop(unsigned duration) {
    if (pwm_a) softPwmWrite(PWMA,0);
    if (pwm_b) softPwmWrite(PWMB,0);
    digitalWrite(AIN1,LOW);digitalWrite(AIN2,LOW);
    digitalWrite(BIN1,LOW);digitalWrite(BIN2,LOW);
    wait_ms(duration);
}
static void cleanup(void) {
    t_stop(0);
    if (pwm_a) { softPwmStop(PWMA);pwm_a=0; }
    if (pwm_b) { softPwmStop(PWMB);pwm_b=0; }
    for (unsigned i=0;i<sizeof pins/sizeof pins[0];++i) digitalWrite(pins[i],LOW);
}
/* 两侧反向转动实现原地转向，切换前先撤销 PWM。 */
static void move_sides(int a_forward,int b_forward,unsigned speed,unsigned duration) {
    t_stop(0);
    if (interrupted) return;
    digitalWrite(AIN1,a_forward?HIGH:LOW);digitalWrite(AIN2,a_forward?LOW:HIGH);
    digitalWrite(BIN1,b_forward?HIGH:LOW);digitalWrite(BIN2,b_forward?LOW:HIGH);
    softPwmWrite(PWMA,(int)speed);softPwmWrite(PWMB,(int)speed);
    wait_ms(duration);t_stop(0);
}
void t_up(unsigned speed,unsigned duration) { move_sides(1,1,speed,duration); }
void t_down(unsigned speed,unsigned duration) { move_sides(0,0,speed,duration); }
void t_left(unsigned speed,unsigned duration) { move_sides(0,1,speed,duration); }
void t_right(unsigned speed,unsigned duration) { move_sides(1,0,speed,duration); }
typedef enum { ACT_STOP=0, ACT_UP, ACT_DOWN, ACT_LEFT, ACT_RIGHT } auto_action;
typedef struct {
    auto_action action;
    unsigned duration_ms;
    const char *label;
} route_step;
/* 单个循环 15 秒，默认循环 4 轮构成 60 秒自动行驶；每次换向前插入短时停车缓冲。 */
static const route_step auto_route[]={
    {ACT_UP,2500,"前进"}, {ACT_STOP,500,"停车缓冲"},
    {ACT_LEFT,800,"左转"}, {ACT_STOP,700,"停车缓冲"},
    {ACT_UP,2500,"前进"}, {ACT_STOP,500,"停车缓冲"},
    {ACT_RIGHT,800,"右转"}, {ACT_STOP,700,"停车缓冲"},
    {ACT_DOWN,2000,"后退"}, {ACT_STOP,500,"停车缓冲"},
    {ACT_RIGHT,800,"右转"}, {ACT_STOP,700,"停车缓冲"},
    {ACT_LEFT,800,"左转"}, {ACT_STOP,1200,"轮次停车"}
};
static void run_auto_route(unsigned speed,unsigned total_seconds,int dry_run) {
    unsigned remaining_ms=total_seconds*1000U;
    unsigned elapsed_ms=0;
    unsigned step_index=0;
    const unsigned step_count=(unsigned)(sizeof auto_route/sizeof auto_route[0]);
    printf("一分钟自动行驶%s：占空比 %u%%，总时长 %u 秒。\n",
           dry_run?"（预演模式，不驱动电机）":"",speed,total_seconds);
    fflush(stdout);
    while (remaining_ms>0 && !interrupted) {
        const route_step *step=&auto_route[step_index%step_count];
        unsigned run_ms=step->duration_ms<remaining_ms?step->duration_ms:remaining_ms;
        printf("[%4.1f s] %-8s %4u ms\n",elapsed_ms/1000.0,step->label,run_ms);
        fflush(stdout);
        if (!dry_run) {
            if (step->action==ACT_UP) t_up(speed,run_ms);
            else if (step->action==ACT_DOWN) t_down(speed,run_ms);
            else if (step->action==ACT_LEFT) t_left(speed,run_ms);
            else if (step->action==ACT_RIGHT) t_right(speed,run_ms);
            else t_stop(run_ms);
        }
        elapsed_ms+=run_ms;
        remaining_ms-=run_ms;
        ++step_index;
    }
    if (!dry_run) t_stop(0);
    printf("自动行驶%s，累计计划时长 %.1f 秒。\n",
           interrupted?"已中断":"已完成",elapsed_ms/1000.0);
}
static int parse_number(const char *text,long low,long high,unsigned *result) {
    char *end;long value=strtol(text,&end,10);
    if (!*text || *end || value<low || value>high) return -1;
    *result=(unsigned)value;return 0;
}
int main(int argc,char **argv) {
    const char *mode=argc>1?argv[1]:"test";
    int is_auto=!strcmp(mode,"auto");
    int is_plan=!strcmp(mode,"plan");
    unsigned speed=25,duration=is_auto||is_plan?60:500;
    if (argc>4 ||
        (strcmp(mode,"test") && strcmp(mode,"forward") && strcmp(mode,"backward") &&
         strcmp(mode,"left") && strcmp(mode,"right") && strcmp(mode,"stop") &&
         !is_auto && !is_plan) ||
        (argc>2 && parse_number(argv[2],1,40,&speed)) ||
        (argc>3 && parse_number(argv[3],is_auto||is_plan?10:100,is_auto||is_plan?120:1500,&duration))) {
        fprintf(stderr,"用法：%s [test|left|right|forward|backward|stop] [占空比1～40] [时长100～1500毫秒]\n"
                       "      %s [auto|plan] [占空比1～40] [总时长10～120秒，默认60]\n",argv[0],argv[0]);
        return 1;
    }
    if (is_plan) { run_auto_route(speed,duration,1); return 0; }
    signal(SIGINT,stop_signal);signal(SIGTERM,stop_signal);signal(SIGHUP,stop_signal);
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr);return 1; }
    for (unsigned i=0;i<sizeof pins/sizeof pins[0];++i) { pinMode(pins[i],OUTPUT);digitalWrite(pins[i],LOW); }
    atexit(cleanup);
    if (!strcmp(mode,"stop")) { puts("全部电机控制引脚已关闭。");return 0; }
    if (softPwmCreate(PWMA,0,100)) return 1;
    pwm_a=1;
    if (softPwmCreate(PWMB,0,100)) return 1;
    pwm_b=1;
    if (is_auto) { run_auto_route(speed,duration,0); puts("任务12自动行驶结束，电机已停止。"); return interrupted?130:0; }
    if (!strcmp(mode,"forward")) { printf("前进：%u%%，%u毫秒。\n",speed,duration);fflush(stdout);t_up(speed,duration); }
    if (!strcmp(mode,"backward")) { printf("后退：%u%%，%u毫秒。\n",speed,duration);fflush(stdout);t_down(speed,duration); }
    if (!strcmp(mode,"left") || !strcmp(mode,"test")) {
        printf("左转指令：%u%%，%u毫秒。\n",speed,duration);fflush(stdout);t_left(speed,duration);
    }
    if (!strcmp(mode,"test")) { puts("停车2秒。");fflush(stdout);t_stop(2000); }
    if ((!strcmp(mode,"right") || !strcmp(mode,"test")) && !interrupted) {
        printf("右转指令：%u%%，%u毫秒。\n",speed,duration);fflush(stdout);t_right(speed,duration);
    }
    if (!strcmp(mode,"test")) t_stop(2000);
    puts("任务12测试结束，电机已停止。");return interrupted?130:0;
}
