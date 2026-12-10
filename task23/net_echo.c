#define _POSIX_C_SOURCE 200809L

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum { WAIT_MS = 15000, UDP_MAX = 65507 };

static int set_nonblocking(int fd)
{
    int flags = fcntl(fd, F_GETFL);
    return flags < 0 ? -1 : fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static int would_block(void)
{
    return errno == EAGAIN || errno == EWOULDBLOCK;
}

static int wait_for(int fd, short events)
{
    struct pollfd entry = { .fd = fd, .events = events };
    int ready;
    do {
        ready = poll(&entry, 1, WAIT_MS);
    } while (ready < 0 && errno == EINTR);

    if (ready == 0)
        errno = ETIMEDOUT;
    return ready > 0 ? 0 : -1;
}

static int tcp_echo(int listener)
{
    int client;
    while ((client = accept(listener, NULL, NULL)) < 0) {
        if (!would_block() || wait_for(listener, POLLIN) < 0)
            return -1;
    }
    int result = set_nonblocking(client);
    char buffer[4096];

    while (result == 0) {
        ssize_t count = recv(client, buffer, sizeof buffer, 0);
        if (count == 0)
            break;
        if (count < 0) {
            result = -1;
            if (would_block()) {
                /* 无数据时交还执行权，由 poll 等待可读事件。 */
                puts("TCP 暂无数据，等待可读事件。");
                result = wait_for(client, POLLIN);
            }
            continue;
        }

        /* TCP 是字节流，一次 send 可能只写入一部分。 */
        for (ssize_t sent = 0; sent < count;) {
            ssize_t n = send(client, buffer + sent, (size_t)(count - sent), MSG_NOSIGNAL);
            if (n > 0) {
                sent += n;
                continue;
            }
            if (n < 0 && would_block() && wait_for(client, POLLOUT) == 0)
                continue;
            if (n == 0)
                errno = EPIPE;
            result = -1;
            break;
        }
    }
    int saved_errno = errno;
    close(client);
    errno = saved_errno;
    return result;
}

static int udp_echo(int fd)
{
    struct sockaddr_in peer;
    socklen_t peer_len;
    char buffer[UDP_MAX];
    ssize_t count;

    do {
        peer_len = sizeof peer;
        count = recvfrom(fd, buffer, sizeof buffer, 0, (struct sockaddr *)&peer, &peer_len);
        if (count < 0 && (!would_block() || wait_for(fd, POLLIN) < 0))
            return -1;
    } while (count < 0);

    /* UDP 按数据报发送，一次回显保留原来的数据报边界。 */
    ssize_t sent;
    do {
        sent = sendto(fd, buffer, (size_t)count, 0, (struct sockaddr *)&peer, peer_len);
        if (sent < 0 && (!would_block() || wait_for(fd, POLLOUT) < 0))
            return -1;
    } while (sent < 0);

    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 4 || (strcmp(argv[1], "tcp") != 0 && strcmp(argv[1], "udp") != 0)) {
        fprintf(stderr, "用法：%s tcp|udp 本机IPv4 端口（0 表示自动分配）\n", argv[0]);
        return 2;
    }
    int tcp = strcmp(argv[1], "tcp") == 0;
    char *end;
    long port = strtol(argv[3], &end, 10);
    struct sockaddr_in local = { .sin_family = AF_INET };
    if (end == argv[3] || *end || port < 0 || port > 65535 ||
        inet_pton(AF_INET, argv[2], &local.sin_addr) != 1) {
        fputs("IPv4 地址或端口无效。\n", stderr);
        return 2;
    }
    local.sin_port = htons((unsigned short)port);
    int fd = socket(AF_INET, tcp ? SOCK_STREAM : SOCK_DGRAM, 0);
    if (fd < 0) {
        perror("创建套接字失败");
        return 1;
    }

    socklen_t local_len = sizeof local;
    char address[INET_ADDRSTRLEN];
    int result = 1;
    if (set_nonblocking(fd) < 0 || bind(fd, (struct sockaddr *)&local, sizeof local) < 0 ||
        (tcp && listen(fd, 1) < 0) || getsockname(fd, (struct sockaddr *)&local, &local_len) < 0 ||
        !inet_ntop(AF_INET, &local.sin_addr, address, sizeof address)) {
        perror("启动回显服务失败");
    } else {
        setvbuf(stdout, NULL, _IOLBF, 0);
        printf("就绪 %s %s %u\n", argv[1], address, (unsigned)ntohs(local.sin_port));
        if ((tcp ? tcp_echo(fd) : udp_echo(fd)) == 0) {
            puts("回显完成。");
            result = 0;
        } else {
            perror("回显未完成");
        }
    }
    close(fd);
    return result;
}
