/* Prints sizes/offsets of the SDRplay API structs from the REAL installed headers,
 * to verify the ctypes binding in doa_app/sdrplay_api.py (see build.ps1). */
#include <stdio.h>
#include <stddef.h>
#include <windows.h>
#include "sdrplay_api.h"

#define S(t) printf("size %s %zu\n", #t, sizeof(t))
#define O(t, f) printf("off %s.%s %zu\n", #t, #f, offsetof(t, f))

int main(void)
{
    S(sdrplay_api_DeviceT); O(sdrplay_api_DeviceT, hwVer); O(sdrplay_api_DeviceT, tuner);
    O(sdrplay_api_DeviceT, rspDuoMode); O(sdrplay_api_DeviceT, valid);
    O(sdrplay_api_DeviceT, rspDuoSampleFreq); O(sdrplay_api_DeviceT, dev);
    S(sdrplay_api_DevParamsT); O(sdrplay_api_DevParamsT, fsFreq); O(sdrplay_api_DevParamsT, mode);
    O(sdrplay_api_DevParamsT, samplesPerPkt); O(sdrplay_api_DevParamsT, rspDuoParams);
    O(sdrplay_api_DevParamsT, rspDxParams);
    S(sdrplay_api_GainT); S(sdrplay_api_RfFreqT); S(sdrplay_api_DcOffsetTunerT);
    S(sdrplay_api_TunerParamsT); O(sdrplay_api_TunerParamsT, gain); O(sdrplay_api_TunerParamsT, rfFreq);
    O(sdrplay_api_TunerParamsT, dcOffsetTuner);
    S(sdrplay_api_AgcT); S(sdrplay_api_ControlParamsT); O(sdrplay_api_ControlParamsT, decimation);
    O(sdrplay_api_ControlParamsT, agc); O(sdrplay_api_ControlParamsT, adsbMode);
    S(sdrplay_api_Rsp2TunerParamsT); S(sdrplay_api_RspDuoTunerParamsT); S(sdrplay_api_RspDxTunerParamsT);
    S(sdrplay_api_RxChannelParamsT); O(sdrplay_api_RxChannelParamsT, ctrlParams);
    O(sdrplay_api_RxChannelParamsT, rsp1aTunerParams); O(sdrplay_api_RxChannelParamsT, rsp2TunerParams);
    O(sdrplay_api_RxChannelParamsT, rspDuoTunerParams); O(sdrplay_api_RxChannelParamsT, rspDxTunerParams);
    S(sdrplay_api_DeviceParamsT); S(sdrplay_api_StreamCbParamsT); S(sdrplay_api_EventParamsT);
    S(sdrplay_api_CallbackFnsT); S(sdrplay_api_ErrorInfoT);
    return 0;
}
