# Board tests from the PC: the 48 automatic scenarios, then the guided tests (you move the real sensors).
#   python bench/run_board_tests.py --port COM7
#   python bench/run_board_tests.py --port COM7 --guided-only
# Upload first (python bench/upload.py --port COM7), and close Thonny's connection: only one program can hold the port.
# The prompts show here, there is nothing to type. The log goes to bench/results/, the summary at the end:
# PASS / FAIL counts, and every state change checked against the arrows on the charts.
# Plan: docs/plans/GUIDED-TEST-PLAN.md.

import argparse
import datetime
import html
import os
import re
import struct
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ElementTree

BENCH_FOLDER = os.path.dirname(os.path.abspath(__file__))
RESULTS_FOLDER = os.path.join(BENCH_FOLDER, "results")
CHARTS_FOLDER = os.path.join(BENCH_FOLDER, "..", "flowcharts", "fw-flowcharts", "pngs")

# ---- what runs on the board
SCENARIOS_ON_BOARD = """
import sys
sys.path.insert(0, '/onboard')
import scenarios
scenarios.run_all(False)
"""
GUIDED_ON_BOARD = """
import sys, gc
sys.path.insert(0, '/onboard')
gc.collect()
import guided
guided.run_all()
"""

# ---- the charts each machine is drawn on
CHART_FILES = {"mode": ("mode-sm.png", "kick-sheet.png", "damp-sheet.png"), "charge": ("charge-sm.png",)}

# every fresh machine starts here, the chart's start states
INITIAL_STATES = {"mode": "NotReady", "charge": "WaitForBat"}

# ---- hand-written, the only part of the chart check that is
# a connector's arrow lands on the state its page continues at
CONNECTORS = {"Kick Mode Connector": "De-arm Kick", "Damp Mode Connector": "De-arm Damp",
              "Kick during Damp Connector": "Wait for Kick"}

# the charge chart names these four differently from the code
CODE_TO_CHART_NAMES = {"FaultOvervoltage": "overvoltage fault", "FaultUVLOThermal": "UVLO/thermal fault",
                       "FaultTooSlow": "Too slow to charge fault", "FaultNotGranted": "Charge not granted fault"}

# the code's FAULT_STATES: nothing pulls the charge machine out of these but their own arrow
CHARGE_FAULT_STATES = ("overvoltage fault", "UVLO/thermal fault", "Too slow to charge fault",
                       "Charge not granted fault", "Safe Charge Test Done")

# the ANY STATE boxes: (machine, box, target state, states the box leaves out)
ANY_STATE_BOXES = (
    ("mode", "ANY STATE 1", "Not Ready", ("Not Ready",)),
    ("mode", "ANY STATE 2", "Idle Mode", ("Not Ready",)),
    ("mode", "ANY STATE 2", "Charge Mode", ("Not Ready",)),
    ("mode", "ANY STATE 2 (Kick Mode Connector)", "De-arm Kick", ("Not Ready",)),
    ("mode", "ANY STATE 2 (Damp Mode Connector)", "De-arm Damp", ("Not Ready",)),
    ("charge", "ANY STATE (1)", "overvoltage fault", ("Disabled",) + CHARGE_FAULT_STATES),
    ("charge", "ANY STATE (2)", "Wait for Bat", ("Disabled",) + CHARGE_FAULT_STATES),
    ("charge", "ANY STATE (3)", "Inhibited", ("Disabled", "Wait for Bat") + CHARGE_FAULT_STATES),
    ("charge", "ANY STATE (4)", "Not Charging", ("Disabled",) + CHARGE_FAULT_STATES))

# ---- the board's log lines
STATE_LINE = re.compile(r"^S\s+(-?\d+)\s+(mode|charge)\s+(\w+)\s*$")
RESULT_LINE = re.compile(r"^\s+(PASS|FAIL)\s\s(.*)$")
SCENARIO_START_LINE = re.compile(r"^== \d+ (\w+)")
GUIDED_START_LINE = re.compile(r"^== (G\d+) (\w+)")


