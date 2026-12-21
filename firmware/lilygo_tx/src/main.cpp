/*
 * LilyGO DoA test transmitter
 * ===========================
 * Transmits a KNOWN reference signal for the RSPduo two-antenna DoA receiver.
 *
 * Default (since 2026-11-24): LoRa packets (SF7, BW125, ~65 ms airtime) at 869.525 MHz,
 * one every 700 ms (~9 % duty cycle, inside the 10 % limit of the EU 869.40-869.65 MHz
 * sub-band). 869.525 MHz is 1.4 MHz away from the other LilyGOs in the lab on 868.1 MHz,
 * so they fall outside the RSPduo's receive band and cannot be mistaken for this one.
 * Frequency, mode, power and packet period are saved in flash (NVS) and survive a reset.
 *
 * CW beacon mode (command b): an unmodulated carrier keyed 100 ms ON / 900 ms OFF. Why CW?
 *   - all energy sits in one frequency bin -> maximum SNR after the FFT
 *   - a pure carrier has a well-defined phase, so the phase difference between the
 *     two antennas is measured directly, without demodulation
 *   - the receiver needs no knowledge of LoRa modulation
 * The ON/OFF keying lets the receiver measure the noise floor between bursts and
 * keeps the transmitter within the 10 % duty-cycle limit of the EU 869.40-869.65 MHz
 * sub-band. CHECK YOUR LOCAL REGULATIONS before transmitting; use the lowest power
 * that gives a good SNR (default 2 dBm is enough for a few metres indoors).
 *
 * Serial commands (115200 baud, newline optional):
 *   b        beacon mode: CW 100 ms on / 900 ms off   (default)
 *   c        continuous CW (shielded lab / short tests only - ignores duty cycle)
 *   l        LoRa packet mode: "DOA-TEST nnnn" every period (SF7, BW125)  (default)
 *   o        transmitter off
 *   + / -    output power +1 / -1 dBm
 *   f869.525 set frequency in MHz (also set the same value in the receiver GUI!)
 *   p700     LoRa packet period in ms (min 100; keep >= 650 ms at 869.525 for 10 % duty)
 *   s        print status
 *   r        reset saved settings to the defaults above
 */

#include <Arduino.h>
#include <SPI.h>
#include <RadioLib.h>
#include <Preferences.h>
#include "board_pins.h"
#include "localize.h"
static uint8_t roleV1=0;
static uint16_t idV1=0;
static uint32_t runV1=0, bootV1=0, seqV1=0;

#ifdef HAS_PMU
#include <Wire.h>
#include <XPowersLib.h>
#endif

// ----------------------------------------------------------------------------- settings
static const float    DEF_FREQ_MHZ  = 869.525f;
static const int8_t   DEF_POWER_DBM = 2;
static const uint32_t DEF_PERIOD_MS = 700;
static float    g_freqMHz   = DEF_FREQ_MHZ;   // must match "TX frequency" in the receiver
static int8_t   g_powerDbm  = DEF_POWER_DBM;  // SX1276 PA_BOOST: 2..17 dBm, SX1262: -9..22 dBm
static uint32_t g_periodMs  = DEF_PERIOD_MS;  // LoRa packet period
static const uint32_t BEACON_ON_MS  = 100;
static const uint32_t BEACON_OFF_MS = 900;

enum Mode { MODE_OFF, MODE_BEACON, MODE_CW, MODE_LORA, MODE_FSK };
static Mode g_mode = MODE_LORA;

// FSK packet mode (dfsys two-station AoA + TDoA): 50 kb/s, +-50 kHz deviation, 64 random
// bytes per packet (~11 ms, ~150 kHz wide). Random data gives a sharp, unambiguous
// cross-correlation peak between the two receiver stations -> precise TDoA.
static const float FSK_BR_KBPS = 50.0f, FSK_DEV_KHZ = 50.0f;
static const uint8_t FSK_LEN = 64;

static Preferences prefs;

