# Haptic motor wiring reference

| Vest cue | Motor | ESP32 GPIO |
|---|---|---:|
| Left | M1 | 25 |
| Forward | M2 | 26 |
| Right | M3 | 27 |
| Back / stop cue | M4 | 33 |

For each motor's low-side MOSFET driver:
1. ESP32 GPIO -> 220 ohm resistor -> MOSFET gate.
2. 10 kohm resistor from gate to source/GND (pulldown).
3. MOSFET source -> common GND.
4. MOSFET drain -> motor negative.
5. Motor positive -> correctly regulated motor supply positive.
6. Flyback diode across motor: cathode to motor positive, anode to motor negative.
7. Connect ESP32 GND and motor supply negative together.

Do not connect a motor directly to an ESP32 GPIO. Confirm the MOSFET is fully enhanced at a 3.3 V gate drive, check motor startup/stall current, and test with a current-limited supply. A 2-cell 18650 pack requires proper 2S protection/BMS and a compatible 8.4 V CC/CV charger.
