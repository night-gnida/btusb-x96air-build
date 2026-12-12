#include "bt_vendor_lib.h"

#include <android/log.h>
#include <errno.h>
#include <sys/ioctl.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#if __has_include(<sys/system_properties.h>)
#include <sys/system_properties.h>
#else
int __system_property_get(const char *name, char *value);
#endif

#define LOG_TAG "bt-vendor-hci"

#define AF_BLUETOOTH_LOCAL 31
#define PF_BLUETOOTH_LOCAL AF_BLUETOOTH_LOCAL
#define BTPROTO_HCI_LOCAL 1
#define HCI_CHANNEL_USER_LOCAL 1
#define HCI_DEV_NONE_LOCAL 0xffff
#define HCIDEVDOWN_LOCAL 0x400448ca

struct sockaddr_hci_local {
    sa_family_t hci_family;
    unsigned short hci_dev;
    unsigned short hci_channel;
};

#define H4_CMD 1
#define H4_ACL 2
#define H4_SCO 3
#define H4_EVT 4

#define HCI_CMD_HDR 3
#define HCI_ACL_HDR 4
#define HCI_SCO_HDR 3

#define RX_BUF 4096

static const bt_vendor_callbacks_t *g_cb = NULL;
static int g_sp[2] = {-1, -1};
static int g_hci_fd = -1;
static pthread_t g_thread;
static volatile int g_stop = 1;
static volatile int g_thread_running = 0;

static int get_hci_index(void) {
    char buf[16] = {0};
    int idx = 0;
    int r = __system_property_get("persist.sys.btusb.hci", buf);
    if (r > 0) {
        int v = atoi(buf);
        if (v >= 0) idx = v;
    }
    __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "hci index=%d prop=%d", idx, r);
    return idx;
}

static int hci_open_dev(int dev) {
    int fd = socket(PF_BLUETOOTH_LOCAL, SOCK_RAW, BTPROTO_HCI_LOCAL);
    if (fd < 0) return -1;
    struct sockaddr_hci_local addr;
    memset(&addr, 0, sizeof(addr));
    addr.hci_family = AF_BLUETOOTH_LOCAL;
    addr.hci_dev = (unsigned short)dev;
    addr.hci_channel = HCI_CHANNEL_USER_LOCAL;
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        if (errno != EBUSY) {
            __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, "bind hci%d failed errno=%d", dev, errno);
            close(fd);
            return -1;
        }
        ioctl(fd, HCIDEVDOWN_LOCAL, dev);
        if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
            __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, "bind hci%d after down failed errno=%d", dev, errno);
            close(fd);
            return -1;
        }
    }
    return fd;
}

static int hci_classify(const uint8_t *b, size_t n) {
    if (n >= HCI_ACL_HDR) {
        size_t dlen = (size_t)b[2] | ((size_t)b[3] << 8);
        if (HCI_ACL_HDR + dlen == n) return H4_ACL;
    }
    if (n >= HCI_CMD_HDR) {
        size_t plen = (size_t)b[HCI_CMD_HDR - 1];
        if (HCI_CMD_HDR + plen == n) return H4_CMD;
    }
    if (n >= HCI_SCO_HDR) {
        size_t plen = (size_t)b[HCI_SCO_HDR - 1];
        if (HCI_SCO_HDR + plen == n) return H4_SCO;
    }
    if (n >= 2) {
        size_t plen = (size_t)b[1];
        if (2 + plen == n) return H4_EVT;
    }
    return 0;
}

static ssize_t drain_hci(void) {
    uint8_t buf[RX_BUF];
    ssize_t n = recv(g_hci_fd, buf, RX_BUF, MSG_DONTWAIT);
    if (n <= 0) {
        if (n == 0) {
            struct timespec ts;
            ts.tv_sec = 0;
            ts.tv_nsec = 500000000L;
            nanosleep(&ts, NULL);
        }
        return n;
    }
    __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "rx n=%d %02x %02x %02x %02x %02x", (int)n,
                        buf[0], n > 1 ? buf[1] : 0, n > 2 ? buf[2] : 0, n > 3 ? buf[3] : 0, n > 4 ? buf[4] : 0);
    int t = hci_classify(buf, (size_t)n);
    size_t head = 0;
    size_t total = (size_t)n;
    if (buf[0] >= H4_ACL && buf[0] <= H4_EVT) {
        head = 0;
    } else {
        if (t == 0) return n;
        head = 1;
        total = (size_t)n + 1;
    }
    uint8_t out[RX_BUF + 1];
    if (head) out[0] = (uint8_t)t;
    memcpy(out + head, buf, (size_t)n);
    size_t off = 0;
    while (off < total && !g_stop) {
        ssize_t w = send(g_sp[1], out + off, total - off, MSG_NOSIGNAL);
        if (w > 0) {
            off += (size_t)w;
        } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
            break;
        } else {
            struct pollfd p;
            p.fd = g_sp[1];
            p.events = POLLOUT;
            poll(&p, 1, 250);
        }
    }
    return n;
}

