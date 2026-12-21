#pragma once
#include <stdint.h>
inline void serializeFix(uint8_t *buf, uint8_t role, uint16_t id, uint32_t run, uint32_t boot, uint32_t seq) {
    buf[0]=1; buf[1]=role; buf[2]=id>>8; buf[3]=id;
    const uint32_t fields[]={run,boot,seq};
    for(int i=0;i<3;i++) for(int j=0;j<4;j++)
        buf[4+i*4+j]=(uint8_t)(fields[i]>>(24-j*8));
}
