
# HaptiGuide AI

**An agentic haptic wearable for spatial awareness, navigation and context-aware physical interaction.**

- **Vishwakarma Application ID:** VK26-AU-HCI-0025
- **Event:** Vishwakarma Awards 2026-27, Stage 2
- **Track:** Human-Computer Interaction (HCI)
- **Institution:** Dr. Mahalingam College of Engineering and Technology (MCET), Pollachi
- **Live software prototype:** https://haptiguide.onrender.com

## Team

| Name |
|------|
| Mohammed Thameem B |
| Nikilesh Mano |
| Hari Kummaran |
| Sri Hari G |
| Rahul Pravin K |

## What it does

HaptiGuide AI guides a user through touch instead of a screen or audio. It follows a continuous loop:

1. **Sense:** a ToF sensor, ultrasonic sensors and an IMU observe the space.
2. **Understand:** a context engine reads distance, direction and motion.
3. **Decide:** an agentic priority layer picks the single most important cue.
4. **Feel:** vibration motors on the body give a directional pattern.
5. **Act:** the user responds with eyes and ears free.

## Haptic channels

| Channel | Position | Meaning |
|---------|----------|---------|
| 01 | Left shoulder | Turn left |
| 02 | Right shoulder | Turn right |
| 03 | Upper back | Forward / alert |
| 04 | Lower back | Stop / danger |



## Hardware (prototype)

- ESP32 development board (ESP32-WROOM-32)
- VL53L1X time-of-flight sensor (front)
- 2x HC-SR04 ultrasonic sensors
- MPU6050 IMU
- 4x coin vibration motors with transistor drivers and flyback diodes
- 2x 18650 Li-ion cells with a 2-cell holder
- DC-DC converter module
- Optional ESP32-CAM for scene tags

The current build is a breadboard prototype. The next step is moving the circuit onto perfboard inside the waist enclosure.

## Planned ESP32 pin map

This is the planned map. Update it to match your wiring and firmware.

| Signal | GPIO |
|--------|------|
| I2C SDA / SCL (ToF, IMU) | 21 / 22 |
| Ultrasonic left TRIG / ECHO | 25 / 34 |
| Ultrasonic right TRIG / ECHO | 26 / 35 |
| Motor left shoulder / right shoulder PWM | 18 / 19 |
| Motor upper back / lower back PWM | 23 / 16 |
| Battery sense (ADC) | 36 |

The ultrasonic echo lines need a 5 V to 3.3 V divider.

## Mechanical design (CAD Rev A)

- Garment shell, adult-medium envelope: 487 mm high, 770 mm cuff-to-cuff, 436 mm waist width
- Motor module: 74 x 74 x 3.5 mm plate, 4x M3 holes at 58 mm pitch, 26 mm motor cavity
- Waist electronics enclosure: 160 x 112 x 37 mm, ventilated lid, battery hatch 54 x 68 mm
- Proposed material: PETG (FDM) for the enclosure and motor modules

## Software prototype

A web dashboard with a destination picker, an indoor map of the MCET ECE block, next-turn instructions, a haptic feedback guide and ESP32 device status. Without the ESP32 connected, it runs in demo mode.

## Project status

| Area | Status |
|------|--------|
| Software dashboard | Working demo |
| Breadboard hardware | Working prototype |
| CAD Rev A and drawings | Concept complete |
| FEA | Planned, results to be added |
| Fit, comfort and safety validation | Not yet done |
| Field testing | Planned for Stage 3 |

The CAD is a conceptual design envelope. It is not checked for human fit, comfort, water ingress or safety. Measure the real ESP32, motors, cells and driver before fabrication.

## Safety note

HaptiGuide AI is an assistive guidance aid. It does not guarantee obstacle detection or user safety.

## Roadmap (planning dates)

| Month | Focus |
|-------|-------|
| Nov 2026 | Measure real parts, revise CAD, order parts, KiCad layout |
| Dec 2026 | Print enclosure and modules, assemble electronics, sensor tests |
| Jan 2027 | Spatial logic, priority agent, navigation-to-haptic mapping |
| Feb 2027 | Indoor and outdoor trials, tuning, documentation |

## License

Add a license of your choice, for example MIT, before making the repository public.


## Demo Walk + ESP32 haptic integration (added)

- Start Navigation now runs the route as a visual Demo Walk even when the ESP32 is offline.
- The blue position marker moves along the existing Theta*/A* route.
- On entering a new route leg, the dashboard sends one cue (`straight`, `left`, `right`) to Flask. It does not send a request on every animation frame.
- Flask queues short-lived commands at `/api/haptic`; the ESP32 polls `/api/haptic/next` using `X-API-Key`.
- ESP32 pulse patterns are non-blocking and have a hard timeout. Stop Navigation and disabling haptics enqueue `stop`.
- Motor map in this firmware: M1 left GPIO25, M2 forward GPIO26, M3 right GPIO27, M4 back GPIO33.

### Setup

1. Set `TELEMETRY_API_KEY` in your hosting environment (or leave it empty only for local bench testing).
2. In `esp32_example/haptiguide_esp32_telemetry.ino`, set `WIFI_SSID`, `WIFI_PASSWORD`, `SERVER_URL` (base URL only, no `/api/...` suffix), and `API_KEY` to the same server key.
3. Confirm the four motor pins match your actual wiring before connecting motors.
4. Deploy Flask and flash the updated sketch. Start with motors disconnected and inspect Serial Monitor / API behavior.
5. Bench-test one motor at a time using a current-limited, regulated motor supply, common ground, MOSFET gate resistor and pulldown, and flyback diode. Then test all four.

### Important limitations and safety

- This is a prototype demo, not a validated mobility aid. Do not use it as the sole navigation aid.
- Demo Walk is a simulated marker, not live indoor positioning.
- The dashboard command endpoint is intended for a controlled prototype deployment. Put the dashboard behind access control before exposing motor control publicly; do not publish a shared API key in browser JavaScript.
- The example sketch retains the uploaded project's HC-SR04 telemetry pin behavior. If your current hardware does not use that sensor, remove/replace the sensor read section and ensure the telemetry JSON still sends valid values.
- Do not connect a 2-cell 18650 pack without a suitable 2S BMS/protection and compatible charger. Verify motor voltage/current and MOSFET temperature. Never power motors from ESP32 GPIO.
- The included firmware uses `WiFiClientSecure.setInsecure()` as a prototype convenience; it encrypts but does not authenticate the server certificate.
