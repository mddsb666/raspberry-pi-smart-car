#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wiringPi.h>
#define Trig 28
#define Echo 29
#define MAX_SAMPLES 50
static volatile sig_atomic_t interrupted=0;
static void stop_signal(int number) { (void)number; interrupted=1; }
/* 无回波或回波持续过久均返回错误，避免无限等待。 */
static int wait_level(int level, unsigned limit) {
    unsigned start=micros();
    while (digitalRead(Echo)!=level) {
        if ((unsigned)(micros()-start)>=limit) return -1;
    }
    return 0;
}
/* 返回 0 表示测距成功，-1 表示无回波，-2 表示回波持续过久。 */
static int measure_once(double *distance_cm) {
    digitalWrite(Trig,LOW); delayMicroseconds(2);
    digitalWrite(Trig,HIGH); delayMicroseconds(10); digitalWrite(Trig,LOW);
    if (wait_level(HIGH,30000)) return -1;
    unsigned start=micros();
    if (wait_level(LOW,30000)) return -2;
    *distance_cm=(unsigned)(micros()-start)*0.017;
    return 0;
}
static int cmp_double(const void *a, const void *b) {
    double da=*(const double *)a, db=*(const double *)b;
    return (da>db)-(da<db);
}
static double median_of(double *values, int count) {
    qsort(values,(size_t)count,sizeof(double),cmp_double);
    if (count%2) return values[count/2];
    return 0.5*(values[count/2-1]+values[count/2]);
}
static int parse_int(const char *text, int low, int high, int *result) {
    char *end; long v=strtol(text,&end,10);
    if (!*text || *end || v<low || v>high) return -1;
    *result=(int)v; return 0;
}
static int parse_double(const char *text, double low, double high, double *result) {
    char *end; double v=strtod(text,&end);
    if (!*text || *end || v<low || v>high) return -1;
    *result=v; return 0;
}
static int run_raw(void) {
    while (!interrupted) {
        double d=0.0;
        int rc=measure_once(&d);
        if (rc==-1) puts("测距超时：没有收到回波。");
        else if (rc==-2) puts("测距超时：回波持续过久。");
        else printf("距离：%.2f 厘米\n",d);
        fflush(stdout);
        delay(100);
    }
    return interrupted?130:0;
}
static int run_filter(int group_size) {
    double buf[MAX_SAMPLES];
    while (!interrupted) {
        int valid=0, timeouts=0;
        for (int i=0; i<group_size && !interrupted; ++i) {
            double d=0.0;
            if (measure_once(&d)==0) buf[valid++]=d;
            else ++timeouts;
            delay(60);
        }
        if (interrupted) break;
        if (valid==0) {
            printf("中值滤波（%d次）：全部超时，建议停车。\n",group_size);
        } else {
            double med=median_of(buf,valid);
            printf("中值距离：%.2f 厘米（有效 %d/%d，最小 %.2f，最大 %.2f，超时 %d）\n",
                   med,valid,group_size,buf[0],buf[valid-1],timeouts);
        }
        fflush(stdout);
    }
    return interrupted?130:0;
}
static int run_calibrate(double target_cm, int samples) {
    double buf[MAX_SAMPLES];
    int valid=0, no_echo=0, long_echo=0;
    double sum=0.0;
    printf("开始固定距离校准：标称 %.2f 厘米，采样 %d 次...\n",target_cm,samples);
    fflush(stdout);
    for (int i=0; i<samples && !interrupted; ++i) {
        double d=0.0;
        int rc=measure_once(&d);
        if (rc==0) {
            buf[valid++]=d; sum+=d;
            printf("  [%02d/%02d] %.2f 厘米（偏差 %+.2f 厘米）\n",i+1,samples,d,d-target_cm);
        } else if (rc==-1) {
            ++no_echo; printf("  [%02d/%02d] 超时（无回波）\n",i+1,samples);
        } else {
            ++long_echo; printf("  [%02d/%02d] 超时（回波过久）\n",i+1,samples);
        }
        fflush(stdout);
        delay(100);
    }
    puts("--- 校准汇总 ---");
    printf("标称距离：%.2f 厘米 | 有效：%d/%d | 无回波：%d | 回波过久：%d\n",
           target_cm,valid,samples,no_echo,long_echo);
    if (valid>0) {
        double med=median_of(buf,valid);
        double mean=sum/valid;
        printf("中位数：%.2f 厘米（偏差 %+.2f 厘米）\n",med,med-target_cm);
        printf("平均值：%.2f 厘米（偏差 %+.2f 厘米）\n",mean,mean-target_cm);
        printf("范围：%.2f ～ %.2f 厘米（极差 %.2f 厘米）\n",buf[0],buf[valid-1],buf[valid-1]-buf[0]);
    } else {
        puts("有效读数为 0，请检查探头朝向与接线。");
    }
    return interrupted?130:0;
}
static int run_threshold(double threshold_cm, int group_size) {
    printf("开始阈值观察：阈值 %.1f 厘米，每组 %d 次读数。\n",threshold_cm,group_size);
    fflush(stdout);
    while (!interrupted) {
        int below=0, clear=0, timeouts=0;
        double buf[MAX_SAMPLES];
        int valid=0;
        for (int i=0; i<group_size && !interrupted; ++i) {
            double d=0.0;
            if (measure_once(&d)==0) {
                buf[valid++]=d;
                if (d<threshold_cm) ++below;
                else ++clear;
            } else {
                ++timeouts;
            }
            delay(60);
        }
        if (interrupted) break;
        const char *decision="应停车（读数跨阈值或超时）";
        if (timeouts==0 && below==group_size) decision="前方有障碍（应停车/避障）";
        else if (timeouts==0 && clear==group_size) decision="前方畅通";
        if (valid>0) {
            double med=median_of(buf,valid);
            printf("中值 %.2f 厘米 | <阈值 %d，>=阈值 %d，超时 %d -> %s\n",
                   med,below,clear,timeouts,decision);
        } else {
            printf("全部超时（%d 次） -> %s\n",timeouts,decision);
        }
        fflush(stdout);
    }
    return interrupted?130:0;
}
int main(int argc, char **argv) {
    const char *mode=argc>1?argv[1]:"raw";
    int group_size=5, samples=15;
    double target_cm=20.0, threshold_cm=30.0;
    if (!strcmp(mode,"raw")) {
        if (argc>2) goto usage;
    } else if (!strcmp(mode,"filter")) {
        if (argc>3 || (argc==3 && parse_int(argv[2],3,15,&group_size))) goto usage;
    } else if (!strcmp(mode,"calibrate")) {
        if (argc<3 || argc>4 || parse_double(argv[2],2.0,400.0,&target_cm) ||
            (argc==4 && parse_int(argv[3],5,MAX_SAMPLES,&samples))) goto usage;
    } else if (!strcmp(mode,"threshold")) {
        if (argc>4 || (argc>=3 && parse_double(argv[2],5.0,300.0,&threshold_cm)) ||
            (argc==4 && parse_int(argv[3],3,15,&group_size))) goto usage;
    } else {
        goto usage;
    }
    signal(SIGINT,stop_signal); signal(SIGTERM,stop_signal);
    if (wiringPiSetup()<0) { fputs("GPIO 初始化失败。\n",stderr); return 1; }
    pinMode(Echo,INPUT); pinMode(Trig,OUTPUT); digitalWrite(Trig,LOW);
    delay(50);
    if (!strcmp(mode,"raw")) return run_raw();
    if (!strcmp(mode,"filter")) return run_filter(group_size);
    if (!strcmp(mode,"calibrate")) return run_calibrate(target_cm,samples);
    return run_threshold(threshold_cm,group_size);
usage:
    fprintf(stderr,
        "用法：\n"
        "  %s [raw]                          连续原始测距\n"
        "  %s filter [每组次数3～15]          中值滤波测距（默认5）\n"
        "  %s calibrate <标称厘米> [样本数5～50]  固定距离校准统计（默认15次）\n"
        "  %s threshold [阈值厘米] [每组次数] 阈值静止判定（默认30厘米、5次）\n",
        argv[0],argv[0],argv[0],argv[0]);
    return 1;
}
