#include <stdio.h>
#include <wiringPi.h>
#define Trig 28
#define Echo 29
/* 无回波或回波持续过久均返回错误，避免无限等待。 */
static int wait_level(int level, unsigned limit) {
    unsigned start=micros();
    while (digitalRead(Echo)!=level) {
        if ((unsigned)(micros()-start)>=limit) return -1;
    }
    return 0;
}
int main(void) {
    if (wiringPiSetup()<0) return 1;
    pinMode(Echo,INPUT); pinMode(Trig,OUTPUT); digitalWrite(Trig,LOW);
    for (;;) {
        digitalWrite(Trig,LOW); delayMicroseconds(2);
        digitalWrite(Trig,HIGH); delayMicroseconds(10); digitalWrite(Trig,LOW);
        if (wait_level(HIGH,30000)) { puts("测距超时：没有收到回波。"); delay(100); continue; }
        unsigned start=micros();
        if (wait_level(LOW,30000)) { puts("测距超时：回波持续过久。"); delay(100); continue; }
        printf("距离：%.2f 厘米\n", (unsigned)(micros()-start)*0.017);
        delay(100);
    }
}
