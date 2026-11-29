"""Local ESP32 hardware bridge and deterministic serial simulator."""
from lisa_client.hardware.esp32_serial import ESP32SerialManager, parse_distance_line
from lisa_client.hardware.serial_mock import VirtualSerialTransport

__all__ = ["ESP32SerialManager", "VirtualSerialTransport", "parse_distance_line"]
