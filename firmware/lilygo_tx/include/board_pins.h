// Pin maps for the common LilyGO LoRa boards.
// Select the board with the PlatformIO environment (platformio.ini), which defines one of:
//   BOARD_LORA32_V21    TTGO / LilyGO LoRa32 V2.1 (T3 V1.6.x), SX1276
//   BOARD_TBEAM_SX1276  LilyGO T-Beam V1.x with SX1276
//   BOARD_TBEAM_SX1262  LilyGO T-Beam V1.x with SX1262
//   BOARD_T3S3_SX1262   LilyGO T3-S3 V1.x with SX1262
// If your board is not listed, copy one block and adapt the pins from LilyGO's schematic.
#pragma once

#if defined(BOARD_LORA32_V21)
  #define RADIO_SX1276
  #define LORA_SCK   5
  #define LORA_MISO  19
  #define LORA_MOSI  27
  #define LORA_CS    18
  #define LORA_RST   23
  #define LORA_DIO0  26
  #define LORA_DIO1  33
  #define LORA_DIO2  32      // FSK data input in continuous mode -> driven LOW for a clean carrier
  #define LED_PIN    25

#elif defined(BOARD_TBEAM_SX1276)
  #define RADIO_SX1276
  #define HAS_PMU             // radio is powered from the AXP192/AXP2101 PMU
  #define LORA_SCK   5
  #define LORA_MISO  19
  #define LORA_MOSI  27
  #define LORA_CS    18
  #define LORA_RST   23
  #define LORA_DIO0  26
  #define LORA_DIO1  33
  #define LORA_DIO2  32
  #define PMU_SDA    21
  #define PMU_SCL    22

#elif defined(BOARD_TBEAM_SX1262)
  #define RADIO_SX1262
  #define HAS_PMU
  #define LORA_SCK   5
  #define LORA_MISO  19
  #define LORA_MOSI  27
  #define LORA_CS    18
  #define LORA_RST   23
  #define LORA_DIO1  33
  #define LORA_BUSY  32
  #define LORA_TCXO_V 1.8f
  #define PMU_SDA    21
  #define PMU_SCL    22

#elif defined(BOARD_T3S3_SX1262)
  #define RADIO_SX1262
  #define LORA_SCK   5
  #define LORA_MISO  3
  #define LORA_MOSI  6
  #define LORA_CS    7
  #define LORA_RST   8
  #define LORA_DIO1  33
  #define LORA_BUSY  34
  #define LORA_TCXO_V 1.8f
  #define LED_PIN    37

#else
  #error "No board selected - build with one of the PlatformIO environments in platformio.ini"
#endif

#if defined(RADIO_SX1262) && !defined(LORA_TCXO_V)
  #define LORA_TCXO_V 0.0f
#endif
