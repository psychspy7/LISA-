// LISA Companion — ESP32 DevKit V1 Firmware (Arduino)
// Pinout:
//   HC-SR04 TRIG = GPIO 25
//   HC-SR04 ECHO = GPIO 26 (use 5V -> 3.3V divider on ECHO)
//   SG90 Servo   = GPIO 18 (bounds clamped to [15, 165], home 90)
//   Active Buzzer = GPIO 23
// Baud: 115200 8N1, newline-delimited ASCII

#include <Arduino.h>
#include <ESP32Servo.h>

#define PIN_TRIG   25
#define PIN_ECHO   26
#define PIN_SERVO  18
#define PIN_BUZZER 23

#define BAUD_RATE 115200
#define ANGLE_MIN 15
#define ANGLE_MAX 165
#define ANGLE_HOME 90
#define DIST_INTERVAL_MS 450

Servo headServo;
unsigned long lastDistMs = 0;

static float readUltrasonicCm() {
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);

  long durationUs = pulseIn(PIN_ECHO, HIGH, 30000);
  if (durationUs <= 0) {
    return -1.0f;
  }
  float cm = (durationUs * 0.0343f) * 0.5f;
  if (cm < 2.0f || cm > 400.0f) {
    return -1.0f;
  }
  return cm;
}

static void handleCommand(const String &cmd) {
  if (cmd == "PING") {
    Serial.println("PONG");
    return;
  }

  if (cmd.startsWith("SERVO,")) {
    String arg = cmd.substring(6);
    arg.trim();
    if (arg.length() == 0) {
      Serial.println("ERR,BAD_SERVO");
      return;
    }
    int rawAngle = arg.toInt();
    int safeAngle = constrain(rawAngle, 15, 165);
    headServo.write(safeAngle);
    Serial.print("OK,SERVO,");
    Serial.println(safeAngle);
    return;
  }

  if (cmd == "BUZZ,1") {
    digitalWrite(PIN_BUZZER, HIGH);
    Serial.println("OK,BUZZ,1");
    return;
  }

  if (cmd == "BUZZ,0") {
    digitalWrite(PIN_BUZZER, LOW);
    Serial.println("OK,BUZZ,0");
    return;
  }

  if (cmd.startsWith("BUZZ,")) {
    Serial.println("ERR,BAD_BUZZ");
    return;
  }

  Serial.println("ERR,UNKNOWN_CMD");
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);

  headServo.attach(PIN_SERVO);
  headServo.write(ANGLE_HOME);

  Serial.println("READY");
}

void loop() {
  if (Serial.available() > 0) {
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() > 0) {
      handleCommand(line);
    }
  }

  unsigned long now = millis();
  if (now - lastDistMs >= DIST_INTERVAL_MS) {
    lastDistMs = now;
    float cm = readUltrasonicCm();
    if (cm >= 2.0f && cm <= 400.0f) {
      Serial.print("DIST:");
      Serial.println(cm, 1);
    } else {
      Serial.println("DIST:ERR");
    }
  }
}
