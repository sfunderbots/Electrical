try:
    from typing import Any, Optional
except ImportError:
    pass

import time

try:
    from pyb import Pin
except ImportError:
    from machine import Pin

# /* CHANGED: sys and SPI_HOLD_US no longer used */
from . import SPI_DEFAULT_BAUDRATE, SPI_DUMMY_INT, SPI_TRANSFER_LEN
# /* END ========================== */


class SPI:
    def __init__(self, cs: int, baudrate: int = SPI_DEFAULT_BAUDRATE) -> None:
        self._SPICS = Pin(cs, Pin.OUT)
        self._SPI = self.init(baudrate=baudrate)  # type: Any

        # /* NEW: one buffer each way, reused, so a transfer creates nothing */
        self._write_buffer = bytearray(SPI_TRANSFER_LEN)
        self._read_buffer = bytearray(SPI_TRANSFER_LEN)
        # /* END ========================== */

        self.end()

    def init(self, baudrate: int) -> Any:
        raise NotImplementedError

    # /* CHANGED: no 50 us waits, the MCP2515 needs 50 ns, Python takes longer */
    def start(self) -> None:
        self._SPICS.value(0)

    def end(self) -> None:
        self._SPICS.value(1)
    # /* END ========================== */

    def transfer(self, value: int = SPI_DUMMY_INT, read: bool = False) -> Optional[int]:
        """Write int value to SPI and read SPI as int value simultaneously.
        This method supports transfer single byte only,
        and the system byte order doesn't matter because of that. The input and
        output int value are unsigned.
        """
        # /* CHANGED: the reused buffers, and one exit */
        self._write_buffer[0] = value
        result = None
        if read:
            self._SPI.write_readinto(self._write_buffer, self._read_buffer)
            result = self._read_buffer[0]
        else:
            self._SPI.write(self._write_buffer)

        return result
        # /* END ========================== */
