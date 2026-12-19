"""Write a small original EE program in the same ISO format as the CLI tests."""

from pathlib import Path
import struct
import sys

from test_disc_intake import image


if __name__ == "__main__":
    code = struct.pack("<6I",
                       0x6482FFFF,  # daddiu v0, a0, -1
                       0x50A00002,  # beql a1, zero, return
                       0x64420007,  # add 7 only if the branch is taken
                       0x6442000D,  # add 13 on fall-through
                       0x03E00008,  # return via ra
                       0x64420002)  # add 2 in the return delay slot
    Path(sys.argv[1]).write_bytes(image(code=code)[0])