static void loadSettings() {
  prefs.begin("doatx", true);
  g_freqMHz  = prefs.getFloat("freq", DEF_FREQ_MHZ);
  g_powerDbm = prefs.getChar("pwr", DEF_POWER_DBM);
  g_periodMs = prefs.getUInt("period", DEF_PERIOD_MS);
  uint8_t m  = prefs.getUChar("mode", MODE_LORA);
  prefs.end();
  if (!(g_freqMHz > 100 && g_freqMHz < 1100)) g_freqMHz = DEF_FREQ_MHZ;
  if (g_periodMs < 100) g_periodMs = DEF_PERIOD_MS;
  // continuous CW is never restored after a reset (lab-only mode)
  g_mode = (m == MODE_OFF || m == MODE_BEACON || m == MODE_LORA || m == MODE_FSK) ? (Mode)m : MODE_LORA;
}

static void saveSettings() {
  prefs.begin("doatx", false);
  prefs.putFloat("freq", g_freqMHz);
  prefs.putChar("pwr", g_powerDbm);
  prefs.putUInt("period", g_periodMs);
  prefs.putUChar("mode", (uint8_t)g_mode);
  prefs.end();
}

// ----------------------------------------------------------------------------- radio
#if defined(RADIO_SX1262)
SX1262 radio = new Module(LORA_CS, LORA_DIO1, LORA_RST, LORA_BUSY);
static const int8_t PWR_MIN = -9, PWR_MAX = 22;
#else
SX1276 radio = new Module(LORA_CS, LORA_DIO0, LORA_RST, LORA_DIO1);
static const int8_t PWR_MIN = 2, PWR_MAX = 17;
#endif

static bool g_carrierOn = false;
enum Modem { MODEM_NONE, MODEM_CW, MODEM_LORA, MODEM_FSK };
static Modem g_modem = MODEM_NONE;    // the radio needs a different configuration per signal type

static void led(bool on) {
#ifdef LED_PIN
  digitalWrite(LED_PIN, on ? HIGH : LOW);
#endif
}

static void fail(const char* what, int16_t state) {
  Serial.printf("ERROR: %s failed, RadioLib code %d\n", what, state);
  if (state == RADIOLIB_ERR_CHIP_NOT_FOUND)
    Serial.println("  -> radio not found: wrong board env / pins, or radio not powered (T-Beam PMU)");
}

#ifdef HAS_PMU
// The T-Beam powers the LoRa radio from a PMU rail (AXP192: LDO2, AXP2101: ALDO2).
static void pmuPowerRadio() {
  Wire.begin(PMU_SDA, PMU_SCL);
  static XPowersAXP2101 axp2101;
  if (axp2101.begin(Wire, AXP2101_SLAVE_ADDRESS, PMU_SDA, PMU_SCL)) {
    axp2101.setALDO2Voltage(3300);
    axp2101.enableALDO2();
    Serial.println("PMU AXP2101: radio rail ALDO2 enabled");
    return;
  }
  static XPowersAXP192 axp192;
  if (axp192.begin(Wire, AXP192_SLAVE_ADDRESS, PMU_SDA, PMU_SCL)) {
    axp192.setLDO2Voltage(3300);
    axp192.enableLDO2();
    Serial.println("PMU AXP192: radio rail LDO2 enabled");
    return;
  }
  Serial.println("WARNING: no PMU found - assuming the radio is already powered");
}
#endif

