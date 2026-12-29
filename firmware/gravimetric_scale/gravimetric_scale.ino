/* Scale firmware for pioreactor-gravimetric: Arduino Nano + HX711, one per scale.
 *   HX711 DT (DOUT) -> D2,  HX711 SCK -> D3,  VCC -> 5 V,  GND -> GND
 * If your board is wired the other way round, swap DOUT_PIN and SCK_PIN and the numbers in the hello line.
 *
 * Library: HX711 by Bogdan Necula / bogde (Arduino Library Manager).
 * No calibration, tare, averaging or pump control here: raw signed ADC counts are sent over USB as
 * newline-delimited JSON (115200 baud, about 10 per second), and the plugin does the rest.
 * Give every scale its own DEVICE_ID (scale-01, scale-02, ...): a calibration belongs to one scale.
 */
#include <Arduino.h>
#include <HX711.h>

static const char DEVICE_ID[] = "scale-01";
static const uint8_t DOUT_PIN = 2;
static const uint8_t SCK_PIN  = 3;
static const unsigned long BAUD = 115200;

HX711 adc;
uint32_t sequenceNumber = 0;
uint32_t lastReadMs = 0;
uint32_t lastErrorMs = 0;

void prefix(const char *kind) {
  Serial.print(F("{\"v\":1,\"device\":\""));
  Serial.print(DEVICE_ID);
  Serial.print(F("\",\"kind\":\""));
  Serial.print(kind);
  Serial.print(F("\""));
}

void setup() {
  Serial.begin(BAUD);
  adc.begin(DOUT_PIN, SCK_PIN, 128);
  prefix("hello");
  Serial.println(F(",\"firmware\":\"gravimetric-1.0\",\"raw\":true,\"dout_pin\":2,\"sck_pin\":3}"));
  lastReadMs = millis();
}

void loop() {
  if (adc.is_ready()) {
    const long raw = adc.read();
    const uint32_t now = millis();
    lastReadMs = now;
    prefix("sample");
    Serial.print(F(",\"seq\":")); Serial.print(sequenceNumber++);
    Serial.print(F(",\"ms\":")); Serial.print(now);
    Serial.print(F(",\"raw\":")); Serial.print(raw);
    Serial.println(F("}"));
  } else {
    const uint32_t now = millis();
    if ((uint32_t)(now - lastReadMs) > 2000UL && (uint32_t)(now - lastErrorMs) > 2000UL) {
      lastErrorMs = now;
      prefix("error");
      Serial.println(F(",\"reason\":\"hx711_not_ready\"}"));
    }
    delay(1);
  }
}

