/* Linux I2C bridge for the Bosch BME68x Sensor API (parallel mode). */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <sys/ioctl.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include "bme68x.h"

struct context { int fd; uint16_t addr; struct bme68x_dev dev; };
struct sample { uint32_t status, step, index; double temperature, pressure, humidity, resistance; };
static int8_t rd(uint8_t reg, uint8_t *buf, uint32_t n, void *ptr) {
    struct context *c = ptr;
    if (n > 65535) return -1;
    struct i2c_msg m[2] = {{.addr=c->addr,.len=1,.buf=&reg},
        {.addr=c->addr,.flags=I2C_M_RD,.len=(uint16_t)n,.buf=buf}};
    struct i2c_rdwr_ioctl_data x = {.msgs=m,.nmsgs=2};
    return ioctl(c->fd,I2C_RDWR,&x)==2 ? 0 : -1;
}
static int8_t wr(uint8_t reg, const uint8_t *buf, uint32_t n, void *ptr) {
    struct context *c=ptr; uint8_t bytes[256];
    if (n>255) return -1;
    bytes[0]=reg; memcpy(bytes+1,buf,n);
    struct i2c_msg m={.addr=c->addr,.len=(uint16_t)(n+1),.buf=bytes};
    struct i2c_rdwr_ioctl_data x={.msgs=&m,.nmsgs=1};
    return ioctl(c->fd,I2C_RDWR,&x)==1 ? 0 : -1;
}
static void delay_us(uint32_t us, void *ptr) {
    (void)ptr; struct timespec t={.tv_sec=us/1000000,.tv_nsec=(us%1000000)*1000L};
    while(nanosleep(&t,&t)<0 && errno==EINTR) {}
}
void *profile_open(const char *bus, int address, int *error) {
    struct context *c=calloc(1,sizeof(*c));
    if(!c) { *error=-100; return NULL; }
    c->fd=open(bus,O_RDWR); c->addr=(uint16_t)address;
    if(c->fd<0) { *error=-101; free(c); return NULL; }
    c->dev.intf=BME68X_I2C_INTF; c->dev.intf_ptr=c;
    c->dev.read=rd; c->dev.write=wr; c->dev.delay_us=delay_us; c->dev.amb_temp=25;
    int rc=bme68x_init(&c->dev); if(rc) goto fail;
    if(c->dev.variant_id!=BME68X_VARIANT_GAS_HIGH) { rc=-102; goto fail; }
    struct bme68x_conf cfg={.os_hum=BME68X_OS_1X,.os_temp=BME68X_OS_2X,
        .os_pres=BME68X_OS_16X,.filter=BME68X_FILTER_OFF,.odr=BME68X_ODR_NONE};
    rc=bme68x_set_conf(&cfg,&c->dev); if(rc) goto fail;
    /* Profile from Bosch's public parallel-mode example. */
    uint16_t temperatures[10]={320,100,100,100,200,200,200,320,320,320};
    uint16_t multipliers[10]={5,2,10,30,5,5,5,5,5,5};
    uint32_t tph_ms=bme68x_get_meas_dur(BME68X_PARALLEL_MODE,&cfg,&c->dev)/1000;
    if(tph_ms>=140) { rc=-103; goto fail; }
    struct bme68x_heatr_conf h={.enable=BME68X_ENABLE,.heatr_temp_prof=temperatures,
        .heatr_dur_prof=multipliers,.profile_len=10,.shared_heatr_dur=(uint16_t)(140-tph_ms)};
    rc=bme68x_set_heatr_conf(BME68X_PARALLEL_MODE,&h,&c->dev); if(rc) goto fail;
    rc=bme68x_set_op_mode(BME68X_PARALLEL_MODE,&c->dev); if(rc) goto fail;
    *error=0; return c;
fail:
    *error=rc; close(c->fd); free(c); return NULL;
}
int profile_poll(void *handle, struct sample *out) {
    struct context *c=handle; struct bme68x_data data[3]; uint8_t n=0;
    int rc=bme68x_get_data(BME68X_PARALLEL_MODE,data,&n,&c->dev);
    if(rc<0) return rc;
    for(uint8_t i=0;i<n;i++) {
        out[i]=(struct sample){data[i].status,data[i].gas_index,data[i].meas_index,
            data[i].temperature,data[i].pressure/100.0,data[i].humidity,data[i].gas_resistance};
    }
    return n;
}
void profile_close(void *handle) {
    if(!handle) return;
    struct context *c=handle;
    bme68x_set_op_mode(BME68X_SLEEP_MODE,&c->dev);
    close(c->fd); free(c);
}
