#include <stdio.h>
#include <wiringPi.h>
/* 资料任务14定义：左循迹 WiringPi23=BCM13；右循迹 WiringPi25=BCM26。 */
#define LEFT_PIN 23
#define RIGHT_PIN 25
int main(void) {
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr);return 1; }
    pinMode(LEFT_PIN,INPUT);pinMode(RIGHT_PIN,INPUT);
    int left_high=0,right_high=0,changes=0,previous_left=-1,previous_right=-1;
    for (int i=0;i<30;++i) {
        int left=digitalRead(LEFT_PIN),right=digitalRead(RIGHT_PIN);
        left_high+=left;right_high+=right;
        if (i>0 && (left!=previous_left || right!=previous_right)) ++changes;
        previous_left=left;previous_right=right;delay(100);
    }
    printf("{\"样本数\":30,\"左高电平次数\":%d,\"右高电平次数\":%d,\"读数变化次数\":%d,\"最终左电平\":%d,\"最终右电平\":%d}\n",
           left_high,right_high,changes,previous_left,previous_right);
    return 0;
}
