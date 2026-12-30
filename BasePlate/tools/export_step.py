"""Export the board as a STEP file for Onshape. Run from the BasePlate folder with KiCad's Python:

/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/3.9/bin/python3 tools/export_step.py OUT.step

Some connectors have no 3D model in KiCad, so stand-ins from connector_models/ are used.
Every part and the board are then moved down 32.05 mm, to the board's height in the robot.
The soldered spacers (H parts) are set flush with the board underside.
"""
import pcbnew, os, re, subprocess, sys, tempfile
H = os.getcwd(); D = os.path.join(H, 'tools', 'connector_models') + '/'
OUT = os.path.abspath(sys.argv[1]); DROP = 32.05; X0, Y0 = 130.195, 385.8
CLI = '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli'
M = {**{'J%d' % k: 'XT30M' for k in range(10, 15)}, **{'J%d' % k: 'GH4' for k in range(4, 9)}, 'J9': 'XH2', 'J15': 'XH3', 'J16': 'XT30F'}
T = tempfile.mkdtemp(); e = T + '/BasePlate_export.kicad_pcb'; raw = T + '/raw.step'
b = pcbnew.LoadBoard('BasePlate.kicad_pcb')
for p in b.GetFootprints():
    r = p.GetReference()
    if r in M:
        p.Models().clear(); q = pcbnew.FP_3DMODEL(); q.m_Filename = D + M[r] + '.step'; p.Add3DModel(q)
b.Save(e)
s = open(e).read().replace('${KIPRJMOD}', H); open(e, 'w').write(s)
subprocess.run([CLI, 'pcb', 'export', 'step', '--subst-models', '-f', '--user-origin=%gx%gmm' % (X0, Y0), '-o', raw, e], check=True)
spacers = [(p.GetPosition().x / 1e6 - X0, Y0 - p.GetPosition().y / 1e6) for p in b.GetFootprints() if p.GetReference().startswith('H')]
t = open(raw).read().replace('BasePlate_export_PCB', 'export_tmp_PCB').replace("'raw 1'", "'Base Board v1.3'").replace("FILE_NAME('raw.step'", "FILE_NAME('Base Board v1.3.step'")
top = re.findall(r'#\d+', re.search(r"#10 = SHAPE_REPRESENTATION\('',\(([^)]*)\)", t)[1])[1:]  # first one is the origin
place = dict(re.findall(r"(#\d+) = AXIS2_PLACEMENT_3D\('',(#\d+)", t)); moved = {}
for a in top:
    q = place[a]; m = re.search(r"\n%s = CARTESIAN_POINT\('',\(([^)]*)\)\);" % q, t); x, y, z = m[1].split(',')
    on = any(abs(float(x) - u) < .01 and abs(float(y) - w) < .01 for u, w in spacers)
    moved[q] = (x, y, '%.7g' % (-32.05002 if on else float(z) - DROP))
t = re.sub(r"\n(#\d+) = CARTESIAN_POINT\('',\([^)]*\)\);", lambda m: "\n%s = CARTESIAN_POINT('',(%s));" % (m[1], ','.join(moved[m[1]])) if m[1] in moved else m[0], t)
open(OUT, 'w').write(t)
print('placed', len(moved), 'bodies, heights', sorted({v[2] for v in moved.values()}))