// Configure the radio for carrier (CW) transmission.
static bool configCW() {
  int16_t st;
#if defined(RADIO_SX1262)
  // SX1262: SetTxContinuousWave is used by transmitDirect() - modem type does not matter.
  st = radio.begin(g_freqMHz, 125.0, 7, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, g_powerDbm, 8, LORA_TCXO_V);
  if (st != RADIOLIB_ERR_NONE && LORA_TCXO_V > 0) {
    Serial.println("begin with TCXO failed, retrying without TCXO");
    st = radio.begin(g_freqMHz, 125.0, 7, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, g_powerDbm, 8, 0.0);
  }
  if (st != RADIOLIB_ERR_NONE) { fail("SX1262 begin", st); return false; }
  radio.setDio2AsRfSwitch(true);
#else
  // SX1276: continuous (direct) TX exists only in FSK mode. With the frequency
  // deviation at its minimum and DIO2 (the FSK data input) held LOW, the output
  // is a single steady carrier.
#ifdef LORA_DIO2
  pinMode(LORA_DIO2, OUTPUT);
  digitalWrite(LORA_DIO2, LOW);
#endif
  st = radio.beginFSK(g_freqMHz, 4.8, 5.0, 125.0, g_powerDbm, 16, false);
  if (st != RADIOLIB_ERR_NONE) { fail("SX1276 beginFSK", st); return false; }
  if (radio.setFrequencyDeviation(0.0) != RADIOLIB_ERR_NONE) radio.setFrequencyDeviation(0.6);
#endif
  g_modem = MODEM_CW;
  return true;
}

static bool configFSK() {
  int16_t st;
#if defined(RADIO_SX1262)
  st = radio.beginFSK(g_freqMHz, FSK_BR_KBPS, FSK_DEV_KHZ, 156.2, g_powerDbm, 16, LORA_TCXO_V);
  if (st != RADIOLIB_ERR_NONE && LORA_TCXO_V > 0)
    st = radio.beginFSK(g_freqMHz, FSK_BR_KBPS, FSK_DEV_KHZ, 156.2, g_powerDbm, 16, 0.0);
  if (st == RADIOLIB_ERR_NONE) radio.setDio2AsRfSwitch(true);
#else
  st = radio.beginFSK(g_freqMHz, FSK_BR_KBPS, FSK_DEV_KHZ, 125.0, g_powerDbm, 16, false);
#endif
  if (st != RADIOLIB_ERR_NONE) { fail("FSK begin", st); return false; }
#ifdef LORA_DIO2
  pinMode(LORA_DIO2, INPUT);          // packet mode: DIO2 belongs to the radio again
#endif
  g_modem = MODEM_FSK;
  return true;
}

static bool configLoRa() {
  int16_t st;
#if defined(RADIO_SX1262)
  st = radio.begin(g_freqMHz, 125.0, 7, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, g_powerDbm, 8, LORA_TCXO_V);
  if (st != RADIOLIB_ERR_NONE && LORA_TCXO_V > 0)
    st = radio.begin(g_freqMHz, 125.0, 7, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, g_powerDbm, 8, 0.0);
  if (st == RADIOLIB_ERR_NONE) radio.setDio2AsRfSwitch(true);
#else
  st = radio.begin(g_freqMHz, 125.0, 7, 5, RADIOLIB_SX127X_SYNC_WORD, g_powerDbm, 8, 0);
#endif
  if (st != RADIOLIB_ERR_NONE) { fail("LoRa begin", st); return false; }
  g_modem = MODEM_LORA;
  return true;
}

static void carrier(bool on) {
  if (on == g_carrierOn) return;
  if (on) {
    int16_t st = radio.transmitDirect();
    if (st != RADIOLIB_ERR_NONE) { fail("transmitDirect", st); return; }
  } else {
    radio.standby();
  }
  g_carrierOn = on;
  led(on);
}

static void setMode(Mode m) {
  carrier(false);
  g_mode = m;
  if (m == MODE_LORA) {
    if (g_modem != MODEM_LORA) configLoRa();
  } else if (m == MODE_FSK) {
    if (g_modem != MODEM_FSK) configFSK();
  } else if (m != MODE_OFF) {
    if (g_modem != MODEM_CW) configCW();
  }
  const char* names[] = {"OFF", "BEACON (CW 100 ms / 1 s)", "CONTINUOUS CW", "LORA packets",
                         "FSK packets (AoA+TDoA)"};
  Serial.printf("Mode: %s  |  %.4f MHz  %d dBm  period %lu ms\n", names[m], g_freqMHz, g_powerDbm,
                (unsigned long)g_periodMs);
  saveSettings();
}