# ---------------------------------------------------------------------------------------- the charts
def state_key(name):
    """A box name and a state name match once spaces, hyphens and case are gone (De-arm Damp = DeArmDamp)."""
    lower_name = name.lower()
    key = re.sub(r"[^0-9a-z]", "", lower_name)
    return key


def read_chart_xml(png_path):
    """The draw.io diagram kept in the PNG's tEXt "mxfile" chunk (URL-encoded)."""
    with open(png_path, "rb") as png_file:
        png_bytes = png_file.read()

    diagram_xml = None

    # skip the 8-byte PNG signature, then chunk by chunk: length, type, data, CRC
    position = 8
    while position < len(png_bytes) and diagram_xml is None:
        chunk_length = struct.unpack(">I", png_bytes[position:position + 4])[0]
        chunk_type = png_bytes[position + 4:position + 8]
        chunk_data = png_bytes[position + 8:position + 8 + chunk_length]
        position += 12 + chunk_length
        if chunk_type == b"tEXt":
            keyword, text = chunk_data.split(b"\0", 1)
            if keyword == b"mxfile":
                diagram_xml = urllib.parse.unquote(text.decode("latin-1"))

    if diagram_xml is None:
        raise ValueError(png_path + " has no draw.io diagram in it (export it as an editable PNG)")

    return diagram_xml


def cell_label(cell):
    """A cell's text without the HTML draw.io keeps it in."""
    label = cell.get("value") or ""
    label = re.sub(r"<br\s*/?>", " ", label)
    label = re.sub(r"<[^>]+>", "", label)
    label = html.unescape(label).replace("\xa0", " ")
    label = re.sub(r"\s+", " ", label).strip()
    return label


def cell_kind(cell):
    """switch (shape): state, passthrough (a diamond or GUARD), connector, or other (outputs, notes)."""
    style = cell.get("style") or ""
    label = cell_label(cell)

    # [machine] and {hardware} are drawn as ellipses too
    bracketed = label.startswith("[") or label.startswith("{")
    if style.startswith("ellipse") and label != "" and not bracketed:
        kind = "state"
    elif style.startswith("rhombus") or style.startswith("swimlane"):
        kind = "passthrough"
    elif "Connector" in label:
        kind = "connector"
    else:
        kind = "other"

    return kind


def read_chart_arrows(png_path):
    """Every arrow from a state to a state, through diamonds and GUARDs, as (from key, to key) -> names."""
    diagram = ElementTree.fromstring(read_chart_xml(png_path))
    cells = {}
    for cell in diagram.iter("mxCell"):
        cells[cell.get("id")] = cell

    # the arrows leaving each cell
    edges_from = {}
    for cell in cells.values():
        source_id = cell.get("source")
        if cell.get("edge") == "1" and source_id is not None:
            if source_id not in edges_from:
                edges_from[source_id] = []

            edges_from[source_id].append(cell.get("target"))

    arrows = {}
    for cell_id, cell in cells.items():
        if cell.get("vertex") == "1" and cell_kind(cell) == "state":
            from_name = cell_label(cell)
            first_target_ids = edges_from.get(cell_id, [])
            to_names = follow_arrow(cells, edges_from, first_target_ids, set())
            for to_name in to_names:
                arrows[(state_key(from_name), state_key(to_name))] = (from_name, to_name)

    return arrows


def follow_arrow(cells, edges_from, target_ids, visited_ids):
    """The states these arrows end at: a diamond or GUARD passes on, a connector is looked up."""
    state_names = []
    for target_id in target_ids:
        target = cells.get(target_id)
        if target is not None and target_id not in visited_ids:
            visited_ids.add(target_id)
            kind = cell_kind(target)
            if kind == "state":
                state_names.append(cell_label(target))
            elif kind == "passthrough":
                next_target_ids = edges_from.get(target_id, [])
                state_names += follow_arrow(cells, edges_from, next_target_ids, visited_ids)
            elif kind == "connector":
                # "Kick during Damp Connector (Kick Page)" -> its state
                connector_name = cell_label(target).split("(")[0].strip()
                if connector_name in CONNECTORS:
                    state_names.append(CONNECTORS[connector_name])
                else:
                    print("chart check: no CONNECTORS entry for " + connector_name)

    return state_names


