/*
 * ============================================================================
 * HaptiGuide AI — Combined Main ESP32 Firmware
 * (Directional Haptic Motors + Ultrasonic Telemetry + Flask & Direct HTTP)
 * ============================================================================
 * Board: ESP32 DevKit V1
 *
 * 1. HAPTIC MOTOR WIRING (4x IRLZ44N Logic-Level N-MOSFET Low-Side Switches):
 *    - M1 (Left)             -> GPIO 25  (220 ohm -> Gate, 10 kohm Gate -> GND)
 *    - M2 (Forward/Straight) -> GPIO 26  (220 ohm -> Gate, 10 kohm Gate -> GND)
 *    - M3 (Right)            -> GPIO 27  (220 ohm -> Gate, 10 kohm Gate -> GND)
 *    - M4 (Backward)         -> GPIO 33  (220 ohm -> Gate, 10 kohm Gate -> GND)
 *    - Tie Motor Supply GND and ESP32 GND together.
 *
 * 2. HC-SR04 ULTRASONIC SENSOR WIRING:
 *    - VCC  -> 5V (VIN)
 *    - GND  -> GND
 *    - TRIG -> GPIO 5
 *    - ECHO -> GPIO 18 THROUGH A 1k + 2k VOLTAGE DIVIDER (ESP32 is 3.3V only!)
 *
 * 3. COMMUNICATION (Works BOTH ways simultaneously):
 *    - Direct HTTP Server on ESP32 port 80:
 *        POST /api/command  {"direction":"left|right|forward|back|stop"}
 *        POST /api/stop
 *        GET  /api/status
 *    - Flask Backend Sync (same Wi-Fi):
 *        POST <SERVER_URL>/api/telemetry    (every 1000 ms)
 *        GET  <SERVER_URL>/api/haptic/next  (every 350 ms)
 *
 * Libraries required (Arduino Library Manager):
 *    - ArduinoJson (v7.x) by Benoit Blanchon
 * ============================================================================
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <WebServer.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

// -------------------- Wi-Fi & Flask Server Config --------------------
const char* WIFI_SSID     = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// Base URL of your Flask server (no trailing slash)
// Local Ubuntu test:  "http://10.153.149.232:5000"
// Render cloud:       "https://YOUR-APP.onrender.com"
const char* FLASK_BASE_URL = "http://10.153.149.232:5000";
const char* API_KEY        = "";  // Set TELEMETRY_API_KEY if configured on Flask

// -------------------- GPIO Pin Assignments --------------------
const int PIN_MOTOR_LEFT    = 25;  // M1: Left (2 short pulses)
const int PIN_MOTOR_FORWARD = 26;  // M2: Forward / Straight (3 gentle pulses)
const int PIN_MOTOR_RIGHT   = 27;  // M3: Right (2 short pulses)
const int PIN_MOTOR_BACK    = 33;  // M4: Backward (2 short pulses)
const int ALL_MOTOR_PINS[4] = {
  PIN_MOTOR_LEFT, PIN_MOTOR_FORWARD, PIN_MOTOR_RIGHT, PIN_MOTOR_BACK
};

const int TRIG_PIN = 5;
const int ECHO_PIN = 18;
const float OBSTACLE_CM = 100.0f;

// -------------------- Configurable Vibration Timings (ms) --------------------
const unsigned long LEFT_ON_MS      = 120, LEFT_OFF_MS    = 160; const int LEFT_REPEATS    = 2;
const unsigned long RIGHT_ON_MS     = 120, RIGHT_OFF_MS   = 160; const int RIGHT_REPEATS   = 2;
const unsigned long FORWARD_ON_MS   = 80,  FORWARD_OFF_MS = 240; const int FORWARD_REPEATS = 3;
const unsigned long BACK_ON_MS      = 100, BACK_OFF_MS    = 200; const int BACK_REPEATS    = 2;

const unsigned long MAX_PATTERN_DURATION_MS = 5000;
const unsigned long TELEMETRY_INTERVAL_MS   = 1000;
const unsigned long HAPTIC_POLL_INTERVAL_MS = 350;
const unsigned long WIFI_RETRY_INTERVAL_MS  = 10000;

// -------------------- State --------------------
WebServer server(80);
unsigned long lastTelemetryMs  = 0;
unsigned long lastHapticPollMs = 0;
unsigned long lastWifiCheckMs  = 0;
bool wasWifiConnected          = false;

struct HapticPatternState {
  bool          active          = false;
  String        direction       = "idle";
  int           motorPin        = -1;
  unsigned long onMs            = 0;
  unsigned long offMs           = 0;
  int           totalRepeats    = 0;
  int           currentPulse    = 0;
  bool          motorOutputHigh = false;
  unsigned long phaseStartMs    = 0;
  unsigned long patternStartMs  = 0;
} pattern;

// -------------------- Motor Control (Non-Blocking) --------------------
void allMotorsOff() {
  for (int i = 0; i < 4; i++) digitalWrite(ALL_MOTOR_PINS[i], LOW);
  pattern.motorOutputHigh = false;
}

void stopAllMotors(const char* reason = "stopped") {
  allMotorsOff();
  if (pattern.active) {
    Serial.printf("[MOTOR] Stopped (%s), prev=%s\n", reason, pattern.direction.c_str());
  }
  pattern.active       = false;
  pattern.motorPin     = -1;
  pattern.currentPulse = 0;
  pattern.totalRepeats = 0;
  pattern.direction    = "stop";
}

void startDirectionPattern(const String& dir, int pin, unsigned long onMs, unsigned long offMs, int repeats) {
  allMotorsOff();
  unsigned long now = millis();
  pattern.active          = true;
  pattern.direction       = dir;
  pattern.motorPin        = pin;
  pattern.onMs            = onMs;
  pattern.offMs           = offMs;
  pattern.totalRepeats    = repeats;
  pattern.currentPulse    = 1;
  pattern.motorOutputHigh = true;
  pattern.phaseStartMs    = now;
  pattern.patternStartMs  = now;
  digitalWrite(pin, HIGH);
  Serial.printf("[MOTOR] '%s' -> GPIO %d (%lums ON / %lums OFF x%d)\n",
                dir.c_str(), pin, onMs, offMs, repeats);
}

bool triggerDirection(String dir) {
  dir.trim();
  dir.toLowerCase();
  if (dir == "straight") dir = "forward";

  if (dir == "stop") {
    stopAllMotors("command_stop");
    return true;
  }
  if (pattern.active && pattern.direction == dir) {
    return true; // ignore duplicate active instruction
  }
  if (dir == "left") {
    startDirectionPattern("left", PIN_MOTOR_LEFT, LEFT_ON_MS, LEFT_OFF_MS, LEFT_REPEATS);
  } else if (dir == "right") {
    startDirectionPattern("right", PIN_MOTOR_RIGHT, RIGHT_ON_MS, RIGHT_OFF_MS, RIGHT_REPEATS);
  } else if (dir == "forward") {
    startDirectionPattern("forward", PIN_MOTOR_FORWARD, FORWARD_ON_MS, FORWARD_OFF_MS, FORWARD_REPEATS);
  } else if (dir == "back") {
    startDirectionPattern("back", PIN_MOTOR_BACK, BACK_ON_MS, BACK_OFF_MS, BACK_REPEATS);
  } else {
    return false;
  }
  return true;
}

void updateMotorPattern() {
  if (!pattern.active) return;
  unsigned long now = millis();
  if (now - pattern.patternStartMs >= MAX_PATTERN_DURATION_MS) {
    stopAllMotors("safety_timeout");
    return;
  }
  if (pattern.motorOutputHigh) {
    if (now - pattern.phaseStartMs >= pattern.onMs) {
      digitalWrite(pattern.motorPin, LOW);
      pattern.motorOutputHigh = false;
      pattern.phaseStartMs = now;
      if (pattern.currentPulse >= pattern.totalRepeats) {
        pattern.active = false;
        pattern.motorPin = -1;
      }
    }
  } else {
    if (now - pattern.phaseStartMs >= pattern.offMs) {
      pattern.currentPulse++;
      if (pattern.currentPulse <= pattern.totalRepeats) {
        digitalWrite(pattern.motorPin, HIGH);
        pattern.motorOutputHigh = true;
        pattern.phaseStartMs = now;
      } else {
        pattern.active = false;
        pattern.motorPin = -1;
      }
    }
  }
}

// -------------------- Ultrasonic Sensor --------------------
float readOnceCm() {
  digitalWrite(TRIG_PIN, LOW);  delayMicroseconds(3);
  digitalWrite(TRIG_PIN, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 25000UL);
  if (us == 0) return -1.0f;
  return us * 0.0343f / 2.0f;
}

float readDistanceCm() {
  float v[3];
  for (int i = 0; i < 3; i++) { v[i] = readOnceCm(); delay(10); }
  for (int i = 0; i < 2; i++)
    for (int j = i + 1; j < 3; j++)
      if (v[j] < v[i]) { float t = v[i]; v[i] = v[j]; v[j] = t; }
  return v[1];
}

// -------------------- Wi-Fi Management --------------------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("[WIFI] Connecting to '%s'", WIFI_SSID);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 12000) {
    delay(250);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    wasWifiConnected = true;
    Serial.printf("[WIFI] Connected! ESP32 IP: %s\n", WiFi.localIP().toString().c_str());
  }
}

void maintainWifi() {
  bool ok = (WiFi.status() == WL_CONNECTED);
  if (ok && !wasWifiConnected) {
    wasWifiConnected = true;
    Serial.printf("[WIFI] Reconnected! ESP32 IP: %s\n", WiFi.localIP().toString().c_str());
  } else if (!ok && wasWifiConnected) {
    wasWifiConnected = false;
    stopAllMotors("wifi_lost");
  }
  if (!ok && millis() - lastWifiCheckMs >= WIFI_RETRY_INTERVAL_MS) {
    lastWifiCheckMs = millis();
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  }
}

// -------------------- Direct HTTP Server Endpoints --------------------
void sendCors() {
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.sendHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  server.sendHeader("Access-Control-Allow-Headers", "Content-Type");
}

void sendJson(int code, const JsonDocument& doc) {
  sendCors();
  String out;
  serializeJson(doc, out);
  server.send(code, "application/json", out);
}

void handleOptions() { sendCors(); server.send(204, "text/plain", ""); }

void handleCommand() {
  if (!server.hasArg("plain")) {
    JsonDocument e; e["ok"] = false; e["direction"] = ""; e["message"] = "Missing JSON body";
    sendJson(400, e); return;
  }
  JsonDocument req;
  if (deserializeJson(req, server.arg("plain")) || !req["direction"].is<const char*>()) {
    JsonDocument e; e["ok"] = false; e["direction"] = ""; e["message"] = "Invalid JSON";
    sendJson(400, e); return;
  }
  String dir = String(req["direction"].as<const char*>());
  if (!triggerDirection(dir)) {
    JsonDocument e; e["ok"] = false; e["direction"] = dir; e["message"] = "Unsupported direction";
    sendJson(400, e); return;
  }
  JsonDocument r; r["ok"] = true; r["direction"] = dir; r["message"] = "Haptic command applied";
  sendJson(200, r);
}

void handleStop() {
  stopAllMotors("http_stop");
  JsonDocument r; r["ok"] = true; r["direction"] = "stop"; r["message"] = "All motors OFF";
  sendJson(200, r);
}

void handleStatus() {
  JsonDocument r;
  bool ok = (WiFi.status() == WL_CONNECTED);
  r["ok"] = true;
  r["wifi_connected"] = ok;
  r["ip_address"] = ok ? WiFi.localIP().toString() : "0.0.0.0";
  r["direction"] = pattern.direction;
  r["pattern_active"] = pattern.active;
  r["motors_active"] = pattern.motorOutputHigh;
  sendJson(200, r);
}

// -------------------- Flask Backend Sync --------------------
bool beginHttp(HTTPClient& http, WiFiClientSecure& sec, const String& fullUrl) {
  http.setTimeout(3000);
  if (fullUrl.startsWith("https://")) {
    sec.setInsecure();
    return http.begin(sec, fullUrl);
  }
  return http.begin(fullUrl);
}

void sendTelemetryToFlask() {
  if (WiFi.status() != WL_CONNECTED) return;
  float d = readDistanceCm();
  bool valid = d > 0;
  JsonDocument doc;
  if (valid) doc["distance_cm"] = round(d * 10) / 10.0;
  doc["obstacle"] = valid && d < OBSTACLE_CM;
  doc["wifi_ip"]  = WiFi.localIP().toString();
  String body;
  serializeJson(doc, body);

  WiFiClientSecure sec;
  HTTPClient http;
  if (beginHttp(http, sec, String(FLASK_BASE_URL) + "/api/telemetry")) {
    http.addHeader("Content-Type", "application/json");
    if (strlen(API_KEY) > 0) http.addHeader("X-API-Key", API_KEY);
    http.POST(body);
    http.end();
  }
}

void pollHapticFromFlask() {
  if (WiFi.status() != WL_CONNECTED) return;
  WiFiClientSecure sec;
  HTTPClient http;
  if (beginHttp(http, sec, String(FLASK_BASE_URL) + "/api/haptic/next")) {
    if (strlen(API_KEY) > 0) http.addHeader("X-API-Key", API_KEY);
    if (http.GET() == 200) {
      JsonDocument doc;
      if (!deserializeJson(doc, http.getString()) && doc["command"].is<const char*>()) {
        String cmd = String(doc["command"].as<const char*>());
        if (cmd.length() > 0 && cmd != "null") triggerDirection(cmd);
      }
    }
    http.end();
  }
}

// -------------------- Setup & Loop --------------------
void setup() {
  for (int i = 0; i < 4; i++) {
    pinMode(ALL_MOTOR_PINS[i], OUTPUT);
    digitalWrite(ALL_MOTOR_PINS[i], LOW);
  }
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);

  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== HaptiGuide AI — Combined ESP32 Motor + Telemetry ===");
  connectWifi();

  server.on("/api/command", HTTP_POST, handleCommand);
  server.on("/api/command", HTTP_OPTIONS, handleOptions);
  server.on("/api/stop",    HTTP_POST, handleStop);
  server.on("/api/stop",    HTTP_OPTIONS, handleOptions);
  server.on("/api/status",  HTTP_GET,  handleStatus);
  server.on("/api/status",  HTTP_OPTIONS, handleOptions);
  server.onNotFound([]() {
    if (server.method() == HTTP_OPTIONS) handleOptions();
    else server.send(404, "application/json", "{\"ok\":false}");
  });
  server.begin();
}

void loop() {
  maintainWifi();
  server.handleClient();
  updateMotorPattern();

  unsigned long now = millis();
  if (now - lastHapticPollMs >= HAPTIC_POLL_INTERVAL_MS) {
    lastHapticPollMs = now;
    pollHapticFromFlask();
    updateMotorPattern();
  }
  if (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryMs = now;
    sendTelemetryToFlask();
    updateMotorPattern();
  }
}