static void printStatus() {
  const char* names[] = {"OFF", "BEACON", "CW", "LORA", "FSK"};
#if defined(RADIO_SX1262)
  const char* chip = "SX1262";
#else
  const char* chip = "SX1276";
#endif
  Serial.printf("[status] radio %s, mode %s, freq %.4f MHz, power %d dBm, LoRa period %lu ms\n",
                chip, names[g_mode], g_freqMHz, g_powerDbm, (unsigned long)g_periodMs);
}

static void handleSerial() {
  if (!Serial.available()) return;
  String s = Serial.readStringUntil('\n');
  s.trim();
  if (s.length() == 0) return;
  char c = s.charAt(0);
  if(c=='V'){
    // Explicit one-session opt-in. Never persist the trial identity.
    unsigned role,id; unsigned long run;
    if(sscanf(s.c_str(),"V %u %u %lu",&role,&id,&run)!=3 || role<1 || role>2 || !id || id>65535 || !run){
      Serial.println("usage V <1=reference or 2=target> <id> <run>");return;
    }
    setMode(MODE_OFF);
    if(!configLoRa()) return;
    if(radio.setCRC(true)!=RADIOLIB_ERR_NONE){Serial.println("CRC setup failed");return;}
    roleV1=role; idV1=id; runV1=run; bootV1=esp_random(); seqV1=0;
    g_mode=MODE_LORA;
    Serial.println("Localization v1 active. Use s for status.");return;
  }
  if(c=='s' && roleV1) Serial.printf("v1 role=%u ID=%u run=%lu boot=%lu next=%lu SF7 BW125 CRC on\n",roleV1,idV1,(unsigned long)runV1,(unsigned long)bootV1,(unsigned long)seqV1);
  if(roleV1 && c!='s' && c!='o'){Serial.println("Stop with o before changing profile.");return;}
  if(c=='o') roleV1=0;
  switch (c) {
    case 'b': setMode(MODE_BEACON); break;
    case 'c': setMode(MODE_CW); break;
    case 'l': setMode(MODE_LORA); break;
    case 'o': setMode(MODE_OFF); break;
    case 'k': setMode(MODE_FSK); break;
    case 'B':                       // dfsys preset: REFERENCE BEACON
    case 'T': {                     // dfsys preset: TARGET
      bool beacon = (c == 'B');
      g_freqMHz = beacon ? 869.850f : 869.525f;   // must match df_config.json on the laptop
      g_periodMs = beacon ? 1000 : 500;
      g_modem = MODEM_NONE;                       // force a fresh radio configuration
      setMode(MODE_FSK);
      Serial.printf("Preset %s: FSK packets, %.3f MHz, every %lu ms\n", beacon ? "REFERENCE BEACON" : "TARGET",
                    g_freqMHz, (unsigned long)g_periodMs);
      break;
    }
    case '+':
    case '-': {
      g_powerDbm = constrain(g_powerDbm + (c == '+' ? 1 : -1), PWR_MIN, PWR_MAX);
      bool was = g_carrierOn;
      carrier(false);
      radio.setOutputPower(g_powerDbm);
      if (was) carrier(true);
      saveSettings();
      Serial.printf("Power %d dBm\n", g_powerDbm);
      break;
    }
    case 'f': {
      float f = s.substring(1).toFloat();
      if (f > 100 && f < 1100) {
        bool was = g_carrierOn;
        carrier(false);
        g_freqMHz = f;
        radio.setFrequency(g_freqMHz);
        if (was) carrier(true);
        saveSettings();
        Serial.printf("Frequency %.4f MHz (set the same in the receiver)\n", g_freqMHz);
      } else {
        Serial.println("usage: f869.525");
      }
      break;
    }
    case 'p': {
      long p = s.substring(1).toInt();
      if (p >= 100 && p <= 60000) {
        g_periodMs = (uint32_t)p;
        saveSettings();
        Serial.printf("LoRa packet period %lu ms\n", (unsigned long)g_periodMs);
      } else {
        Serial.println("usage: p700   (100..60000 ms)");
      }
      break;
    }
    case 'r': {
      prefs.begin("doatx", false);
      prefs.clear();
      prefs.end();
      Serial.println("Saved settings cleared - restarting with the defaults");
      delay(200);
      ESP.restart();
      break;
    }
    case 's': printStatus(); break;
    default: Serial.println("commands: b c l k o + - f<MHz> p<ms> s r   presets: B=beacon T=target");
  }
}

