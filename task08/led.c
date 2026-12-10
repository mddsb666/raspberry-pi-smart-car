#include <stdio.h>
#include <string.h>
#include <signal.h>
#include <wiringPi.h>
/* WiringPi 21、22 对应 BCM 5、6，物理引脚 29、31。 */
#define GREEN_LED 21
#define RED_LED 22
static volatile sig_atomic_t interrupted = 0;
static void stop_signal(int number) { (void)number; interrupted = 1; }
static void led_set(int green, int red) {
    digitalWrite(GREEN_LED, green); digitalWrite(RED_LED, red);
}
void led_init(void) {
    pinMode(GREEN_LED, OUTPUT); pinMode(RED_LED, OUTPUT); led_set(LOW, LOW);
}
void led_on(void) { led_set(HIGH, HIGH); }
void led_off(void) { led_set(LOW, LOW); }
static void wait_ms(unsigned duration) {
    for (unsigned elapsed=0; elapsed<duration && !interrupted; elapsed+=50) delay(50);
}
int main(int argc, char **argv) {
    const char *mode=argc>1?argv[1]:"test";
    if (argc>2 || (strcmp(mode,"test") && strcmp(mode,"green") && strcmp(mode,"red") && strcmp(mode,"on") && strcmp(mode,"off"))) {
        fprintf(stderr,"用法：%s [test|green|red|on|off]\n",argv[0]); return 1;
    }
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr); return 1; }
    led_init(); signal(SIGINT,stop_signal); signal(SIGTERM,stop_signal);
    if (!strcmp(mode,"green")) { led_set(HIGH,LOW); return 0; }
    if (!strcmp(mode,"red")) { led_set(LOW,HIGH); return 0; }
    if (!strcmp(mode,"on")) { led_on(); return 0; }
    if (!strcmp(mode,"off")) { led_off(); return 0; }
    puts("绿灯单独点亮，持续2秒。"); fflush(stdout); led_set(HIGH,LOW); wait_ms(2000);
    if (!interrupted) { puts("红灯单独点亮，持续2秒。"); fflush(stdout); led_set(LOW,HIGH); wait_ms(2000); }
    if (!interrupted) { puts("红绿灯同时点亮，持续1秒。"); fflush(stdout); led_on(); wait_ms(1000); }
    led_off(); wait_ms(1000);
    for (int i=0;i<3 && !interrupted;++i) {
        led_set(HIGH,LOW); wait_ms(500);
        if (!interrupted) { led_set(LOW,HIGH); wait_ms(500); }
    }
    led_off(); puts("测试结束，两灯已关闭。"); return interrupted?130:0;
}
