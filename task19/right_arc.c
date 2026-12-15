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
/* 任务19右前转，右侧保持低电平。 */
int main(int argc,char **argv) {
    if(argc!=4 || strcmp(argv[1],"right") || strcmp(argv[2],"40") || strcmp(argv[3],"200")) return 2;
    signal(SIGINT,stop_signal);signal(SIGTERM,stop_signal);signal(SIGHUP,stop_signal);
    if(wiringPiSetup()<0) return 1;
    for(unsigned i=0;i<sizeof pins/sizeof pins[0];++i){pinMode(pins[i],OUTPUT);digitalWrite(pins[i],LOW);}
    atexit(cleanup);
    if(softPwmCreate(PWMA,0,100)) return 1;
    pwm_a=1;
    if(interrupted) return 130;
    puts("右前转  左轮前进40%  右轮停驱  200毫秒");
    digitalWrite(AIN1,HIGH);
    softPwmWrite(PWMA,40);
    wait_ms(200);
    t_stop(0);
    return interrupted?130:0;
}
