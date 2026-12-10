#include <stdio.h>
#include <string.h>
#include <signal.h>
#include <wiringPi.h>
#include <softTone.h>
/* WiringPi 0 对应 BCM GPIO17、物理引脚11。 */
#define BUZZER_PIN 0
static volatile sig_atomic_t interrupted=0;
static void stop_signal(int number) { (void)number; interrupted=1; }
static void wait_ms(unsigned duration) {
    for (unsigned elapsed=0; elapsed<duration && !interrupted; elapsed+=10) delay(10);
}
static void play_note(int frequency,unsigned duration) {
    if (interrupted) return;
    softToneWrite(BUZZER_PIN,frequency); wait_ms(duration);
    softToneWrite(BUZZER_PIN,0); wait_ms(80);
}
int main(int argc,char **argv) {
    const char *mode=argc>1?argv[1]:"test";
    if (argc>2 || (strcmp(mode,"test") && strcmp(mode,"off"))) {
        fprintf(stderr,"用法：%s [test|off]\n",argv[0]); return 1;
    }
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr); return 1; }
    if (!strcmp(mode,"off")) {
        /* 回到实验前的输入模式，释放蜂鸣器控制引脚。 */
        pinMode(BUZZER_PIN,INPUT); puts("蜂鸣器引脚已释放。"); return 0;
    }
    signal(SIGINT,stop_signal); signal(SIGTERM,stop_signal);
    if (softToneCreate(BUZZER_PIN)!=0) {
        pinMode(BUZZER_PIN,INPUT); fputs("音调输出初始化失败。\n",stderr); return 1;
    }
    puts("开始：三声短提示音。"); fflush(stdout);
    for (int i=0;i<3 && !interrupted;++i) play_note(1000,180);
    wait_ms(400);
    puts("音阶：哆、来、咪、发、嗦、拉、西、哆。"); fflush(stdout);
    const int notes[]={262,294,330,349,392,440,494,523};
    for (unsigned i=0;i<sizeof notes/sizeof notes[0] && !interrupted;++i) play_note(notes[i],220);
    softToneWrite(BUZZER_PIN,0); softToneStop(BUZZER_PIN);
    pinMode(BUZZER_PIN,INPUT);
    puts("测试结束，音调输出已停止，蜂鸣器引脚已恢复输入模式。");
    return interrupted?130:0;
}
