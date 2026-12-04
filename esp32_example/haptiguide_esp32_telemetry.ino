/*
 * HaptiGuide ESP32: telemetry plus dashboard-driven haptic cues.
 * Keep your existing sensor wiring as appropriate for your actual board.
 * Motor low-side MOSFET assignments for this build:
 *   M1 left GPIO25, M2 forward GPIO26, M3 right GPIO27, M4 back GPIO33.
 * GPIO -> 220R -> MOSFET gate; 10k gate-to-GND; source GND; drain motor-.
 * Motor+ to a suitable regulated motor rail. ESP32 and motor supply share GND.
 * Fit a flyback diode across each brushed motor (cathode to motor+).
 *
 * Configure WIFI, SERVER_URL, API_KEY before flashing.
 */
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL = "https://YOUR-APP.onrender.com";
const char* API_KEY = "PASTE_YOUR_TELEMETRY_API_KEY";

const int MOTOR_LEFT = 25;
const int MOTOR_FORWARD = 26;
const int MOTOR_RIGHT = 27;
const int MOTOR_BACK = 33;

// Retain these sensor pins only if your existing sensor is connected.
// This example retains the uploaded project's HC-SR04 telemetry behavior.
const int TRIG_PIN = 5;
const int ECHO_PIN = 18;
const float OBSTACLE_CM = 100.0;

const unsigned long WIFI_RETRY_MS = 10000;
const unsigned long TELEMETRY_INTERVAL_MS = 1000;
const unsigned long COMMAND_POLL_MS = 180;
unsigned long lastWifiTry = 0, lastTelemetry = 0, lastCommandPoll = 0;

struct PulsePattern {
  int pin;
  uint8_t count;
  uint16_t onMs;
  uint16_t offMs;
};
PulsePattern activePattern = {-1, 0, 0, 0};
uint8_t pulseIndex = 0;
bool motorOn = false;
unsigned long pulseChangedAt = 0;
unsigned long patternDeadline = 0;

void allMotorsOff() {
  digitalWrite(MOTOR_LEFT, LOW);
  digitalWrite(MOTOR_FORWARD, LOW);
  digitalWrite(MOTOR_RIGHT, LOW);
  digitalWrite(MOTOR_BACK, LOW);
  activePattern.pin = -1;
  activePattern.count = 0;
  motorOn = false;
}

void startPattern(const char* direction) {
  allMotorsOff();
  if (!strcmp(direction, "stop")) return;
  if (!strcmp(direction, "left")) activePattern = {MOTOR_LEFT, 2, 120, 180};
  else if (!strcmp(direction, "straight")) activePattern = {MOTOR_FORWARD, 3, 100, 250};
  else if (!strcmp(direction, "right")) activePattern = {MOTOR_RIGHT, 2, 120, 180};
  else if (!strcmp(direction, "back")) activePattern = {MOTOR_BACK, 3, 160, 180};
  else return;
  pulseIndex = 0;
  motorOn = true;
  digitalWrite(activePattern.pin, HIGH);
  pulseChangedAt = millis();
  patternDeadline = pulseChangedAt + 1800; // hard stop for every cue
}

void updatePattern() {
  if (activePattern.pin < 0) return;
  unsigned long now = millis();
  if ((long)(now - patternDeadline) >= 0) { allMotorsOff(); return; }
  unsigned long elapsed = now - pulseChangedAt;
  if (motorOn && elapsed >= activePattern.onMs) {
    digitalWrite(activePattern.pin, LOW);
    motorOn = false;
    pulseChangedAt = now;
  } else if (!motorOn && elapsed >= activePattern.offMs) {
    pulseIndex++;
    if (pulseIndex >= activePattern.count) { allMotorsOff(); return; }
    digitalWrite(activePattern.pin, HIGH);
    motorOn = true;
    pulseChangedAt = now;
  }
}

float readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW); delayMicroseconds(3);
  digitalWrite(TRIG_PIN, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 30000UL);
  return us ? us * 0.0343f / 2.0f : -1;
}

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (lastWifiTry && millis() - lastWifiTry < WIFI_RETRY_MS) return;
  lastWifiTry = millis();
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

bool httpBegin(HTTPClient& http, WiFiClientSecure& client, const String& url) {
  client.setInsecure(); // prototype only; use certificate validation for production
  http.setTimeout(2500);
  return http.begin(client, url);
}

void sendTelemetry() {
  if (WiFi.status() != WL_CONNECTED) return;
  float d = readDistanceCm();
  JsonDocument doc;
  if (d > 0) doc["distance_cm"] = round(d * 10) / 10.0;
  doc["obstacle"] = d > 0 && d < OBSTACLE_CM;
  doc["wifi_ip"] = WiFi.localIP().toString();
  String body; serializeJson(doc, body);

  WiFiClientSecure client;
  HTTPClient http;
  if (httpBegin(http, client, String(SERVER_URL) + "/api/telemetry")) {
    http.addHeader("Content-Type", "application/json");
    if (strlen(API_KEY)) http.addHeader("X-API-Key", API_KEY);
    http.POST(body);
    http.end();
  }
}

void pollHapticCommand() {
  if (WiFi.status() != WL_CONNECTED) return;
  WiFiClientSecure client;
  HTTPClient http;
  if (!httpBegin(http, client, String(SERVER_URL) + "/api/haptic/next")) return;
  if (strlen(API_KEY)) http.addHeader("X-API-Key", API_KEY);
  int code = http.GET();
  if (code == 200) {
    JsonDocument doc;
    if (!deserializeJson(doc, http.getString())) {
      const char* command = doc["command"] | "";
      if (strlen(command)) startPattern(command);
    }
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  pinMode(MOTOR_LEFT, OUTPUT); pinMode(MOTOR_FORWARD, OUTPUT);
  pinMode(MOTOR_RIGHT, OUTPUT); pinMode(MOTOR_BACK, OUTPUT);
  allMotorsOff();
  pinMode(TRIG_PIN, OUTPUT); pinMode(ECHO_PIN, INPUT);
  WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(true); connectWifi();
}

void loop() {
  connectWifi();
  updatePattern();
  unsigned long now = millis();
  if (now - lastCommandPoll >= COMMAND_POLL_MS) {
    lastCommandPoll = now;
    pollHapticCommand();
  }
  if (now - lastTelemetry >= TELEMETRY_INTERVAL_MS) {
    lastTelemetry = now;
    sendTelemetry();
  }
}
