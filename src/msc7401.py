"""Read-only protocol helpers for the Micro-Epsilon induSENSOR MSC7401 over RS485.

Source: MSC7xxx operating instructions, appendix A4 "Communication via RS485 Digital Interface".
Only the documented "Get Measuring Value" request is implemented. Nothing here changes controller settings.
Not yet tested on hardware.
"""
import struct

BAUD = 256000          # A4.2 (9600 baud is optional)
MASTER_ADDRESS = 0x01  # source address; must differ from the controller address (A4.3)
REPLY_LENGTH = 17


class FrameError(ValueError):
    """The bytes received are not a valid Get Measuring Value reply."""


def checksum(data: bytes) -> int:
    """Sum of the bytes modulo 256 (A4.3)."""
    return sum(data) % 256


def build_request(controller_address: int, master_address: int = MASTER_ADDRESS) -> bytes:
    """10 DA SA 4C CS 16 (A4.4.4)."""
    if not 1 <= controller_address <= 126:
        raise ValueError("controller address must be 1..126")
    if controller_address == master_address:
        raise ValueError("controller and master address must differ")
    body = bytes([controller_address, master_address, 0x4C])
    return bytes([0x10]) + body + bytes([checksum(body), 0x16])


def parse_reply(frame: bytes, controller_address: int, master_address: int = MASTER_ADDRESS):
    """Return (unscaled_volts, scaled) from a 17-byte reply, or raise FrameError."""
    if len(frame) != REPLY_LENGTH:
        raise FrameError(f"expected {REPLY_LENGTH} bytes, got {len(frame)}")
    if frame[0] != 0x68 or frame[3] != 0x68 or frame[1] != frame[2] or frame[1] != 0x0B:
        raise FrameError("bad frame header")
    if frame[16] != 0x16:
        raise FrameError("bad end byte")
    if checksum(frame[4:15]) != frame[15]:
        raise FrameError("checksum mismatch")
    if frame[4] != master_address or frame[5] != controller_address:
        raise FrameError("unexpected addresses")
    if frame[6] != 0x08:
        raise FrameError("unexpected function byte")
    unscaled, scaled = struct.unpack("<ff", frame[7:15])
    return unscaled, scaled


def read_measurement(port, controller_address: int, master_address: int = MASTER_ADDRESS):
    """Send one request on an open pyserial port and return (unscaled, scaled).

    Raises FrameError on a short, corrupt or misaddressed reply.
    """
    port.reset_input_buffer()
    port.write(build_request(controller_address, master_address))
    return parse_reply(port.read(REPLY_LENGTH), controller_address, master_address)
