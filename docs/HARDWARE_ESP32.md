# ESP32 DevKit V1 Hardware & Serial Protocol

LISA supports optional local desk-companion hardware via an **ESP32 DevKit V1** connected over USB serial (`pyserial`) and a deterministic **in-process serial mock/simulator** when no physical board is attached.

---

## 1. Pinout & Wiring Diagram

| Peripheral | Signal | ESP32 DevKit V1 Pin | Notes |
|---|---|---|---|
| **HC-SR04 Ultrasonic** | `TRIG` | **GPIO 25** | 3.3V logic output from ESP32 |
| **HC-SR04 Ultrasonic** | `ECHO` | **GPIO 26** | **Use a 5V -> 3.3V resistor divider** (e.g., 1kΩ + 2kΩ) if HC-SR04 runs at 5V so GPIO 26 is never exposed to 5V |
| **SG90 Micro Servo** | `PWM` | **GPIO 18** | Power SG90 from external 5V supply (or clean 5V VIN with capacitor) and **share common GND** with ESP32 |
| **Active Buzzer** | `SIG (+)` | **GPIO 23** | Active-high digital drive (or transistor driver for >15 mA buzzers) |

```text
  +--------------------+
  |   ESP32 DevKit V1  |
  |                    |       1kΩ         2kΩ
  |            GPIO 25 +-----> TRIG (HC-SR04)
  |            GPIO 26 <-----+--[div]----- ECHO (5V)
  |                    |
  |            GPIO 18 +-----> PWM  (SG90 Servo, 5V external + common GND)
  |            GPIO 23 +-----> SIG  (Active Buzzer + GND)
  |                    |
  |   USB (CP210x)     |
  +---------+----------+
            | 115200 8N1 (\n ASCII)
            v
    Windows Host (lisa_client)
```

---

## 2. Serial Parameters & Windows CP210x Reset Guard

- **Baud Rate**: `115200` (`8N1`, newline `\n`-delimited ASCII)
- **Windows CP210x DTR/RTS Issue**: On Windows, opening a CP2102/CP210x USB-UART port with default `DTR=1` / `RTS=0` pulses the ESP32 `EN` and `GPIO0` auto-reset circuit, causing unwanted board resets or bootloader lockups.
- **Required `pyserial` Open Sequence**:
  1. Instantiate `serial.Serial()` without opening (`port=None`) or configure control lines immediately:
     - `port = com_port`
     - `baudrate = 115200`
     - `rtscts = False`
     - `dsrdtr = False`
     - `xonxoff = False`
     - `dtr = False`
     - `rts = False`
  2. Call `.open()`.
  3. Wait for `READY` or send `PING\n` and verify `PONG`.

---

## 3. ASCII Serial Grammar & Mechanical Bounds

Defined in `lisa_protocol.config` and enforced before any serial write:

### Host -> ESP32 Commands
| Command | Grammar / Bounds | Description |
|---|---|---|
| `SERVO,<angle>` | Integer `angle` clamped to **`[15, 165]`** (home **`90`**) | Move SG90 head/indicator servo safely within mechanical stops |
| `BUZZ,1` | Exact literal | Turn active buzzer ON |
| `BUZZ,0` | Exact literal | Turn active buzzer OFF |
| `PING` | Exact literal | Link health check |

> **AI Safety Rule**: LLMs never emit raw serial strings. `WsHardwareCommand` and `validate_esp32_command()` validate against strict regexes, and `lisa_server` only dispatches hardware commands for authenticated `owner` sessions.

### ESP32 -> Host Responses
| Response | Meaning |
|---|---|
| `READY` | Firmware booted and ready |
| `OK,SERVO,<angle>` | Servo command acknowledged |
| `OK,BUZZ,<0\|1>` | Buzzer state acknowledged |
| `PONG` | Reply to `PING` |
| `DIST:<cm>` | Ultrasonic reading in cm (`2.0 <= cm <= 400.0`) |
| `DIST:ERR` | Ultrasonic echo timeout or out-of-range |
| `ERR,<reason>` | Malformed or rejected command |

---

## 4. Safe Disconnect & Failsafe Behavior

On client disconnect, serial error, or application shutdown:
1. Send `BUZZ,0\n` immediately so the active buzzer never remains stuck on.
2. Send `SERVO,90\n` to return the servo to neutral home position.
3. Flush and close the port cleanly.

---

## 5. Serial Mock / Simulator Mode

When no physical ESP32 is attached (or during automated testing), `lisa_client/hardware/serial_mock.py` (implemented in M4) provides an in-process virtual serial stream implementing the exact `READY`, `PING -> PONG`, `SERVO,<angle> -> OK,SERVO,<angle>`, `BUZZ,<0|1> -> OK,BUZZ,<0|1>`, and synthetic `DIST:<cm>` contract.
