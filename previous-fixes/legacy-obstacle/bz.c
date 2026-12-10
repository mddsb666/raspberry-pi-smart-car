#include<stdio.h>
#include<stdlib.h>
#include<unistd.h>
#include<errno.h>
#include<string.h>
#include<netdb.h>
#include <sys/types.h>
#include<time.h>
#include<sys/socket.h>
#include<arpa/inet.h>
#include<wiringPi.h>
#include<softPwm.h>

#define PWMA 1
#define AIN2 2
#define AIN1 3
#define PWMB 4
#define BIN2 5
#define BIN1 6
#define LEFT 27
#define MIDDLE 24
#define RIGHT 26


void advance (unsigned int speed) {
	digitalWrite(AIN2, 0);
	digitalWrite(AIN1, 1);
	softPwmWrite(PWMA, speed);
	digitalWrite(BIN2, 0);
	digitalWrite(BIN1, 1);
	softPwmWrite(PWMB, speed);

}

void stop () {
	digitalWrite(AIN2, 0);
	digitalWrite(AIN1, 0);
	softPwmWrite(PWMA, 0);
	digitalWrite(BIN2, 0);
	digitalWrite(BIN1, 0);
	softPwmWrite(PWMB, 0);
}

void left_F(unsigned int speed, double number) {
	digitalWrite(AIN2, 1);
	digitalWrite(AIN1, 0);
	softPwmWrite(PWMA, speed * number);
	digitalWrite(BIN2, 0);
	digitalWrite(BIN1, 1);
	softPwmWrite(PWMB, speed);
}
void right_F(unsigned int speed, double number) {
	digitalWrite(AIN2, 0);
	digitalWrite(AIN1, 1);
	softPwmWrite(PWMA, speed);
	digitalWrite(BIN2, 1);
	digitalWrite(BIN1, 0);
	softPwmWrite(PWMB, speed * number);
}
void R_left(unsigned int speed, unsigned int time) {
	digitalWrite(AIN2, 1);
	digitalWrite(AIN1, 0);
	softPwmWrite(PWMA, speed / 2);
	digitalWrite(BIN2, 1);
	digitalWrite(BIN1, 0);
	softPwmWrite(PWMB, speed);
	delay(time);
}
void R_right(unsigned int speed, unsigned int time) {
	digitalWrite(AIN2, 1);
	digitalWrite(AIN1, 0);
	softPwmWrite(PWMA, speed);
	digitalWrite(BIN2, 1);
	digitalWrite(BIN1, 0);
	softPwmWrite(PWMB, speed / 2);
	delay(time);
}

int main () {
	wiringPiSetup();
	int LL, RL, ML;
	int high = 0, low = 1;
	pinMode(PWMA, OUTPUT);
	pinMode(AIN2, OUTPUT);
	pinMode(AIN1, OUTPUT);
	pinMode(PWMB, OUTPUT);
	pinMode(BIN2, OUTPUT);
	pinMode(BIN1, OUTPUT);

	softPwmCreate(PWMA, 0, 100);
	softPwmCreate(PWMB, 0, 100);
	while (1) {
		LL = digitalRead(LEFT);
		RL = digitalRead(RIGHT);
		ML = digitalRead(MIDDLE);
		advance(30);
		printf("advance\n");
		if (LL == low ) { //左侧障碍物
			right_F(30, 2000);
			printf("right_F_s\n");
		} else if (LL == high && RL == low) {//右侧障碍物
			left_F(30, 2000);
			printf("left_F_s\n");
		} else if (LL == low && RL == high) {
			R_left(30,2000);
		}
	}
}
