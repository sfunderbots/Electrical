# Upload the firmware and the onboard bench to the board, replacing old copies.
#   python bench/upload.py              firmware to /, bench/onboard to /onboard (main.py left alone)
#   python bench/upload.py --main       also main.py, so the firmware starts at power-up
#   python bench/upload.py --port COM5
# Close Thonny's connection first (Run > Disconnect): only one program can hold the port.

import argparse
import os
import subprocess
import sys

FIRMWARE_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rp2040firmware")
ONBOARD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "onboard")

# Everything the upload owns on the board; old copies here caused the stale imports
BOARD_PATHS_TO_CLEAR = ["/comms", "/hardware", "/state_machines", "/onboard", "/constants.py", "/constants.mpy",
                        "/loop.py", "/loop.mpy", "/supervisor.py", "/supervisor.mpy", "/app.py"]

# Runs on the board: delete each path, folders with everything inside
CLEAR_ON_BOARD = """
import os
def remove_tree(path):
    try:
        is_folder = os.stat(path)[0] & 0x4000
    except OSError:
        is_folder = None
    if is_folder:
        for name in os.listdir(path):
            remove_tree(path + '/' + name)
        os.rmdir(path)
    elif is_folder is not None:
        os.remove(path)
for path in %r:
    remove_tree(path)
print('cleared')
"""

# Runs on the board after the upload: importing everything proves the files are there and current
CHECK_ON_BOARD = """
import os, sys
sys.path.append('/')
import loop, constants
from comms import protocol
print('UPLOAD OK:', len(protocol.FAULT_NAMES), 'fault names, long blink', constants.FAULT_BLINK_LONG_MS, 'ms')
"""

# each alone after a soft reset: all three at once run out of RAM
BENCH_MODULES_TO_CHECK = ("scenarios", "walkthrough", "guided")
CHECK_BENCH_MODULE_ON_BOARD = """
import os, sys
sys.path.append('/')
os.chdir('/onboard')
import %s
print('imports OK: %s')
"""


def find_python_files(local_folder, board_folder, include_main):
    """Every .py under local_folder, paired with its board path. Skips __pycache__."""
    file_pairs = []
    for folder, sub_folders, file_names in os.walk(local_folder):
        # PC bytecode, useless on the board
        sub_folders[:] = [name for name in sub_folders if name != "__pycache__"]
        relative_folder = os.path.relpath(folder, local_folder).replace("\\", "/")
        for file_name in sorted(file_names):
            is_skipped_main = file_name == "main.py" and relative_folder == "." and not include_main
            if file_name.endswith(".py") and not is_skipped_main:
                board_path = board_folder.rstrip("/") + "/" + file_name
                if relative_folder != ".":
                    board_path = board_folder.rstrip("/") + "/" + relative_folder + "/" + file_name
                file_pairs.append((os.path.join(folder, file_name), board_path))

    return file_pairs


def build_mpremote_command(port, file_pairs):
    """One mpremote run: clear, make folders, copy files, then the import check."""
    command = ["mpremote", "connect", port, "exec", CLEAR_ON_BOARD % (BOARD_PATHS_TO_CLEAR,)]

    # Folders parents first, so each mkdir has somewhere to go
    board_folders = set()
    for _, board_path in file_pairs:
        parts = board_path.strip("/").split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            board_folders.add("/" + "/".join(parts[:depth]))

    for board_folder in sorted(board_folders, key=lambda path: path.count("/")):
        command += ["+", "fs", "mkdir", ":" + board_folder]

    for local_path, board_path in file_pairs:
        command += ["+", "fs", "cp", local_path, ":" + board_path]

    # soft reset drops any module MicroPython already imported, so the check reads the new files
    command += ["+", "soft-reset", "+", "exec", CHECK_ON_BOARD]
    for module_name in BENCH_MODULES_TO_CHECK:
        command += ["+", "soft-reset", "+", "exec", CHECK_BENCH_MODULE_ON_BOARD % (module_name, module_name)]
    return command


def main():
    parser = argparse.ArgumentParser(description="Upload the chicker firmware and onboard bench.")
    parser.add_argument("--port", default="COM7")
    parser.add_argument("--main", action="store_true", help="also upload main.py (firmware runs at power-up)")
    arguments = parser.parse_args()

    file_pairs = find_python_files(FIRMWARE_FOLDER, "/", arguments.main)
    file_pairs += find_python_files(ONBOARD_FOLDER, "/onboard", True)
    print("Uploading %d files to %s ..." % (len(file_pairs), arguments.port))

    result = subprocess.run(build_mpremote_command(arguments.port, file_pairs))
    if result.returncode != 0:
        print("UPLOAD FAILED (is Thonny still connected to %s?)" % arguments.port)

    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
