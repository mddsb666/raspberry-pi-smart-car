#include <signal.h>
#include <sys/select.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <errno.h>
#include <string.h>
#include <netdb.h>
#include <sys/types.h>
#include <time.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <wiringPi.h>
#include <softPwm.h>
#define BUFSIZE 512
int PWMA = 1;
int AIN2 = 2;
int AIN1 = 3;
int PWMB = 4;
int BIN2 = 5;
int BIN1 = 6;
void  t_up(unsigned int speed,unsigned int t_time)
{
        digitalWrite(AIN2,0);
        digitalWrite(AIN1,1);
        softPwmWrite(PWMA,speed);
        digitalWrite(BIN2,0);
        digitalWrite(BIN1,1);
        softPwmWrite(PWMB,speed);
        delay(t_time);
}
void t_stop(unsigned int t_time)
{
        digitalWrite(AIN2,0);
        digitalWrite(AIN1,0);
        softPwmWrite(PWMA,0);       
        digitalWrite(BIN2,0);
        digitalWrite(BIN1,0);
        softPwmWrite(PWMB,0);
        delay(t_time);
}
void t_down(unsigned int speed,unsigned int t_time)
{
        digitalWrite(AIN2,1);
        digitalWrite(AIN1,0);
        softPwmWrite(PWMA,speed);        
        digitalWrite(BIN2,1);
        digitalWrite(BIN1,0);
        softPwmWrite(PWMB,speed);
        delay(t_time);
}
void t_left(unsigned int speed,unsigned int t_time)
{
        digitalWrite(AIN2,1);
        digitalWrite(AIN1,0);
        softPwmWrite(PWMA,speed);      
        digitalWrite(BIN2,0);
        digitalWrite(BIN1,1);
        softPwmWrite(PWMB,speed);
        delay(t_time);
}
void t_right(unsigned int speed,unsigned int t_time)
{
        digitalWrite(AIN2,0);
        digitalWrite(AIN1,1);
        softPwmWrite(PWMA,speed);
        digitalWrite(BIN2,1);
        digitalWrite(BIN1,0);
        softPwmWrite(PWMB,speed);
        delay(t_time);
}

static volatile sig_atomic_t requested_stop = 0;
static void on_signal(int sig) { (void)sig; requested_stop = 1; }
static double monotonic_seconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1000000000.0;
}
static void command(unsigned char action) {
    switch (action) {
        case 1: t_up(50, 0); break;
        case 2: t_down(50, 0); break;
        case 3: t_left(50, 0); break;
        case 4: t_right(50, 0); break;
        default: t_stop(0); break;
    }
}
int main(int argc, char **argv) {
    char *end = NULL;
    if (argc != 2) { fprintf(stderr, "用法：%s 端口号\n", argv[0]); return 1; }
    long port = strtol(argv[1], &end, 10);
    if (!*argv[1] || *end || port < 1 || port > 65535) {
        fprintf(stderr, "端口号必须是 1～65535。\n"); return 1;
    }
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    if (listener < 0) { perror("创建监听套接字失败"); return 1; }
    int reuse = 1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);
    struct sockaddr_in addr = {0};
    addr.sin_family = AF_INET; addr.sin_addr.s_addr = htonl(INADDR_ANY);
    addr.sin_port = htons((unsigned short)port);
    if (listener >= FD_SETSIZE || bind(listener, (struct sockaddr *)&addr, sizeof addr) || listen(listener, 4)) {
        perror("启动监听失败"); close(listener); return 1;
    }
    if (wiringPiSetup() < 0) { close(listener); return 1; }
    int pins[] = {1,2,3,4,5,6};
    for (unsigned i=0; i<sizeof pins/sizeof pins[0]; ++i) { pinMode(pins[i], OUTPUT); digitalWrite(pins[i], LOW); }
    if (softPwmCreate(PWMA,0,100) || softPwmCreate(PWMB,0,100)) {
        t_stop(0); close(listener); return 1;
    }
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    int client = -1;
    unsigned char frame[6]; size_t used = 0;
    double last_command = monotonic_seconds();
    printf("遥控服务已启动，端口 %ld；每 200 毫秒发送控制指令，700 毫秒无有效指令自动停车。\n", port);
    fflush(stdout);
    while (!requested_stop) {
        fd_set readfds; FD_ZERO(&readfds); FD_SET(listener,&readfds);
        int maxfd = listener;
        if (client >= 0) { FD_SET(client,&readfds); if (client>maxfd) maxfd=client; }
        struct timeval timeout = {0,100000};
        int ready = select(maxfd+1,&readfds,NULL,NULL,&timeout);
        if (monotonic_seconds()-last_command > 0.7) t_stop(0);
        if (ready < 0) { if (errno==EINTR) continue; perror("等待指令失败"); break; }
        if (!ready) continue;
        if (FD_ISSET(listener,&readfds)) {
            int incoming = accept(listener,NULL,NULL);
            if (incoming >= 0) {
                if (client >= 0 || incoming >= FD_SETSIZE) close(incoming);
                else { client=incoming; used=0; t_stop(0); last_command=monotonic_seconds(); }
            }
        }
        if (client >= 0 && FD_ISSET(client,&readfds)) {
            unsigned char buffer[512];
            ssize_t size = read(client,buffer,sizeof buffer);
            if (size <= 0) {
                t_stop(0); close(client); client=-1; used=0; continue;
            }
            for (ssize_t i=0; i<size; ++i) {
                frame[used++]=buffer[i];
                if (frame[0]=='O' && used==2 && frame[1]!='N') { t_stop(0); used=0; continue; }
                size_t needed = frame[0]=='O' ? 3 : 6;
                if (used < needed) continue;
                unsigned char action = 0;
                int valid = 0;
                if (needed==3 && frame[1]=='N' && frame[2]>='A' && frame[2]<='E') {
                    action = frame[2]=='E' ? 0 : frame[2]-'A'+1; valid=1;
                } else if (needed==6 && frame[2]==0 && frame[3]<=4) {
                    action=frame[3]; valid=1;
                }
                if (valid) { command(action); last_command=monotonic_seconds(); }
                else t_stop(0);
                used=0;
            }
        }
    }
    t_stop(0);
    if (client>=0) close(client);
    close(listener);
    return 0;
}