static int stream_feed(uint8_t *buf, size_t len) {
    static uint8_t rd[RX_BUF];
    static size_t rd_len = 0;
    if (len == 0) return 0;
    if (rd_len + len > RX_BUF) return -1;
    memcpy(rd + rd_len, buf, len);
    rd_len += len;
    size_t done = 0;
    while (done < rd_len) {
        if (rd[done] != H4_CMD && rd[done] != H4_ACL && rd[done] != H4_SCO && rd[done] != H4_EVT) return -1;
        size_t hdr = 0;
        size_t plen = 0;
        uint8_t t = rd[done];
        if (t == H4_CMD) hdr = HCI_CMD_HDR + 1;
        else if (t == H4_ACL) hdr = HCI_ACL_HDR + 1;
        else hdr = HCI_SCO_HDR + 1;
        if (rd_len - done < hdr) break;
        if (t == H4_CMD) plen = rd[done + 3];
        else if (t == H4_ACL) plen = (size_t)rd[done + 3] | ((size_t)rd[done + 4] << 8);
        else plen = rd[done + 3];
        size_t total = hdr + plen;
        if (rd_len - done < total) break;
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "tx type=%d len=%d %02x %02x %02x",
                            (int)t, (int)total, rd[done + 1], rd[done + 2], rd[done + 3]);
        size_t off = 0;
        while (off < total && !g_stop) {
            ssize_t w = send(g_hci_fd, rd + done + off, total - off, MSG_NOSIGNAL);
            if (w > 0) {
                off += (size_t)w;
            } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
                __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, "send failed errno=%d", errno);
                break;
            } else {
                struct pollfd p;
                p.fd = g_hci_fd;
                p.events = POLLOUT;
                poll(&p, 1, 250);
            }
        }
        done += total;
    }
    if (done > 0) {
        rd_len -= done;
        memmove(rd, rd + done, rd_len);
    }
    return 0;
}

static void *proxy_loop(void *arg) {
    (void)arg;
    while (!g_stop) {
        struct pollfd p[2];
        p[0].fd = g_hci_fd;
        p[0].events = POLLIN;
        p[0].revents = 0;
        p[1].fd = g_sp[1];
        p[1].events = POLLIN;
        p[1].revents = 0;
        int r = poll(p, 2, 500);
        if (r < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (p[0].revents & POLLIN) drain_hci();
        if (p[1].revents & POLLIN) {
            uint8_t buf[RX_BUF];
            ssize_t n = recv(g_sp[1], buf, RX_BUF, MSG_DONTWAIT);
            if (n > 0) {
                __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "stack->lib n=%d %02x %02x %02x", (int)n,
                                    buf[0], n > 1 ? buf[1] : 0, n > 2 ? buf[2] : 0);
                if (stream_feed(buf, (size_t)n) != 0) break;
            } else if (n == 0) {
                break;
            }
        }
        if ((p[0].revents | p[1].revents) & (POLLERR | POLLHUP)) break;
    }
    return NULL;
}

static int userial_open(int *fd_list) {
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, g_sp) != 0) return -1;
    g_hci_fd = hci_open_dev(get_hci_index());
    if (g_hci_fd < 0) {
        close(g_sp[0]);
        close(g_sp[1]);
        g_sp[0] = -1;
        g_sp[1] = -1;
        return -1;
    }
    g_stop = 0;
    if (pthread_create(&g_thread, NULL, proxy_loop, NULL) != 0) {
        close(g_sp[0]);
        close(g_sp[1]);
        close(g_hci_fd);
        g_sp[0] = -1;
        g_sp[1] = -1;
        g_hci_fd = -1;
        return -1;
    }
    g_thread_running = 1;
    fd_list[0] = g_sp[0];
    __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "userial open hci=%d fd=%d", get_hci_index(), g_sp[0]);
    return 1;
}

static void userial_close(void) {
    g_stop = 1;
    if (g_sp[0] >= 0) {
        close(g_sp[0]);
        g_sp[0] = -1;
    }
    if (g_thread_running) {
        pthread_join(g_thread, NULL);
        g_thread_running = 0;
    }
    if (g_hci_fd >= 0) {
        close(g_hci_fd);
        g_hci_fd = -1;
    }
    if (g_sp[1] >= 0) {
        close(g_sp[1]);
        g_sp[1] = -1;
    }
}

static int init(const bt_vendor_callbacks_t *p_cb, unsigned char *local_bdaddr) {
    (void)local_bdaddr;
    g_cb = p_cb;
    __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "init callbacks=%p", (void *)p_cb);
    return 0;
}

static int op(bt_vendor_opcode_t opcode, void *param) {
    switch (opcode) {
    case BT_VND_OP_POWER_CTRL:
        return 0;
    case BT_VND_OP_FW_CFG:
        if (g_cb != NULL && g_cb->fwcfg_cb != NULL) g_cb->fwcfg_cb(BT_VND_OP_RESULT_SUCCESS);
        return 0;
    case BT_VND_OP_SCO_CFG:
        return 0;
    case BT_VND_OP_USERIAL_OPEN:
        return userial_open((int *)param);
    case BT_VND_OP_USERIAL_CLOSE:
        userial_close();
        return 0;
    case BT_VND_OP_GET_LPM_IDLE_TIMEOUT:
        if (param != NULL) *(uint32_t *)param = 3000;
        return 0;
    case BT_VND_OP_LPM_SET_MODE:
        return 0;
    case BT_VND_OP_LPM_WAKE_SET_STATE:
        return 0;
    case BT_VND_OP_SET_AUDIO_STATE:
        return 0;
    case BT_VND_OP_EPILOG:
        if (g_cb != NULL && g_cb->epilog_cb != NULL) g_cb->epilog_cb(BT_VND_OP_RESULT_SUCCESS);
        return 0;
    case BT_VND_OP_A2DP_OFFLOAD_START:
        return 0;
    case BT_VND_OP_A2DP_OFFLOAD_STOP:
        return 0;
    default:
        __android_log_print(ANDROID_LOG_WARN, LOG_TAG, "unknown opcode=%d", opcode);
        return -1;
    }
}

static void cleanup(void) {
    userial_close();
    g_cb = NULL;
}

const bt_vendor_interface_t BLUETOOTH_VENDOR_LIB_INTERFACE __attribute__((visibility("default"))) = {
    sizeof(bt_vendor_interface_t),
    init,
    op,
    cleanup,
};