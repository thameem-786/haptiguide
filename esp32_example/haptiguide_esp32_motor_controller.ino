/*
 * ============================================================================
 * HaptiGuide AI — Main ESP32 Directional Haptic Motor Controller
 * ============================================================================
 * Board: ESP32 DevKit V1
 *
 * Hardware Wiring (4x IRLZ44N N-Channel Logic-Level MOSFET Low-Side Switches):
 *   Each GPIO connects to MOSFET Gate via a 220 ohm series resistor,
 *   with a 10 kohm pulldown resistor from Gate to GND.
 *   Motor (+) -> External Motor Supply (+), Motor (-) -> MOSFET Drain,
 *   MOSFET Source -> Common GND (ESP32 GND tied to Motor Supply GND).
 *   Optional flyback diode (1N5819 / 1N4007) across each motor recommended.
 *   DO NOT drive vibration motors directly from ESP32 GPIO pins.
 *
 * Exact GPIO Assignments:
 *   M1 (Left)              -> GPIO 25
 *   M2 (Forward/Straight)  -> GPIO 26
 *   M3 (Right)             -> GPIO 27
 *   M4 (Backward)          -> GPIO 33
 *
 * Note: ESP32-CAM is a separate board on the same Wi-Fi network.
 *       This sketch does NOT include camera, ultrasonic, or GPS code.
 *
 * Libraries required (Arduino Library Manager):
 *   - ArduinoJson (v7.x) by Benoit Blanchon
 *   - WiFi.h & WebServer.h (built into Espressif ESP32 Arduino Core)
 * ============================================================================
 */

#include <WiFi.h>
#include <WebServer.h>
#include <ArduinoJson.h>

// -------------------- Wi-Fi Configuration --------------------
const char* WIFI_SSID     = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// -------------------- GPIO Pin Assignments --------------------
const int PIN_MOTOR_LEFT    = 25;  // M1: Left
const int PIN_MOTOR_FORWARD = 26;  // M2: Forward / Straight
const int PIN_MOTOR_RIGHT   = 27;  // M3: Right
const int PIN_MOTOR_BACK    = 33;  // M4: Backward

const int ALL_MOTOR_PINS[4] = {
  PIN_MOTOR_LEFT,
  PIN_MOTOR_FORWARD,
  PIN_MOTOR_RIGHT,
  PIN_MOTOR_BACK
};

// -------------------- Configurable Vibration Timings (ms) --------------------
const unsigned long LEFT_ON_MS      = 120;
const unsigned long LEFT_OFF_MS     = 160;
const int           LEFT_REPEATS    = 2;

const unsigned long RIGHT_ON_MS     = 120;
const unsigned long RIGHT_OFF_MS    = 160;
const int           RIGHT_REPEATS   = 2;

const unsigned long FORWARD_ON_MS   = 80;
const unsigned long FORWARD_OFF_MS  = 240;
const int           FORWARD_REPEATS = 3;

const unsigned long BACK_ON_MS      = 100;
const unsigned long BACK_OFF_MS     = 200;
const int           BACK_REPEATS    = 2;

// Safety watchdog: never allow any pattern to run past this duration
const unsigned long MAX_PATTERN_DURATION_MS = 5000;
const unsigned long WIFI_RETRY_INTERVAL_MS  = 10000;

// -------------------- Global State --------------------
WebServer server(80);

unsigned long lastWifiCheckMs = 0;
bool wasWifiConnected         = false;

struct HapticPatternState {
  bool          active           = false;
  String        direction        = "idle";
  int           motorPin         = -1;
  unsigned long onMs             = 0;
  unsigned long offMs            = 0;
  int           totalRepeats     = 0;
  int           currentPulse     = 0;
  bool          motorOutputHigh  = false;
  unsigned long phaseStartMs     = 0;
  unsigned long patternStartMs   = 0;
} pattern;

// -------------------- Motor Safety Helpers --------------------
void allMotorsOff() {
  for (int i = 0; i < 4; i++) {
    digitalWrite(ALL_MOTOR_PINS[i], LOW);
  }
  pattern.motorOutputHigh = false;
}

void stopAllMotors(const char* reason = "stopped") {
  allMotorsOff();
  if (pattern.active) {
    Serial.printf("[MOTOR] Pattern stopped (%s). Previous direction: %s\n",
                  reason, pattern.direction.c_str());
  }
  pattern.active       = false;
  pattern.motorPin     = -1;
  pattern.currentPulse = 0;
  pattern.totalRepeats = 0;
  pattern.direction    = "stop";
}

void startDirectionPattern(const String& dir, int pin, unsigned long onMs, unsigned long offMs, int repeats) {
  // Cancel any previous pattern and ensure all motors are LOW first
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

  // Activate ONLY the selected directional motor
  digitalWrite(pin, HIGH);
  Serial.printf("[MOTOR] Started '%s' on GPIO %d (%lums ON / %lums OFF x%d)\n",
                dir.c_str(), pin, onMs, offMs, repeats);
}

// Non-blocking millis() pulse scheduler called every loop()
void updateMotorPattern() {
  if (!pattern.active) return;

  unsigned long now = millis();

  // Safety auto-shutoff guard against unbounded vibration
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
        Serial.printf("[MOTOR] Completed '%s' pattern\n", pattern.direction.c_str());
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

// -------------------- Wi-Fi Management --------------------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("[WIFI] Connecting to '%s'", WIFI_SSID);

  unsigned long startWait = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startWait < 12000) {
    delay(250);
    Serial.print(".");
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    wasWifiConnected = true;
    Serial.printf("[WIFI] Connected! ESP32 IP Address: %s\n",
                  WiFi.localIP().toString().c_str());
  } else {
    wasWifiConnected = false;
    Serial.println("[WIFI] Initial connection pending; will retry in background.");
  }
}