void setup() {
  Serial.begin(115200);
  delay(1500);
  Serial.println("\n=== LilyGO DoA test transmitter ===");
#ifdef LED_PIN
  pinMode(LED_PIN, OUTPUT);
  led(false);
#endif
#ifdef LORA_DIO2
  pinMode(LORA_DIO2, OUTPUT);       // FSK data input of the SX1276 -> constant level
  digitalWrite(LORA_DIO2, LOW);
#endif
#ifdef HAS_PMU
  pmuPowerRadio();
#endif
  loadSettings();
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_CS);
  if (!configCW()) {
    Serial.println("Radio init failed - check the PlatformIO env matches your board.");
    while (true) delay(1000);
  }
  setMode(g_mode);
  Serial.println("commands: b=CW beacon c=continuous l=LoRa k=FSK o=off +/-=power f<MHz>=freq "
                 "p<ms>=packet period s=status r=reset settings | presets: B=DF reference beacon T=DF target");
}

void loop() {
  static uint32_t t0 = millis();
  static uint32_t counter = 0;
  handleSerial();
  uint32_t now = millis();

  switch (g_mode) {
    case MODE_BEACON: {
      uint32_t ph = (now - t0) % (BEACON_ON_MS + BEACON_OFF_MS);
      carrier(ph < BEACON_ON_MS);
      break;
    }
    case MODE_CW:
      carrier(true);
      break;
    case MODE_LORA: {
      static uint32_t last = 0;
      if (now - last >= g_periodMs) {
        last = now;
        char msg[32];
        snprintf(msg, sizeof(msg), "DOA-TEST %04lu", (unsigned long)(counter % 10000));
        led(true);
        int16_t st;
        if(roleV1){
          uint8_t payload[16];
          serializeFix(payload,roleV1,idV1,runV1,bootV1,seqV1++);
          st=radio.transmit(payload,sizeof(payload));
          if(seqV1==0) bootV1=esp_random();
        } else st = radio.transmit(msg);   // ~50-65 ms airtime at SF7/BW125
        led(false);
        if (st != RADIOLIB_ERR_NONE) fail("transmit", st);
        else if (counter % 10 == 0)
          Serial.printf("TX #%lu  %.4f MHz  %d dBm\n", (unsigned long)counter, g_freqMHz, g_powerDbm);
        counter++;
      }
      break;
    }
    case MODE_FSK: {
      static uint32_t lastF = 0;
      if (now - lastF >= g_periodMs) {
        lastF = now;
        uint8_t buf[FSK_LEN];
        for (uint8_t i = 0; i < FSK_LEN; i += 4) {   // fresh random payload every packet
          uint32_t r = esp_random();
          memcpy(&buf[i], &r, 4);
        }
        led(true);
        int16_t st = radio.transmit(buf, FSK_LEN);    // ~11 ms at 50 kb/s
        led(false);
        if (st != RADIOLIB_ERR_NONE) fail("FSK transmit", st);
        else if (counter % 20 == 0)
          Serial.printf("FSK TX #%lu  %.4f MHz  %d dBm\n", (unsigned long)counter, g_freqMHz, g_powerDbm);
        counter++;
      }
      break;
    }
    case MODE_OFF:
    default:
      carrier(false);
      break;
  }
  delay(1);
}
