#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <wiringPi.h>
/* 按键：WiringPi 24 = BCM19；LED：WiringPi 21、22 = BCM5、6。 */
#define BUTTON_PIN 24
#define GREEN_PIN 21
#define RED_PIN 22
static volatile sig_atomic_t interrupted=0;
static void stop_signal(int number) { (void)number; interrupted=1; }
static void show_state(int red) {
    digitalWrite(GREEN_PIN,red?LOW:HIGH);
    digitalWrite(RED_PIN,red?HIGH:LOW);
}
int main(int argc,char **argv) {
    unsigned seconds=60;
    if (argc>2) { fprintf(stderr,"用法：%s [测试秒数1～120]\n",argv[0]); return 1; }
    if (argc==2) {
        char *end;long n=strtol(argv[1],&end,10);
        if (!*argv[1] || *end || n<1 || n>120) return 1;
        seconds=(unsigned)n;
    }
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr); return 1; }
    pinMode(BUTTON_PIN,INPUT);
    pinMode(GREEN_PIN,OUTPUT);pinMode(RED_PIN,OUTPUT);
    signal(SIGINT,stop_signal);signal(SIGTERM,stop_signal);
    int red=0,count=0;
    int stable=digitalRead(BUTTON_PIN),candidate=stable;
    unsigned changed=millis(),start=changed;
    int released=(stable==LOW);
    show_state(red);
    puts("按键测试已启动，绿灯亮。请按下并松开按键3次，每次间隔约1秒。");
    printf("初始输入：%d；按下按键应为高电平。\n",stable);fflush(stdout);
    while (!interrupted && (unsigned)(millis()-start)<seconds*1000 && count<3) {
        unsigned now=millis();int raw=digitalRead(BUTTON_PIN);
        if (raw!=candidate) { candidate=raw;changed=now; }
        if (candidate!=stable && (unsigned)(now-changed)>=20) {
            stable=candidate;
            if (stable==LOW) released=1;
            else if (released) {
                released=0;red=!red;++count;show_state(red);
                printf("第%d次有效按键：切换为%s灯。\n",count,red?"红":"绿");fflush(stdout);
            }
        }
        delay(5);
    }
    digitalWrite(GREEN_PIN,LOW);digitalWrite(RED_PIN,LOW);
    printf("测试结束，共检测到%d次有效按键，两灯已关闭。\n",count);
    return interrupted?130:(count>=3?0:2);
}
