"""Optional ESP32 GNSS + ZTS-3002 Modbus RTU hardware bridge.

Disabled by default (TERRAX_HARDWARE_ENABLED=false).
Requires physical hardware, valid GNSS fix, Modbus CRC-16 verification,
boundary checks, authenticated ingestion, and hardware E-stop / watchdog.
"""
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional


def modbus_crc16(data: bytes) -> int:
    """Compute standard Modbus RTU CRC-16."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


@dataclass
class GNSSFix:
    latitude: float
    longitude: float
    fix_quality: int
    satellites: int
    hdop: float
    timestamp: datetime

    def is_valid(self, max_age_s: float = 10.0) -> bool:
        if self.fix_quality < 1 or self.satellites < 4:
            return False
        if not (-90.0 <= self.latitude <= 90.0 and -180.0 <= self.longitude <= 180.0):
            return False
        ts = self.timestamp if self.timestamp.tzinfo else self.timestamp.replace(tzinfo=timezone.utc)
        age = abs((datetime.now(timezone.utc) - ts).total_seconds())
        return age <= max_age_s


@dataclass
class ZTS3002Reading:
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: float
    phosphorus: float
    potassium: float

    @classmethod
    def from_modbus_frame(cls, frame: bytes) -> "ZTS3002Reading":
        """Parse and validate a 7-register ZTS-3002 Modbus RTU response frame."""
        if len(frame) < 19:
            raise ValueError("Incomplete Modbus frame")
        payload, crc_bytes = frame[:-2], frame[-2:]
        expected_crc = int.from_bytes(crc_bytes, "little")
        if modbus_crc16(payload) != expected_crc:
            raise ValueError("Modbus CRC-16 mismatch")

        regs = [int.from_bytes(payload[3 + i * 2:5 + i * 2], "big") for i in range(7)]
        reading = cls(
            moisture=regs[0] / 10.0,
            temperature=regs[1] / 10.0,
            ec=regs[2] / 1000.0,
            ph=regs[3] / 10.0,
            nitrogen=float(regs[4]),
            phosphorus=float(regs[5]),
            potassium=float(regs[6]),
        )
        if not (0.0 <= reading.moisture <= 100.0):
            raise ValueError("Moisture out of physical bounds")
        if not (0.0 <= reading.ph <= 14.0):
            raise ValueError("pH out of physical bounds")
        if not (0.0 <= reading.ec <= 20.0):
            raise ValueError("EC out of physical bounds")
        return reading


class HardwareBridge:
    """Disabled-by-default hardware bridge with disconnect-stop watchdog and E-stop."""

    def __init__(self, watchdog_timeout_s: float = 5.0):
        self.enabled = os.getenv("TERRAX_HARDWARE_ENABLED", "false").lower() == "true"
        self.watchdog_timeout_s = watchdog_timeout_s
        self.estop_active = False
        self.last_heartbeat = time.monotonic()

    def trigger_estop(self) -> None:
        self.estop_active = True

    def heartbeat(self) -> None:
        self.last_heartbeat = time.monotonic()

    def is_safe_to_operate(self) -> bool:
        if not self.enabled or self.estop_active:
            return False
        return (time.monotonic() - self.last_heartbeat) <= self.watchdog_timeout_s

    def read_with_retry(self, reader_fn, retries: int = 3) -> Optional[object]:
        if not self.is_safe_to_operate():
            return None
        for _ in range(retries):
            try:
                return reader_fn()
            except Exception:
                continue
        return None
