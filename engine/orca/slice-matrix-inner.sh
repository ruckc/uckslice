#!/bin/sh
cd /w
for m in *.machine.json; do
  t=${m%.machine.json}
  mkdir -p out/$t
  /opt/orca/bin/orca-slicer --slice 0 --load-settings "/w/$t.machine.json;/w/$t.process.json" --load-filaments "/w/$t.filament.json" --outputdir /w/out/$t /w/cube.stl >out/$t/log.txt 2>&1
  rc=$?
  if [ -f out/$t/plate_1.gcode ]; then echo "OK   $t"; else echo "FAIL $t rc=$rc $(grep -E 'Parsing|validate|not compat|error' out/$t/log.txt | grep -v exclude | head -1)"; fi
done
