#include <stdio.h>
#include <wiringPi.h>
/* 仅将课程使用的六个电机控制引脚拉低，不依赖舵机程序。 */
int main(void) {
    if (wiringPiSetup()<0) { fprintf(stderr,"GPIO 初始化失败。\n"); return 1; }
    int pins[]={1,2,3,4,5,6};
    for (unsigned i=0; i<sizeof pins/sizeof pins[0]; ++i) {
        pinMode(pins[i],OUTPUT); digitalWrite(pins[i],LOW);
    }
    puts("电机控制引脚已关闭。"); return 0;
}