void maintainWifi() {
  bool connected = (WiFi.status() == WL_CONNECTED);
  if (connected && !wasWifiConnected) {
    wasWifiConnected = true;
    Serial.printf("[WIFI] Reconnected! ESP32 IP Address: %s\n",
                  WiFi.localIP().toString().c_str());
  } else if (!connected && wasWifiConnected) {
    wasWifiConnected = false;
    Serial.println("[WIFI] Disconnected! Stopping motors for safety.");
    stopAllMotors("wifi_lost");
  }

  if (!connected && millis() - lastWifiCheckMs >= WIFI_RETRY_INTERVAL_MS) {
    lastWifiCheckMs = millis();
    Serial.println("[WIFI] Attempting reconnection...");
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  }
}

// -------------------- HTTP CORS & JSON Helpers --------------------
void sendCorsHeaders() {
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.sendHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  server.sendHeader("Access-Control-Allow-Headers", "Content-Type");
}

void sendJson(int code, const JsonDocument& doc) {
  sendCorsHeaders();
  String out;
  serializeJson(doc, out);
  server.send(code, "application/json", out);
}

void handleOptions() {
  sendCorsHeaders();
  server.send(204, "text/plain", "");
}

// -------------------- HTTP Endpoints --------------------
void handleCommand() {
  if (!server.hasArg("plain")) {
    JsonDocument err;
    err["ok"] = false;
    err["direction"] = "";
    err["message"] = "Missing JSON body";
    sendJson(400, err);
    return;
  }

  JsonDocument req;
  DeserializationError parseErr = deserializeJson(req, server.arg("plain"));
  if (parseErr || !req["direction"].is<const char*>()) {
    JsonDocument err;
    err["ok"] = false;
    err["direction"] = "";
    err["message"] = "Invalid JSON; expected {\"direction\":\"left|right|forward|back|stop\"}";
    sendJson(400, err);
    return;
  }

  String dir = String(req["direction"].as<const char*>());
  dir.trim();
  dir.toLowerCase();

  Serial.printf("[HTTP] POST /api/command -> direction='%s'\n", dir.c_str());

  if (dir == "stop") {
    stopAllMotors("http_stop");
    JsonDocument res;
    res["ok"] = true;
    res["direction"] = "stop";
    res["message"] = "All motors stopped immediately";
    sendJson(200, res);
    return;
  }

  // Ignore duplicate command if the same direction pattern is already running
  if (pattern.active && pattern.direction == dir) {
    JsonDocument res;
    res["ok"] = true;
    res["direction"] = dir;
    res["message"] = "Direction pattern already active";
    sendJson(200, res);
    return;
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
    JsonDocument err;
    err["ok"] = false;
    err["direction"] = dir;
    err["message"] = "Unsupported direction. Use left, right, forward, back, or stop.";
    sendJson(400, err);
    return;
  }

  JsonDocument res;
  res["ok"] = true;
  res["direction"] = dir;
  res["message"] = "Haptic pattern activated";
  sendJson(200, res);
}

void handleStop() {
  Serial.println("[HTTP] POST /api/stop");
  stopAllMotors("http_stop_endpoint");
  JsonDocument res;
  res["ok"] = true;
  res["direction"] = "stop";
  res["message"] = "All motors switched OFF";
  sendJson(200, res);
}

void handleStatus() {
  JsonDocument res;
  bool wifiOk = (WiFi.status() == WL_CONNECTED);
  res["ok"] = true;
  res["wifi_connected"] = wifiOk;
  res["wifi_status"] = wifiOk ? "connected" : "disconnected";
  res["ip_address"] = wifiOk ? WiFi.localIP().toString() : "0.0.0.0";
  res["direction"] = pattern.direction;
  res["pattern_active"] = pattern.active;
  res["motors_active"] = pattern.motorOutputHigh;
  res["current_pulse"] = pattern.currentPulse;
  res["total_repeats"] = pattern.totalRepeats;
  res["uptime_ms"] = millis();
  sendJson(200, res);
}

void handleNotFound() {
  if (server.method() == HTTP_OPTIONS) {
    handleOptions();
    return;
  }
  JsonDocument err;
  err["ok"] = false;
  err["message"] = "Endpoint not found";
  sendJson(404, err);
}

// -------------------- Setup & Main Loop --------------------
void setup() {
  // Force all motor GPIOs LOW immediately on boot
  for (int i = 0; i < 4; i++) {
    pinMode(ALL_MOTOR_PINS[i], OUTPUT);
    digitalWrite(ALL_MOTOR_PINS[i], LOW);
  }

  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== HaptiGuide AI — ESP32 Directional Motor Controller ===");

  connectWifi();

  server.on("/api/command", HTTP_POST, handleCommand);
  server.on("/api/command", HTTP_OPTIONS, handleOptions);
  server.on("/api/stop",    HTTP_POST, handleStop);
  server.on("/api/stop",    HTTP_OPTIONS, handleOptions);
  server.on("/api/status",  HTTP_GET,  handleStatus);
  server.on("/api/status",  HTTP_OPTIONS, handleOptions);
  server.onNotFound(handleNotFound);

  server.begin();
  Serial.println("[HTTP] Server started on port 80 (/api/command, /api/status, /api/stop)");
}

void loop() {
  maintainWifi();
  server.handleClient();
  updateMotorPattern();
}