# ---------------------------------------------------------------------------------------- the board's log
def run_on_board(port, board_code, log_file):
    """mpremote exec, every line shown here and saved to the log. Returns the lines."""
    command = ["mpremote", "connect", port, "exec", board_code]
    lines = []
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               encoding="utf-8", errors="replace")
    for raw_line in process.stdout:
        line = raw_line.rstrip("\r\n")
        print(line)
        log_file.write(line + "\n")
        lines.append(line)

    process.wait()
    if process.returncode != 0:
        print("mpremote ended with code %d (is Thonny still connected to %s?)" % (process.returncode, port))

    return lines


def read_results(lines):
    """PASS / FAIL counts and the FAIL lines, per part: the scenarios, then the guided tests."""
    counts = {"scenarios": [0, 0], "guided": [0, 0]}
    failures = []
    part_name = "scenarios"
    test_name = ""
    for line in lines:
        scenario_match = SCENARIO_START_LINE.match(line)
        guided_match = GUIDED_START_LINE.match(line)
        result_match = RESULT_LINE.match(line)
        if line.startswith("GUIDED START"):
            part_name = "guided"
        elif guided_match:
            test_name = guided_match.group(1) + " " + guided_match.group(2)
        elif scenario_match:
            test_name = scenario_match.group(1)
        elif result_match and result_match.group(1) == "PASS":
            counts[part_name][0] += 1
        elif result_match:
            counts[part_name][1] += 1
            failures.append("%s: %s" % (test_name, result_match.group(2)))

    return counts, failures


def read_state_changes(lines):
    """Every (test, machine, from state, to state) the board logged. Each test starts on fresh machines."""
    state_changes = []
    test_name = ""
    prev_states = dict(INITIAL_STATES)
    for line in lines:
        scenario_match = SCENARIO_START_LINE.match(line)
        guided_match = GUIDED_START_LINE.match(line)
        state_match = STATE_LINE.match(line)
        if scenario_match or guided_match:
            # a fresh board
            if guided_match:
                test_name = guided_match.group(1) + " " + guided_match.group(2)
            else:
                test_name = scenario_match.group(1)

            prev_states = dict(INITIAL_STATES)
        elif state_match:
            machine_name = state_match.group(2)
            state_name = state_match.group(3)
            state_changes.append((test_name, machine_name, prev_states[machine_name], state_name))
            prev_states[machine_name] = state_name

    return state_changes


# ---------------------------------------------------------------------------------------- the chart check
def chart_name_key(machine_name, code_state_name):
    """The key of the box a code state is drawn as."""
    chart_name = code_state_name
    if machine_name == "charge" and code_state_name in CODE_TO_CHART_NAMES:
        chart_name = CODE_TO_CHART_NAMES[code_state_name]

    return state_key(chart_name)


def any_state_box_for(machine_name, from_key, to_key):
    """The ANY STATE box that draws this arrow, or None."""
    box_name = None
    for box_machine, box, target_name, left_out_names in ANY_STATE_BOXES:
        left_out_keys = []
        for left_out_name in left_out_names:
            left_out_keys.append(state_key(left_out_name))

        box_draws_it = box_machine == machine_name and to_key == state_key(target_name)
        if box_draws_it and from_key not in left_out_keys and box_name is None:
            box_name = box

    return box_name


def check_against_charts(state_changes):
    """Every logged arrow must be on a chart. Returns the FAIL lines and the drawn arrows no test took."""
    chart_failures = []
    not_covered = []
    for machine_name in CHART_FILES:
        drawn_arrows = {}
        for chart_file in CHART_FILES[machine_name]:
            drawn_arrows.update(read_chart_arrows(os.path.join(CHARTS_FOLDER, chart_file)))

        # every box this machine is drawn with, to tell an unknown name from a missing arrow
        box_keys = set()
        for from_key, to_key in drawn_arrows:
            box_keys.add(from_key)
            box_keys.add(to_key)

        taken_arrows = set()
        taken_boxes = set()
        for test_name, change_machine, from_name, to_name in state_changes:
            if change_machine == machine_name:
                from_key = chart_name_key(machine_name, from_name)
                to_key = chart_name_key(machine_name, to_name)
                any_state_box = any_state_box_for(machine_name, from_key, to_key)
                if (from_key, to_key) in drawn_arrows:
                    taken_arrows.add((from_key, to_key))
                elif any_state_box is not None:
                    taken_boxes.add((any_state_box, to_key))
                elif to_key not in box_keys:
                    chart_failures.append("%s: %s %s -> %s, no box named %s on the charts" % (
                        test_name, machine_name, from_name, to_name, to_name))
                else:
                    chart_failures.append("%s: %s %s -> %s, no such arrow on the charts" % (
                        test_name, machine_name, from_name, to_name))

        # the drawn arrows, and the ANY STATE boxes, no test took
        for arrow_keys in sorted(drawn_arrows):
            if arrow_keys not in taken_arrows:
                from_name, to_name = drawn_arrows[arrow_keys]
                not_covered.append("%s %s -> %s" % (machine_name, from_name, to_name))

        for box_machine, box, target_name, left_out_names in ANY_STATE_BOXES:
            if box_machine == machine_name and (box, state_key(target_name)) not in taken_boxes:
                not_covered.append("%s %s -> %s" % (machine_name, box, target_name))

    return chart_failures, not_covered


# ---------------------------------------------------------------------------------------- run
def main():
    parser = argparse.ArgumentParser(description="Run the chicker board tests and check them against the charts.")
    parser.add_argument("--port", default="COM7")
    parser.add_argument("--guided-only", action="store_true", help="skip the 48 automatic scenarios")
    arguments = parser.parse_args()

    os.makedirs(RESULTS_FOLDER, exist_ok=True)
    log_name = "board-tests-%s.log" % datetime.datetime.now().strftime("%Y-%m-%d-%H%M")
    log_path = os.path.join(RESULTS_FOLDER, log_name)
    with open(log_path, "w", encoding="utf-8") as log_file:
        # 1. the board's tests, one mpremote run each, so a crash in one still runs the other
        lines = []
        if not arguments.guided_only:
            lines += run_on_board(arguments.port, SCENARIOS_ON_BOARD, log_file)

        lines += run_on_board(arguments.port, GUIDED_ON_BOARD, log_file)

        # 2. the counts and the chart check
        counts, failures = read_results(lines)
        state_changes = read_state_changes(lines)
        chart_failures, not_covered = check_against_charts(state_changes)

        # 3. the summary, on screen and in the log
        summary = ["", "==== SUMMARY"]
        if not arguments.guided_only:
            summary.append("scenarios: %d PASS, %d FAIL" % (counts["scenarios"][0], counts["scenarios"][1]))

        summary.append("guided:    %d PASS, %d FAIL" % (counts["guided"][0], counts["guided"][1]))
        summary.append("chart check: %d state changes, %d not on a chart" % (len(state_changes), len(chart_failures)))
        for failure in failures:
            summary.append("  FAIL  " + failure)

        for chart_failure in chart_failures:
            summary.append("  FAIL  chart: " + chart_failure)

        summary.append("arrows no test took (%d):" % len(not_covered))
        for arrow in not_covered:
            summary.append("  " + arrow)

        summary.append("log: " + log_path)
        for summary_line in summary:
            print(summary_line)
            log_file.write(summary_line + "\n")

    # a FAIL anywhere is a failed run
    any_failure = counts["scenarios"][1] + counts["guided"][1] + len(chart_failures) > 0
    if any_failure:
        exit_code = 1
    else:
        exit_code = 0

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
